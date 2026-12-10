#!/usr/bin/env python3

from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

import requests

from devbox_config import check_host, check_template_disk, cluster_vms, devbox_volume, local_candidates, require_owned
from devbox_kmsg import kmsg
from devbox_proxmox import adopt, destroy_owned, rollback_created
from devbox_pve import pve_run


def download_image(url, destination):
  partial = None
  try:
    with requests.get(url, stream=True, timeout=(10, 60)) as response:
      response.raise_for_status()
      with NamedTemporaryFile(dir=destination.parent, suffix='.part', delete=False) as output:
        partial = Path(output.name)
        for chunk in response.iter_content(chunk_size=1024 * 1024):
          output.write(chunk)
    partial.replace(destination)
  except (requests.RequestException, OSError) as exc:
    raise RuntimeError(f'unable to download image: {exc}') from exc
  finally:
    if partial is not None:
      partial.unlink(missing_ok=True)


def create(cfg):
  if any(int(vm['vmid']) == cfg.dev_id for vm in cluster_vms()):
    raise RuntimeError(f'VM ID {cfg.dev_id} is already in use; image create does not replace existing VMs')
  check_host(cfg)
  filename = urlsplit(cfg.cloud_image_url).path.rsplit('/', 1)[-1]
  marker = f'devbox {datetime.now().isoformat(timespec="seconds")} ({uuid4().hex})'
  with TemporaryDirectory(prefix='prox-devbox-image-') as directory:
    # A privately owned staging directory prevents overlapping builds clobbering each other.
    image = Path(directory) / filename
    kmsg('image_download', f'downloading {filename}')
    download_image(cfg.cloud_image_url, image)
    pve_run(['virt-customize', '-a', image, '--install', 'qemu-guest-agent'])
    if any(int(vm['vmid']) == cfg.dev_id for vm in cluster_vms()):
      raise RuntimeError(f'VM ID {cfg.dev_id} became occupied during image preparation')
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory) as sshkeys:
      sshkeys.write(cfg.cloudinitsshkey + '\n')
      sshkeys.flush()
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
    try:
      disk = f'{cfg.storage}:0,import-from={image},iothread=true,aio=io_uring'
      pve_run(['qm', 'set', cfg.dev_id, '--scsi0', disk])
      pve_run(['qm', 'template', cfg.dev_id])
    except RuntimeError as exc:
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
