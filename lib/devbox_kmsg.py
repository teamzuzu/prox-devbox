#!/usr/bin/env python3

# import
from termcolor import cprint

# kmsg
def kmsg(kname = 'devbox', msg = 'no msg', sev = 'info'):

  # Keep the label text stable for non-interactive callers.
  knamea = kname.split('_')

  # print cluster name
  cprint(knamea[0], "magenta", attrs=["bold"], end='')
  cprint(':', "cyan", end='')

  try:
    if knamea[1] and sev == 'info':
      cprint(knamea[1], "cyan", attrs=["bold"], end='')
    if knamea[1] and sev == 'err':
      cprint(knamea[1], "red", attrs=["bold"], end='')
    if knamea[1] and sev == 'sys':
      cprint(knamea[1], "yellow", attrs=["bold"], end='')
  except IndexError:
    cprint('parse error ', "magenta", attrs=["bold"], end='')
    print(kname, msg)

  # final output
  cprint(': ', "cyan", end='')
  print(msg)
