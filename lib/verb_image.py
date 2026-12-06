#!/usr/bin/env python3

from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import requests

# functions
from devbox_config import *

# proxmox functions
from devbox_proxmox import prox_destroy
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


# define command
cmd = sys.argv[2]
kname = 'image_'

# create image
if cmd == 'create':

  cloud_image = urlsplit(cloud_image_url).path.rsplit('/', 1)[-1]
  if cloud_image in ('', '.', '..'):
    raise RuntimeError('cloud_image_url must include an image filename')
  kmsg(f'{kname}create', f'{cloud_image} {storage}/{dev_id}', 'sys')
  kmsg(f'{kname}download', f'downloading {cloud_image}')
  download_image(cloud_image_url, Path(cloud_image))

  # install qemu-guest-agent into the image
  kmsg(f'{kname}virt-customize', 'configuring image')
  pve_run(['virt-customize', '-a', cloud_image, '--install', 'qemu-guest-agent'])

  image_desc = f'devbox {datetime.now()}'

  if dev_id in occupied_vmids:
    if dev_id not in vms or not template_config().get('template'):
      raise RuntimeError(f'VM ID {dev_id} is occupied by a resource other than the local template')
    prox_destroy(dev_id)

  # qm reads the SSH public keys from a file.
  with NamedTemporaryFile(mode='w', encoding='utf-8') as sshkeys:
    sshkeys.write(cloudinitsshkey + '\n')
    sshkeys.flush()
    pve_run([
      'qm', 'create', dev_id,
      '--cores', 1,
      '--memory', 1024,
      '--bios', 'ovmf',
      '--efidisk0', f'{storage}:0',
      '--machine', 'q35',
      '--cpu', 'cputype=x86-64-v3',
      '--scsihw', 'virtio-scsi-single',
      '--name', 'devboximg',
      '--ostype', 'l26',
      '--scsi2', f'{storage}:cloudinit',
      '--serial0', 'socket',
      '--agent', 'enabled=true',
      '--hotplug', 0,
      '--ciupgrade', 0,
      '--description', image_desc,
      '--ciuser', cloudinituser,
      '--cipassword', cloudinitpass,
      '--sshkeys', sshkeys.name,
    ])

  try:
    disk = f'{storage}:0,import-from={os.path.abspath(cloud_image)},iothread=true,aio=io_uring'
    pve_run(['qm', 'set', dev_id, '--scsi0', disk])
    pve_run(['qm', 'template', dev_id])
  except RuntimeError:
    # This invocation created the VM, so clear it for the next attempt.
    prox_destroy(dev_id)
    raise
  os.replace(cloud_image, cloud_image + '.patched')
  kmsg(f'{kname}qm-import', 'done')

# image info
if cmd == 'info':
  image_info()

# destroy image
if cmd == 'destroy':
  kmsg(f'{kname}destroy', f'{devbox_image_name}/{cloud_image_desc}', 'sys')
  prox_destroy(dev_id)
