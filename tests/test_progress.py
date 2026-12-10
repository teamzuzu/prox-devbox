import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import requests

import devbox  # adds the project's lib directory
from verb_image import download_image


class Terminal(io.StringIO):
  def isatty(self):
    return True


class Response:
  def __init__(self, headers, *, interrupted=False):
    self.headers = headers
    self.interrupted = interrupted

  def __enter__(self):
    return self

  def __exit__(self, *args):
    return False

  def raise_for_status(self):
    pass

  def iter_content(self, chunk_size):
    for chunk in (b'hello ', b'world'):
      yield chunk
      if self.interrupted:
        raise requests.ConnectionError('interrupted')


class DownloadPresentation(unittest.TestCase):
  def render(self, response, *, stdout=Terminal, stderr=Terminal, term='xterm-256color'):
    with tempfile.TemporaryDirectory() as temp:
      target = Path(temp) / 'image'
      with patch('verb_image.requests.get', return_value=response), \
           patch.dict(os.environ, {'TERM': term, 'NO_COLOR': '1', 'COLUMNS': '80'}), \
           redirect_stdout(stdout()) as out, redirect_stderr(stderr()) as err:
        if response.interrupted:
          with self.assertRaisesRegex(RuntimeError, 'unable to download image: interrupted'):
            download_image('https://example.invalid/image', target)
          self.assertEqual(list(Path(temp).iterdir()), [])
        else:
          download_image('https://example.invalid/image', target)
          self.assertEqual(target.read_bytes(), b'hello world')
      self.assertEqual(out.getvalue(), '')
      return err.getvalue()

  def test_terminal_shows_real_bytes_and_percent(self):
    progress = self.render(Response({'Content-Length': '11'}))
    self.assertIn('54%', progress)
    self.assertIn('[==========================] 100%', progress)
    self.assertTrue(progress.endswith('\n'))

  def test_no_progress_when_piped_or_term_is_dumb(self):
    response = Response({'Content-Length': '11'})
    self.assertEqual(self.render(response, stdout=io.StringIO), '')
    self.assertEqual(self.render(response, stderr=io.StringIO), '')
    self.assertEqual(self.render(response, term='dumb'), '')

  def test_unknown_or_encoded_length_uses_transfer_count_without_percent(self):
    for headers in ({}, {'Content-Length': '11', 'Content-Encoding': 'gzip'}):
      with self.subTest(headers=headers):
        progress = self.render(Response(headers))
        self.assertIn('MiB', progress)
        self.assertNotIn('%', progress)

  def test_interruption_clears_the_bar_and_keeps_original_error(self):
    progress = self.render(Response({'Content-Length': '11'}, interrupted=True))
    self.assertTrue(progress.endswith('\r\x1b[2K'))
    self.assertNotIn('100%', progress)
