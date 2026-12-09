"""Read-only configuration and Proxmox readiness checks."""

from devbox_config import check_host, check_host_tools, check_template_disk, cluster_vms, local_candidates, require_owned
from devbox_kmsg import kmsg


def run(cfg, args):
  check_host_tools()
  check_host(cfg)
  kmsg('config_host', f'local Proxmox access on {cfg.node} passed')
  kmsg('config_storage', f'{cfg.storage} passed')
  kmsg('config_network', f'{cfg.network_bridge} passed')

  resources = cluster_vms()
  occupied = {int(vm['vmid']) for vm in resources}
  if cfg.dev_id not in occupied:
    kmsg('config_image', f'VM ID {cfg.dev_id} is free. Run python3 devbox.py image create when ready.')
  else:
    if not any(int(vm['vmid']) == cfg.dev_id for vm in local_candidates(cfg, resources)):
      raise RuntimeError(f'template VM ID {cfg.dev_id} is already in use by another cluster resource')
    template = require_owned(cfg, cfg.dev_id, template=True)
    check_template_disk(cfg, template)
    kmsg('config_image', f'template {cfg.dev_id} and its boot disk passed')
  free_ids = sum(vid not in occupied for vid in range(cfg.dev_id + 1, cfg.dev_id + 10))
  kmsg('config_vmids', f'{free_ids} of 9 devbox VM IDs available')
  kmsg('config_check', 'passed')
