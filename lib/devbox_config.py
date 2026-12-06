#!/usr/bin/env python3

import os
from base64 import b64decode
import shutil
import socket
import sys
from configparser import ConfigParser, Error as ConfigError
from ipaddress import IPv4Address, IPv4Network
from urllib.parse import urlsplit

from devbox_kmsg import kmsg
from devbox_pve import pvesh_get

# read ini file into config - look relative to this file's parent directory
_config_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
devbox_config = ConfigParser()
try:
  devbox_config.read(os.path.join(_config_dir, 'devbox.ini'))
except ConfigError as exc:
  raise RuntimeError(f'devbox.ini parse error ({type(exc).__name__})') from exc

checking_config = sys.argv[1:3] == ['config', 'check']

# kname
kname = 'devbox_config-check'

# check section and value exists in devbox.ini
def conf_check(section, value):

  # check option exists
  if not devbox_config.has_option(section, value):
    kmsg(kname, f'[{section}]/{value} is missing', 'err')
    exit(1)

  # check value is not blank (s3 section ok)
  try:
    config_item = devbox_config.get(section, value)
  except ConfigError as exc:
    raise RuntimeError(f'invalid INI value for [{section}]/{value}') from exc
  if config_item == '' and section not in ['s3']:
    kmsg(kname, f'[{section}]/{value} - a value is required', 'err')
    exit(1)

  # int check
  if value in ['vm_cpu', 'vm_ram', 'vm_disk', 'dev_id', 'network_mtu']:
    try:
      int(config_item)
    except ValueError:
      kmsg(kname, f'[{section}]/{value} should be numeric: {config_item}', 'err')
      exit(1)
    return int(config_item)

  return config_item

# check config vars
dev_id = conf_check('devbox', 'dev_id')
if dev_id < 100:
  kmsg(kname, 'dev_id is too low - should be over 100', 'err')
  exit(1)

# proxmox
node = socket.gethostname().split('.')[0]
configured_node = devbox_config.get('proxmox', 'node', raw=True, fallback='').strip()
if configured_node and configured_node != node:
  kmsg(kname, f'run devbox on the configured Proxmox node "{configured_node}" (this host is "{node}")', 'err')
  exit(1)
storage = conf_check('proxmox', 'storage')

# devbox config checks
cloud_image_url = conf_check('devbox', 'cloud_image_url')
vm_disk = conf_check('devbox', 'vm_disk')
vm_cpu = conf_check('devbox', 'vm_cpu')
vm_ram = conf_check('devbox', 'vm_ram')

# cloudinit
cloudinituser = conf_check('devbox', 'cloudinituser')
cloudinitpass = conf_check('devbox', 'cloudinitpass')

cloudinitsshkey = conf_check('devbox', 'cloudinitsshkey')

# network
network_ip = conf_check('devbox', 'network_ip')
network_gw = conf_check('devbox', 'network_gw')
network_mask = conf_check('devbox', 'network_mask')
network_dns = conf_check('devbox', 'network_dns')
network_bridge = conf_check('devbox', 'network_bridge')
network_mtu = conf_check('devbox', 'network_mtu')

def check_settings():
  if min(vm_cpu, vm_ram, vm_disk, network_mtu) < 1:
    raise RuntimeError('vm_cpu, vm_ram, vm_disk and network_mtu must be positive')
  if dev_id + 9 > 999999999:
    raise RuntimeError('dev_id leaves insufficient room for nine Proxmox VM IDs')
  try:
    image_url = urlsplit(cloud_image_url)
  except ValueError as exc:
    raise RuntimeError('cloud_image_url must be a valid HTTP or HTTPS image URL') from exc
  if image_url.scheme not in ('http', 'https') or not image_url.hostname or not image_url.path.rsplit('/', 1)[-1]:
    raise RuntimeError('cloud_image_url must be an HTTP or HTTPS URL with an image filename')
  try:
    first = IPv4Address(network_ip)
    gateway = IPv4Address(network_gw)
    prefix = int(network_mask)
    subnet = IPv4Network((first, prefix), strict=False)
  except ValueError as exc:
    raise RuntimeError('set network_ip and network_gw to IPv4 addresses and network_mask to a CIDR prefix') from exc
  # vmip increments the last octet, and the template reserves the first address.
  if int(first) % 256 + 9 > 255 or gateway not in subnet:
    raise RuntimeError('the devbox IP range must fit in the last octet and the gateway must be in its subnet')
  last = first + 9
  if first <= subnet.network_address or last >= subnet.broadcast_address or first <= gateway <= last:
    raise RuntimeError('network_ip must leave ten usable addresses in the subnet, excluding network_gw')

  key = cloudinitsshkey.split()
  try:
    algorithm, encoded = key[:2]
    payload = b64decode(encoded, validate=True)
    length = int.from_bytes(payload[:4], 'big')
    if (not algorithm.startswith(('ssh-', 'ecdsa-', 'sk-'))
        or payload[4:4 + length] != algorithm.encode() or len(payload) <= 4 + length):
      raise ValueError
  except ValueError as exc:
    raise RuntimeError('cloudinitsshkey must contain an OpenSSH public key') from exc


