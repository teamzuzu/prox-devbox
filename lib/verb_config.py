"""Read-only configuration and Proxmox readiness checks."""

from devbox_config import (
  dev_id, devbox_volume, network_bridge, node, occupied_vmids, storage,
  template_config, vm_disk, vms,
)
from devbox_kmsg import kmsg

kmsg('config_host', f'local Proxmox access on {node} passed')
kmsg('config_storage', f'{storage} passed')
kmsg('config_network', f'{network_bridge} passed')

if dev_id not in occupied_vmids:
  kmsg('config_image', f'VM ID {dev_id} is free. Run python3 devbox.py image create when ready.')
else:
  if dev_id not in vms:
    raise RuntimeError(f'template VM ID {dev_id} is already in use by another cluster resource')
  template = template_config()
  if not template.get('template'):
    raise RuntimeError(f'VM ID {dev_id} belongs to a VM that is not a template')
  volume = devbox_volume(template)
  if not volume:
    raise RuntimeError(f'template {dev_id} has no scsi0 disk on storage "{storage}"')
  if volume['size'] > vm_disk * 1024**3:
    raise RuntimeError(f'template disk exceeds the configured vm_disk of {vm_disk} GiB')
  kmsg('config_image', f'template {dev_id} and its boot disk passed')

free_ids = sum(vid not in occupied_vmids for vid in range(dev_id + 1, dev_id + 10))
kmsg('config_vmids', f'{free_ids} of 9 devbox VM IDs available')
kmsg('config_check', 'passed')
