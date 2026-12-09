#!/usr/bin/env python3

import argparse
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'lib'))
from devbox_config import CONFIG_PATH, load_settings
from devbox_ini import init_devbox_ini
from devbox_kmsg import kmsg


def main(argv=None):
  parser = argparse.ArgumentParser(description='Manage local Proxmox devboxes')
  verbs = parser.add_subparsers(dest='verb', required=True)
  for verb, commands in {
    'config': {'check': None},
    'image': {'info': None, 'create': None, 'destroy': None, 'adopt': None},
    'nodes': {'info': None, 'create': 'hostname', 'destroy': 'hostname',
              'terminal': 'hostname', 'ssh': 'hostname', 'reboot': 'hostname', 'adopt': 'vmid'},
  }.items():
    actions = verbs.add_parser(verb).add_subparsers(dest='command', required=True)
    for command, argument in commands.items():
      action = actions.add_parser(command)
      if command == 'destroy':
        action.add_argument('--vmid', type=int, help='refuse if the target VMID has changed')
      if argument:
        action.add_argument(argument, type=int if argument == 'vmid' else str)

  argv = sys.argv[1:] if argv is None else argv
  try:
    if not argv:
      if CONFIG_PATH.exists():
        parser.print_help()
      else:
        init_devbox_ini(CONFIG_PATH)
      return 0
    args = parser.parse_args(argv)
    if not CONFIG_PATH.exists():
      raise RuntimeError('devbox.ini is missing. Run python3 devbox.py to generate it.')
    cfg = load_settings()
    return importlib.import_module('verb_' + args.verb).run(cfg, args) or 0
  except (RuntimeError, OSError) as exc:
    kmsg('devbox_error', str(exc), 'err')
    return 1


if __name__ == '__main__':
  sys.exit(main())
