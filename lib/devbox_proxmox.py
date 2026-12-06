#!/usr/bin/env python3

import json
import time

from devbox_config import (
  dev_id, network_bridge, network_dns, network_gw, network_mask, network_mtu,
  vm_cpu, vm_disk, vm_ram, vmip, vmnames,
)
from devbox_kmsg import kmsg
from devbox_pve import pve_run


def qaexec(vmid: int, cmd='uptime'):
  for attempt in range(30):
    try:
      pve_run(['qm', 'agent', vmid, 'ping'])
      break
    except RuntimeError as exc:
      if attempt == 29:
        raise RuntimeError(f'guest agent on VM {vmid} did not respond: {exc}') from exc
      time.sleep(1)

  output = pve_run(['qm', 'guest', 'exec', vmid, '--timeout', 30, '--', 'sh', '-c', cmd])
  try:
    result = json.loads(output)
  except ValueError as exc:
    raise RuntimeError(f'invalid guest-agent response from VM {vmid}') from exc
  if not result.get('exited') or result.get('exitcode') != 0:
    detail = result.get('err-data') or result.get('out-data') or ''
    raise RuntimeError(f'guest command on VM {vmid} failed: {detail.strip()}')
  return result.get('out-data', '').strip()


def prox_destroy(vmid: int):
  if vmid != dev_id and pve_run(['qm', 'status', vmid]).strip() != 'status: stopped':
    pve_run(['qm', 'stop', vmid])
  pve_run(['qm', 'destroy', vmid])
  if vmid != dev_id:
    kmsg('destroy_devbox', vmnames[vmid])


def clone(vmid: int, hostname: str):
  ip = f'{vmip(vmid)}/{network_mask}'
  kmsg('proxmox_clone', f'{hostname} {ip} {vm_cpu}c/{vm_ram}G ram {vm_disk}G disk')

  pve_run(['qm', 'clone', dev_id, vmid, '--name', hostname, '--full', 0])
  pve_run([
    'qm', 'set', vmid,
    '--onboot', 1,
    '--cores', vm_cpu,
    '--memory', vm_ram * 1024,
    '--balloon', 0,
    '--boot', 'order=scsi0',
    '--net0', f'model=virtio,bridge={network_bridge},mtu={network_mtu}',
    '--ipconfig0', f'gw={network_gw},ip={ip}',
    '--nameserver', network_dns,
    '--description', f'{vmid}:{hostname}:{ip}',
  ])
  pve_run(['qm', 'resize', vmid, 'scsi0', f'{vm_disk}G'])
  pve_run(['qm', 'start', vmid])
  internet_check(vmid)


def internet_check(vmid):
  cmd = 'curl -s --retry 2 --retry-all-errors --connect-timeout 1 --max-time 2 www.google.com > /dev/null'
  try:
    qaexec(vmid, cmd)
  except RuntimeError as exc:
    raise RuntimeError(f'VM {vmid} internet access check failed: {exc}') from exc
