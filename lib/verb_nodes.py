#!/usr/bin/env python3

import subprocess

# functions
from devbox_config import *
from devbox_proxmox import clone, prox_destroy
from devbox_pve import pve_run

# passed command
cmd = sys.argv[2]

# map arg if passed
try:
  hostname = sys.argv[3]
except IndexError:
  pass

# define kname
kname = 'nodes_' + cmd

# all commands aside from create/info require a hostname - check them here
if cmd not in ['create', 'info']:

  # for each vmid in list of vms generated in devbox_config
  for vmid in vms:

    # if passed arg matches vmname
    if vmid != dev_id and hostname == vmnames[vmid]:
      kmsg(kname, hostname)

      # terminal
      if cmd == 'terminal':
        kmsg('node_terminal', f'u/p: {cloudinituser} / {cloudinitpass}', 'sys')
        pve_run(['qm', 'terminal', vmid], interactive=True)
        exit(0)

      # ssh command
      if cmd == 'ssh':
        subprocess.run([
          'ssh',
          '-l', cloudinituser, vmip(vmid),
          '-t',                                   # force TTY allocation
          '-o', 'StrictHostKeyChecking=no',
          '-o', 'ServerAliveInterval=15',         # detect dead connections
          '-o', 'ServerAliveCountMax=3',
          '-o', 'ExitOnForwardFailure=yes',
        ], env={**os.environ, 'TERM': os.environ.get('TERM', 'xterm-256color')})
        exit(0)

      # destroy vm
      if cmd == 'destroy':
        prox_destroy(vmid)
        exit(0)

      # reboot
      if cmd == 'reboot':
        pve_run(['qm', 'reboot', vmid])
        exit(0)

  # vm not found
  kmsg(kname, f'{hostname} vm not found', 'err')

# create utility node
if cmd == 'create':

  if hostname not in vmnames.values():
    node_id = next((vid for vid in range(dev_id + 1, dev_id + 10)
                    if vid not in occupied_vmids), None)
    if node_id is None:
      raise RuntimeError('all devbox VM IDs are in use')
    kmsg(kname, f'creating node {node_id}/{hostname}', 'sys')
    clone(node_id, hostname)
  else:
    kmsg(kname, f'node {hostname} already exists')
    devbox_info()

# info
if cmd == 'info':
  devbox_info()