def check_host_tools():
  path = os.get_exec_path()
  if os.geteuid() != 0:
    path.extend(['/usr/sbin', '/sbin'])
  commands = ['qm', 'pvesh', 'virt-customize']
  if os.geteuid() != 0:
    commands.append('sudo')
  missing = [command for command in commands if not shutil.which(command, path=os.pathsep.join(path))]
  if missing:
    raise RuntimeError(f'missing host commands on {node}: {", ".join(missing)}')


if checking_config:
  check_settings()
  kmsg('config_ini', 'devbox.ini settings passed')
  check_host_tools()

# vmip increments the last octet of the configured starting address.
network_base, network_ip_prefix = network_ip.rsplit('.', 1)
network_base += '.'
network_ip_prefix = int(network_ip_prefix)


def cluster_vms():
  return pvesh_get('/cluster/resources', type='vm')


def local_devboxes(resources):
  return [
    vm for vm in resources
    if vm.get('type') == 'qemu' and vm.get('node') == node
    and dev_id <= int(vm['vmid']) < dev_id + 10
  ]


def template_config():
  return pvesh_get(f'/nodes/{node}/qemu/{dev_id}/config')


def devbox_volume(template=None):
  # Read the actual boot disk from the template. Volume names vary by backend.
  if template is None:
    if not any(int(vm['vmid']) == dev_id for vm in local_devboxes(cluster_vms())):
      return None
    template = template_config()
  if not template.get('template'):
    return None
  volume = template.get('scsi0', '').split(',', 1)[0]
  for item in pvesh_get(f'/nodes/{node}/storage/{storage}/content', vmid=dev_id):
    if item.get('volid') == volume:
      return item
  return None


resources = cluster_vms()
occupied_vmids = {int(vm['vmid']) for vm in resources}
local_vms = local_devboxes(resources)
vms = dict(sorted((int(vm['vmid']), vm['node']) for vm in local_vms))
vmnames = {int(vm['vmid']): vm.get('name', '') for vm in local_vms}

# get list of storage in the cluster
storage_list = pvesh_get(f'/nodes/{node}/storage')

# detect storage type
storage_type = None
for local_storage in storage_list:
  if storage == local_storage.get("storage"):
    if checking_config:
      if not local_storage.get('enabled', 1) or not local_storage.get('active', 1):
        raise RuntimeError(f'storage "{storage}" is disabled or inactive on {node}')
      if 'content' in local_storage and 'images' not in local_storage['content'].split(','):
        raise RuntimeError(f'storage "{storage}" does not support VM disk images')
    storage_type = 'shared' if local_storage.get("shared") else 'local'
    break

# if no storage_type, no matched storage was found
if storage_type is None:
  kmsg(kname, f'"{storage}" not found. discovered storage:', 'err')
  for discovered_storage in storage_list:
    print(' - ' + discovered_storage.get("storage"))
  exit(1)

# Check the configured bridge or SDN vnet.
if not network_bridge.startswith('sdn/'):

  # discover available traditional bridges
  discovered_bridges = [bridge.get('iface', None) for bridge in pvesh_get(f'/nodes/{node}/network', type='bridge')]

# sdn bridges / zones
else:
  sdn_params = network_bridge.split('/')
  if len(sdn_params) != 3 or not all(sdn_params[1:]):
    raise RuntimeError(f'invalid SDN bridge "{network_bridge}". Use sdn/zone/vnet.')
  _, zone, network_bridge = sdn_params

  # discover available sdn bridges
  discovered_bridges = [bridge.get('vnet', None) for bridge in pvesh_get(f'/nodes/{node}/sdn/zones/{zone}/content')]

# check configured bridge is in list
if network_bridge not in discovered_bridges:
  kmsg(kname, f'"{network_bridge}" not found. valid bridges: {discovered_bridges}', 'err')
  exit(1)

# dummy cloud_image_vars overwritten below
cloud_image_size = 0
cloud_image_desc = ''

# skip image check if image create is passed
if not checking_config and sys.argv[1:3] != ['image', 'create']:

  # check image exists
  cloud_image_data = devbox_volume()
  if not cloud_image_data:
    kmsg(kname, 'image not found - please run "devbox image create"', 'err')
    exit(1)

  # get image info
  try:
    devbox_image_name = cloud_image_data['volid']

    # check image not too large for configured disk
    cloud_image_size = int(cloud_image_data['size'] / 1073741824)
    if cloud_image_size > vm_disk:
      kmsg(kname, f'image size ({cloud_image_size}G) is greater than configured vm_disk ({vm_disk}G)', 'err')
      exit(1)

    # get image created and desc from template
    cloud_image_desc = template_config().get('description', '')

  except Exception as e:
    kmsg(kname, f'failed to get image info: {e}', 'err')
    exit(1)

# end of checks
# functions used in other code

# return ip for vmid
def vmip(vmid: int):
  # last number of network + ( vmid - dev_id )
  # eg 160 + ( 601 - 600 ) = 161
  ip = f'{network_base}{(network_ip_prefix + (vmid - dev_id))}'
  return ip

# print image info
def image_info():
  kname = 'image_'
  kmsg(f'{kname}desc', cloud_image_desc)
  kmsg(f'{kname}storage', f'{devbox_image_name} ({storage_type})')

# devbox info
def devbox_info():
  for vmid in vms:
    if not dev_id == vmid:
      hostname = vmnames[vmid]
      vmstatus = f'{vmip(vmid)}/{network_mask}'
      kmsg(f'{vmid}_[{vms[vmid]}]-{hostname}', f'{vmstatus}')
