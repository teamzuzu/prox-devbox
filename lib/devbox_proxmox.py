#!/usr/bin/env python3

import json
import time
from uuid import uuid4

from devbox_config import require_owned, tags, vm_config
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


def destroy_owned(cfg, vmid, *, template=False, name=None):
  require_owned(cfg, vmid, template=template, name=name)
  if not template and pve_run(['qm', 'status', vmid]).strip() != 'status: stopped':
    require_owned(cfg, vmid, name=name)
    pve_run(['qm', 'stop', vmid])
  require_owned(cfg, vmid, template=template, name=name)
  pve_run(['qm', 'destroy', vmid])


def adopt(cfg, vmid, *, template=False, verify=None):
  current = vm_config(cfg, vmid)
  if bool(current.get('template')) != template:
    raise RuntimeError(f'VM {vmid} is not the expected type for adoption')
  marker = cfg.ownership_tag(template=template)
  existing = tags(current)
  if any(tag.startswith('prox-devbox-') and tag != marker for tag in existing):
    raise RuntimeError(f'VM {vmid} already has a different prox-devbox ownership tag')
  if verify is not None:
    verify(current)
  if marker not in existing:
    # Use the current config digest as a guard against a stale adoption.
    digest = current.get('digest')
    if not digest:
      raise RuntimeError(f'cannot verify the current configuration of VM {vmid}')
    pve_run(['qm', 'set', vmid, '--digest', digest, '--tags', ';'.join(sorted(existing | {marker}))])
  kmsg('adopt', f'VM {vmid} is now managed by prox-devbox')


def rollback_created(cfg, vmid, marker, error):
  """Delete only a guest whose operation-specific description still matches."""
  def verify():
    current = vm_config(cfg, vmid)
    if current.get('description', '').rstrip('\r\n') != marker:
      raise RuntimeError('creation marker no longer matches')
    return current

  try:
    current = verify()
    if not current.get('template') and pve_run(['qm', 'status', vmid]).strip() != 'status: stopped':
      verify()
      pve_run(['qm', 'stop', vmid])
    verify()
    pve_run(['qm', 'destroy', vmid])
  except RuntimeError as cleanup_error:
    raise RuntimeError(f'VM {vmid} provisioning failed: {error}; automatic cleanup did not complete: '
                       f'{cleanup_error}. Inspect VM {vmid} before retrying.') from error
  raise RuntimeError(f'VM {vmid} provisioning failed and the new VM was removed: {error}') from error


def clone(cfg, vmid, hostname):
  ip = f'{cfg.vmip(vmid)}/{cfg.network_mask}'
  kmsg('proxmox_clone', f'{hostname} {ip} {cfg.vm_cpu}c/{cfg.vm_ram}G ram {cfg.vm_disk}G disk')
  require_owned(cfg, cfg.dev_id, template=True)

  marker = f'prox-devbox {hostname} {ip} ({uuid4().hex})'
  pve_run(['qm', 'clone', cfg.dev_id, vmid, '--name', hostname, '--full', 0,
           '--description', marker])
  try:
    current = vm_config(cfg, vmid)
    if current.get('description', '').rstrip('\r\n') != marker or current.get('name') != hostname:
      raise RuntimeError('unable to verify the new clone identity')
    inherited = tags(current) - {cfg.ownership_tag(template=True)}
    pve_run([
      'qm', 'set', vmid,
      '--tags', ';'.join(sorted(inherited | {cfg.ownership_tag()})),
      '--onboot', 1,
      '--cores', cfg.vm_cpu,
      '--memory', cfg.vm_ram * 1024,
      '--balloon', 0,
      '--boot', 'order=scsi0',
      '--net0', f'model=virtio,bridge={cfg.network_bridge},mtu={cfg.network_mtu}',
      '--ipconfig0', f'gw={cfg.network_gw},ip={ip}',
      '--nameserver', cfg.network_dns,
    ])
    pve_run(['qm', 'resize', vmid, 'scsi0', f'{cfg.vm_disk}G'])
    pve_run(['qm', 'start', vmid])
  except RuntimeError as exc:
    rollback_created(cfg, vmid, marker, exc)

  # The guest is usable even if an external readiness probe fails.
  try:
    internet_check(vmid)
  except RuntimeError as exc:
    raise RuntimeError(f'VM {vmid} ({hostname}) was created and kept, but its network check failed: {exc}') from exc


def internet_check(vmid):
  qaexec(vmid, 'curl -s --retry 2 --retry-all-errors --connect-timeout 1 --max-time 2 www.google.com > /dev/null')
