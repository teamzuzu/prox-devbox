#!/usr/bin/env python3

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

from termcolor import colored

sys.path.insert(0, str(Path(__file__).resolve().parent / 'lib'))
from devbox_config import CONFIG_PATH, load_settings
from devbox_ini import init_devbox_ini
from devbox_kmsg import kmsg


COMMANDS = {
  'config': {'check': ''},
  'image': {'info': '', 'create': '', 'update': '', 'destroy': '', 'adopt': ''},
  'nodes': {'info': '', 'create': 'hostname', 'destroy': 'hostname',
            'terminal': 'hostname', 'ssh': 'hostname', 'reboot': 'hostname',
            'adopt': 'vmid'},
}
HELP = ('-h', '--help')


def menu_colour(text, colour, **kwargs):
  return colored(text, colour, **kwargs) if sys.stdout.isatty() else text


def verbs_help():
  kmsg('devbox_usage', '[verb] [command]')
  print(menu_colour('verbs:', 'magenta', attrs=['bold']))
  for verb in COMMANDS:
    print(f'- {menu_colour(verb, "cyan")}')


def command_hint(verb, command, *, show_options=False):
  argument = COMMANDS[verb][command]
  hint = f'{command} [{argument}]' if argument else command
  if show_options and command == 'destroy':
    hint += ' [--vmid VMID]'
  kmsg(f'devbox_{verb}', hint)


def cmds_help(verb):
  kmsg(f'devbox_{verb}', '[command]')
  print(menu_colour('commands:', 'magenta', attrs=['bold']))
  for command, argument in COMMANDS[verb].items():
    if command == 'adopt':  # An explicit migration step documented in the README.
      continue
    name = menu_colour(command, 'cyan')
    print(f'- {name} [{argument}]' if argument else f'- {name}')


def main(argv=None):
  argv = sys.argv[1:] if argv is None else argv
  try:
    if not argv:
      if CONFIG_PATH.exists():
        verbs_help()
      else:
        init_devbox_ini(CONFIG_PATH)
      return 0
    verb, *rest = argv
    if verb in HELP:
      verbs_help()
      return 0
    if verb not in COMMANDS:
      kmsg('devbox_error', f'unknown verb: "{verb}"', 'err')
      verbs_help()
      return 1
    if not rest or rest[0] in HELP:
      cmds_help(verb)
      return 0
    command, *rest = rest
    if command not in COMMANDS[verb]:
      kmsg('devbox_error', f'unknown command: "{command}"', 'err')
      cmds_help(verb)
      return 1
    argument = COMMANDS[verb][command]
    if rest in (['-h'], ['--help']) or (argument and not rest):
      command_hint(verb, command, show_options=bool(rest))
      return 0

    args = SimpleNamespace(verb=verb, command=command, vmid=None)
    if command == 'destroy' and '--vmid' in rest:
      index = rest.index('--vmid')
      if index + 1 == len(rest) or not rest[index + 1].isascii() or not rest[index + 1].isdecimal():
        raise RuntimeError('--vmid requires a numeric VMID')
      args.vmid = int(rest[index + 1])
      del rest[index:index + 2]
    if (not argument and rest) or (argument and (len(rest) != 1 or rest[0].startswith('-'))):
      command_hint(verb, command)
      raise RuntimeError('unexpected or missing argument')
    if argument == 'hostname':
      args.hostname = rest[0]
    elif argument == 'vmid':
      if not rest[0].isascii() or not rest[0].isdecimal():
        raise RuntimeError('expected a numeric VMID')
      args.vmid = int(rest[0])

    if verb == 'image' and command == 'update':
      raise RuntimeError('image update is not implemented; no changes made.')
    if not CONFIG_PATH.exists():
      raise RuntimeError('devbox.ini is missing. Run python3 devbox.py to generate it.')
    cfg = load_settings()
    return importlib.import_module('verb_' + verb).run(cfg, args) or 0
  except (RuntimeError, OSError) as exc:
    kmsg('devbox_error', str(exc), 'err')
    return 1


if __name__ == '__main__':
  sys.exit(main())
