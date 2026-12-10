"""CLI operations for managed devboxes."""

import os
import re
import subprocess

from devbox_config import check_host, check_template_disk, cluster_vms, local_candidates, managed_nodes, require_owned
from devbox_kmsg import kmsg
from devbox_proxmox import adopt, clone, destroy_owned
from devbox_pve import pve_run


def run(cfg, args):
  command = args.command
  resources = cluster_vms()
  if command == 'adopt':
    if not cfg.dev_id < args.vmid < cfg.dev_id + 10:
      raise RuntimeError('node adoption requires a VMID in the configured node range')
    candidates = {int(vm['vmid']) for vm in local_candidates(cfg, resources)}
    if args.vmid not in candidates:
      raise RuntimeError(f'VM {args.vmid} is not a local QEMU guest')
    adopt(cfg, args.vmid)
    return 0

  if command == 'info':
    candidates = sorted(local_candidates(cfg, resources), key=lambda vm: int(vm['vmid']))
    for vm in candidates:
      vmid = int(vm['vmid'])
      if vmid != cfg.dev_id and not vm.get('template'):
        hostname = vm.get('name', '')
        kmsg(f'{vmid}_[{cfg.node}]-{hostname}', f'{cfg.vmip(vmid)}/{cfg.network_mask}')
    return 0

  nodes = list(managed_nodes(cfg, resources))
  hostname = args.hostname
  matches = [vmid for vmid, name in nodes if name == hostname]
  if command == 'create':
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', hostname):
      raise RuntimeError('hostname must be a DNS label of 1 to 63 letters, digits or hyphens')
    if matches:
      raise RuntimeError(f'managed node "{hostname}" already exists (VMID {matches[0]})')
    if any(vm.get('name') == hostname for vm in local_candidates(cfg, resources)):
      raise RuntimeError(f'hostname "{hostname}" is already used by a VM in the configured range')
    occupied = {int(vm['vmid']) for vm in resources}
    vmid = next((vid for vid in range(cfg.dev_id + 1, cfg.dev_id + 10) if vid not in occupied), None)
    if vmid is None:
      raise RuntimeError('all devbox VM IDs are in use')
    check_host(cfg)
    template = require_owned(cfg, cfg.dev_id, template=True)
    check_template_disk(cfg, template)
    clone(cfg, vmid, hostname)
    return 0

  if len(matches) != 1:
    raise RuntimeError(f'expected one managed VM named "{hostname}", found {len(matches)}')
  vmid = matches[0]
  if command == 'destroy' and args.vmid is not None and args.vmid != vmid:
    raise RuntimeError('node VMID changed since confirmation')
  require_owned(cfg, vmid, name=hostname)
  if command == 'destroy':
    destroy_owned(cfg, vmid, name=hostname)
    kmsg('destroy_devbox', hostname)
  elif command == 'reboot':
    pve_run(['qm', 'reboot', vmid])
  elif command == 'terminal':
    kmsg('node_terminal', f'Login as {cfg.cloudinituser}; use the password in devbox.ini.', 'sys')
    pve_run(['qm', 'terminal', vmid], interactive=True)
  elif command == 'ssh':
    result = subprocess.run([
      'ssh', '-l', cfg.cloudinituser, cfg.vmip(vmid), '-t',
      '-o', 'StrictHostKeyChecking=no', '-o', 'ServerAliveInterval=15',
      '-o', 'ServerAliveCountMax=3', '-o', 'ExitOnForwardFailure=yes',
    ], env={**os.environ, 'TERM': os.environ.get('TERM', 'xterm-256color')})
    return result.returncode if result.returncode >= 0 else 128 - result.returncode
  return 0
