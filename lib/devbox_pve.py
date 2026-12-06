"""Run Proxmox commands on the local host."""

import json
import os
import subprocess


def pve_run(args, *, interactive=False, timeout=None):
  command = [str(arg) for arg in args]
  if os.geteuid() != 0:
    command = ['sudo', '-n', '--', *command]

  try:
    result = subprocess.run(command, text=True, capture_output=not interactive, timeout=timeout)
  except subprocess.TimeoutExpired as exc:
    raise RuntimeError(f'{args[0]} {args[1]} timed out after {timeout} seconds') from exc
  except OSError as exc:
    raise RuntimeError(f'unable to run {args[0]}: {exc}') from exc

  if result.returncode:
    detail = (result.stderr or result.stdout or '').strip()
    raise RuntimeError(f'{args[0]} {args[1]} failed ({result.returncode}): {detail}')

  return result.stdout


def pvesh_get(path, **options):
  args = ['pvesh', 'get', path, '--output-format', 'json']
  for key, value in options.items():
    args.extend([f'--{key}', value])
  try:
    return json.loads(pve_run(args, timeout=30))
  except ValueError as exc:
    raise RuntimeError(f'invalid JSON from pvesh get {path}') from exc
