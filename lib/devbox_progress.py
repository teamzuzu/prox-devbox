"""Terminal-only progress for a streamed image download."""

import os
import sys
from shutil import get_terminal_size
from time import monotonic

from termcolor import colored


class DownloadProgress:
  def __init__(self, headers):
    self.stream = sys.stderr
    self.enabled = sys.stdout.isatty() and self.stream.isatty() and os.environ.get('TERM') != 'dumb'
    self.total = None
    self.received = 0
    self.last_draw = None
    if self.enabled and headers.get('Content-Encoding', 'identity').lower() == 'identity':
      try:
        size = int(headers.get('Content-Length', '0'))
      except (TypeError, ValueError):
        size = 0
      self.total = size if size > 0 else None

  def advance(self, count):
    if not self.enabled:
      return
    self.received += count
    # Show 100% only after the completed download has been moved into place.
    if self.received == self.total:
      return
    now = monotonic()
    if self.last_draw is None or now - self.last_draw >= 0.1:
      self.last_draw = now
      self._draw()

  def finish(self, complete):
    if not self.enabled:
      return
    if complete:
      self._draw(end='\n')
    elif self.last_draw is not None:
      self._write('\r\x1b[2K')

  def _draw(self, end=''):
    label = colored('Downloading', 'cyan', attrs=['bold'])
    amount = f'{self.received / 2**20:.1f} MiB'
    meter = ''
    if self.total and self.received <= self.total:
      percent = self.received * 100 // self.total
      amount = f'{self.received / 2**20:.1f} / {self.total / 2**20:.1f} MiB'
      fraction = f'{percent:3d}%'
      width = min(26, get_terminal_size().columns - len(amount) - 23)
      if width >= 8:
        filled = self.received * width // self.total
        active = colored('=' * filled, 'cyan', attrs=['bold'])
        inactive = colored('-' * (width - filled), 'white', attrs=['dark'])
        meter = f'[{active}{inactive}] '
      meter += f'{fraction}  '
    self._write(f'\r\x1b[2K{label}  {meter}{amount}{end}')

  def _write(self, text):
    try:
      self.stream.write(text)
      self.stream.flush()
    except (OSError, ValueError):
      # Losing the terminal should not interrupt the download.
      self.enabled = False
