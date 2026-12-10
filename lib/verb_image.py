#!/usr/bin/env python3

import re
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

import requests

from devbox_config import (
  check_host, check_template_disk, cluster_vms, devbox_volume, local_candidates,
  require_owned, tags, vm_config,
)
from devbox_kmsg import kmsg
from devbox_progress import DownloadProgress
from devbox_proxmox import adopt, destroy_owned, rollback_created
from devbox_pve import pve_run


def download_image(url, destination):
  partial = None
  progress = None
  complete = False
  try:
    with requests.get(url, stream=True, timeout=(10, 60)) as response:
      response.raise_for_status()
      progress = DownloadProgress(response.headers)
      with NamedTemporaryFile(dir=destination.parent, suffix='.part', delete=False) as output:
        partial = Path(output.name)
        for chunk in response.iter_content(chunk_size=1024 * 1024):
          output.write(chunk)
          progress.advance(len(chunk))
    partial.replace(destination)
    complete = True
  except (requests.RequestException, OSError) as exc:
    raise RuntimeError(f'unable to download image: {exc}') from exc
  finally:
    if progress is not None:
      progress.finish(complete)
    if partial is not None:
      partial.unlink(missing_ok=True)


def refresh_target(cfg):
  """Return the configured template's digest, or None if the VMID is free."""
  vmid = cfg.dev_id
  resources = cluster_vms()
  if not any(int(vm['vmid']) == vmid for vm in resources):
    return None
  if not any(int(vm['vmid']) == vmid for vm in local_candidates(cfg, resources)):
    raise RuntimeError(f'VMID {vmid} is occupied by something other than a local QEMU template')

  current = vm_config(cfg, vmid)
  if not current.get('template'):
    raise RuntimeError(f'VMID {vmid} is a regular VM, not a template; no changes made')
  if current.get('protection') or current.get('lock'):
    raise RuntimeError(f'template {vmid} is protected or locked; no changes made')

  marker = cfg.ownership_tag(template=True)
  ownership_tags = {tag for tag in tags(current) if tag.startswith('prox-devbox-')}
  # Before ownership tags, devbox wrote this name and description on its templates.
  original_template = current.get('name') == 'devboximg' and re.fullmatch(
    r'devbox [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?',
    current.get('description', '').strip(),
  )
  if ownership_tags != {marker} and (ownership_tags or not original_template):
    raise RuntimeError(f'VMID {vmid} is not a recognised devbox template; no changes made')

  disk = devbox_volume(cfg, current)
  if not disk['volid'].startswith(cfg.storage + ':'):
    raise RuntimeError(f'template {vmid} is not on the configured storage; no changes made')
  if not current.get('digest'):
    raise RuntimeError(f'cannot verify the current configuration of template {vmid}; no changes made')
  return current['digest']


def create(cfg):
  original = refresh_target(cfg)
  check_host(cfg)
  filename = urlsplit(cfg.cloud_image_url).path.rsplit('/', 1)[-1]
  marker = f'devbox {datetime.now().isoformat(timespec="seconds")} ({uuid4().hex})'
  with TemporaryDirectory(prefix='prox-devbox-image-') as directory:
    # A privately owned staging directory prevents overlapping builds clobbering each other.
    image = Path(directory) / filename
    kmsg('image_download', f'downloading {filename}')
    download_image(cfg.cloud_image_url, image)
    pve_run(['virt-customize', '-a', image, '--install', 'qemu-guest-agent'])
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory) as sshkeys:
      sshkeys.write(cfg.cloudinitsshkey + '\n')
      sshkeys.flush()
      if refresh_target(cfg) != original:
        raise RuntimeError(f'VMID {cfg.dev_id} changed during image preparation; retry after checking it')
      if original is not None:
        kmsg('image_refresh', f'refreshing template {cfg.dev_id}', 'sys')
        try:
          # Proxmox checks linked-clone dependencies under its VM lock.
          # Do not bypass that check or continue if destroy fails.
          pve_run(['qm', 'destroy', cfg.dev_id])
        except RuntimeError as exc:
          raise RuntimeError(f'Proxmox refused to remove template {cfg.dev_id}: {exc}. '
                             'No replacement was created.') from exc
      try:
        pve_run([
          'qm', 'create', cfg.dev_id,
          '--cores', 1,
          '--memory', 1024,
          '--bios', 'ovmf',
          '--efidisk0', f'{cfg.storage}:0',
          '--machine', 'q35',
          '--cpu', 'cputype=x86-64-v3',
          '--scsihw', 'virtio-scsi-single',
          '--name', 'devboximg',
          '--ostype', 'l26',
          '--scsi2', f'{cfg.storage}:cloudinit',
          '--serial0', 'socket',
          '--agent', 'enabled=true',
          '--hotplug', 0,
          '--ciupgrade', 0,
          '--description', marker,
          '--tags', cfg.ownership_tag(template=True),
          '--ciuser', cfg.cloudinituser,
          '--cipassword', cfg.cloudinitpass,
          '--sshkeys', sshkeys.name,
        ])
      except RuntimeError as exc:
        if original is not None:
          raise RuntimeError(f'old template {cfg.dev_id} was removed but its replacement could not be created: '
                             f'{exc}. Inspect VMID {cfg.dev_id} before retrying.') from exc
        raise
    try:
      disk = f'{cfg.storage}:0,import-from={image},iothread=true,aio=io_uring'
      pve_run(['qm', 'set', cfg.dev_id, '--scsi0', disk])
      pve_run(['qm', 'template', cfg.dev_id])
    except RuntimeError as exc:
      if original is not None:
        exc = RuntimeError(f'old template {cfg.dev_id} was removed; replacement failed: {exc}')
      rollback_created(cfg, cfg.dev_id, marker, exc)
  kmsg('image_qm-import', 'done')


def run(cfg, args):
  if args.command == 'create':
    create(cfg)
  elif args.command == 'adopt':
    if not any(int(vm['vmid']) == cfg.dev_id for vm in local_candidates(cfg, cluster_vms())):
      raise RuntimeError(f'VM {cfg.dev_id} is not a local QEMU template')
    adopt(cfg, cfg.dev_id, template=True, verify=lambda template: check_template_disk(cfg, template))
  elif args.command == 'destroy':
    if args.vmid is not None and args.vmid != cfg.dev_id:
      raise RuntimeError('configured template VMID changed since confirmation')
    destroy_owned(cfg, cfg.dev_id, template=True)
    kmsg('image_destroy', f'removed template {cfg.dev_id}')
  elif args.command == 'info':
    template = require_owned(cfg, cfg.dev_id, template=True)
    kmsg('image_desc', template.get('description', ''))
    kmsg('image_storage', devbox_volume(cfg, template)['volid'])
