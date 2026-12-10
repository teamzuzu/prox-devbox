"""Configuration and read-only Proxmox discovery for the CLI and TUI."""

import os
import shutil
import socket
from base64 import b64decode
from configparser import ConfigParser, Error as ConfigError
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from urllib.parse import urlsplit

from devbox_pve import pvesh_get

CONFIG_PATH = Path(__file__).resolve().parents[1] / 'devbox.ini'


@dataclass(frozen=True)
class Settings:
  node: str
  storage: str
  dev_id: int
  cloud_image_url: str
  vm_disk: int
  vm_cpu: int
  vm_ram: int
  cloudinituser: str
  cloudinitpass: str
  cloudinitsshkey: str
  network_ip: IPv4Address
  network_gw: IPv4Address
  network_mask: int
  network_dns: str
  network_bridge: str
  network_mtu: int
  sdn_zone: str = ''

  def vmip(self, vmid):
    return str(self.network_ip + (vmid - self.dev_id))

  def ownership_tag(self, *, template=False):
    kind = 'template' if template else 'node'
    return f'prox-devbox-{kind}-{self.dev_id}'


def load_settings(path=CONFIG_PATH):
  parser = ConfigParser(interpolation=None)
  try:
    with open(path, encoding='utf-8') as config:
      parser.read_file(config)
  except ConfigError as exc:
    raise RuntimeError(f'devbox.ini parse error ({type(exc).__name__})') from exc

  def required(key, section='devbox'):
    value = parser.get(section, key, fallback='')
    if not value:
      raise RuntimeError(f'[{section}]/{key} is missing or blank')
    return value

  def number(key):
    try:
      return int(required(key))
    except ValueError as exc:
      raise RuntimeError(f'[devbox]/{key} must be numeric') from exc

  node = socket.gethostname().split('.')[0]
  configured_node = parser.get('proxmox', 'node', fallback='').strip()
  if configured_node and configured_node != node:
    raise RuntimeError(f'run devbox on "{configured_node}" (this host is "{node}")')

  dev_id = number('dev_id')
  if not 100 <= dev_id <= 999999990:
    raise RuntimeError('dev_id must be at least 100 and leave room for nine VM IDs')
  cpu, ram, disk, mtu = (number(key) for key in ('vm_cpu', 'vm_ram', 'vm_disk', 'network_mtu'))
  if min(cpu, ram, disk, mtu) < 1:
    raise RuntimeError('vm_cpu, vm_ram, vm_disk and network_mtu must be positive')

  url = required('cloud_image_url')
  try:
    parsed = urlsplit(url)
    filename = parsed.path.rsplit('/', 1)[-1]
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or filename in ('', '.', '..'):
      raise ValueError
  except ValueError as exc:
    raise RuntimeError('cloud_image_url must be an HTTP or HTTPS URL with an image filename') from exc

  try:
    first = IPv4Address(required('network_ip'))
    gateway = IPv4Address(required('network_gw'))
    prefix = number('network_mask')
    subnet = IPv4Network((first, prefix), strict=False)
    last = first + 9
  except ValueError as exc:
    raise RuntimeError('set network_ip and network_gw to IPv4 addresses and network_mask to a CIDR prefix') from exc
  if (first <= subnet.network_address or last >= subnet.broadcast_address
      or not subnet.network_address < gateway < subnet.broadcast_address
      or first <= gateway <= last):
    raise RuntimeError('network_ip must leave ten usable addresses in the subnet, excluding network_gw')

  sshkey = required('cloudinitsshkey')
  try:
    algorithm, encoded = sshkey.split()[:2]
    payload = b64decode(encoded, validate=True)
    length = int.from_bytes(payload[:4], 'big')
    if (len(sshkey.splitlines()) != 1 or not algorithm.startswith(('ssh-', 'ecdsa-', 'sk-'))
        or payload[4:4 + length] != algorithm.encode() or len(payload) <= 4 + length):
      raise ValueError
  except ValueError as exc:
    raise RuntimeError('cloudinitsshkey must contain one OpenSSH public key') from exc

  bridge = required('network_bridge')
  zone = ''
  if bridge.startswith('sdn/'):
    parts = bridge.split('/')
    if len(parts) != 3 or not all(parts[1:]):
      raise RuntimeError('invalid SDN bridge; use sdn/zone/vnet')
    _, zone, bridge = parts

  return Settings(node, required('storage', 'proxmox'), dev_id, url, disk, cpu, ram,
                  required('cloudinituser'), required('cloudinitpass'), sshkey,
                  first, gateway, prefix, required('network_dns'), bridge, mtu, zone)


def check_host_tools():
  path = os.get_exec_path()
  commands = ['qm', 'pvesh', 'virt-customize']
  if os.geteuid() != 0:
    path.extend(['/usr/sbin', '/sbin'])
    commands.append('sudo')
  missing = [cmd for cmd in commands if not shutil.which(cmd, path=os.pathsep.join(path))]
  if missing:
    raise RuntimeError(f'missing host commands: {", ".join(missing)}')


def cluster_vms():
  return pvesh_get('/cluster/resources', type='vm')


def local_candidates(cfg, resources):
  return [vm for vm in resources
          if vm.get('type') == 'qemu' and vm.get('node') == cfg.node
          and cfg.dev_id <= int(vm['vmid']) < cfg.dev_id + 10]


def vm_config(cfg, vmid):
  return pvesh_get(f'/nodes/{cfg.node}/qemu/{vmid}/config')


def tags(vm):
  return set(filter(None, vm.get('tags', '').split(';')))


def require_owned(cfg, vmid, *, template=False, name=None):
  valid_id = vmid == cfg.dev_id if template else cfg.dev_id < vmid < cfg.dev_id + 10
  if not valid_id:
    raise RuntimeError(f'VM {vmid} is outside the expected managed VM ID range')
  current = vm_config(cfg, vmid)
  if (cfg.ownership_tag(template=template) not in tags(current)
      or bool(current.get('template')) != template
      or (name is not None and current.get('name') != name)):
    raise RuntimeError(f'VM {vmid} is not the expected managed {"template" if template else "devbox"}')
  return current


def managed_nodes(cfg, resources):
  for vm in local_candidates(cfg, resources):
    vmid = int(vm['vmid'])
    if vmid == cfg.dev_id:
      continue
    current = vm_config(cfg, vmid)
    if cfg.ownership_tag() in tags(current) and not current.get('template'):
      yield vmid, current.get('name') or vm.get('name', '')


def check_host(cfg):
  storage_list = pvesh_get(f'/nodes/{cfg.node}/storage')
  storage = next((item for item in storage_list if item.get('storage') == cfg.storage), None)
  if storage is None:
    raise RuntimeError(f'storage "{cfg.storage}" not found on {cfg.node}')
  if not storage.get('enabled', 1) or not storage.get('active', 1):
    raise RuntimeError(f'storage "{cfg.storage}" is disabled or inactive on {cfg.node}')
  if 'content' in storage and 'images' not in storage['content'].split(','):
    raise RuntimeError(f'storage "{cfg.storage}" does not support VM disk images')

  if cfg.sdn_zone:
    ports = pvesh_get(f'/nodes/{cfg.node}/sdn/zones/{cfg.sdn_zone}/content')
    bridges = [port.get('vnet') for port in ports]
  else:
    ports = pvesh_get(f'/nodes/{cfg.node}/network', type='bridge')
    bridges = [port.get('iface') for port in ports]
  if cfg.network_bridge not in bridges:
    raise RuntimeError(f'bridge "{cfg.network_bridge}" not found on {cfg.node}')
  return 'shared' if storage.get('shared') else 'local'


def devbox_volume(cfg, template):
  volid = template.get('scsi0', '').split(',', 1)[0]
  for volume in pvesh_get(f'/nodes/{cfg.node}/storage/{cfg.storage}/content', vmid=cfg.dev_id):
    if volume.get('volid') == volid:
      return volume
  raise RuntimeError(f'template {cfg.dev_id} has no scsi0 disk on storage "{cfg.storage}"')


def check_template_disk(cfg, template):
  volume = devbox_volume(cfg, template)
  if volume['size'] > cfg.vm_disk * 1024**3:
    raise RuntimeError(f'template disk exceeds configured vm_disk ({cfg.vm_disk} GiB)')
  return volume
