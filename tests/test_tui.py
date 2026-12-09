import unittest
from types import SimpleNamespace
from unittest.mock import patch

from devbox_tui import ConfirmDestroyModal, DevboxTUI


class DestroyConfirmation(unittest.IsolatedAsyncioTestCase):
  async def test_cancel_and_confirm_node_deletion(self):
    app = DevboxTUI()
    with patch('devbox_tui._cfg', SimpleNamespace(dev_id=600)), \
         patch('devbox_tui._node_list', return_value=[(601, 'example', '192.0.2.2/24')]), \
         patch.object(app, '_refresh_all'), patch.object(app, '_run') as run:
      async with app.run_test() as pilot:
        app._flow_destroy()
        await pilot.pause()
        await pilot.click('#n-601')
        await pilot.pause()
        self.assertIsInstance(app.screen, ConfirmDestroyModal)
        self.assertEqual(app.screen._target, 'example (VMID 601)')
        await pilot.click('#cancel-destroy')
        await pilot.pause()
        run.assert_not_called()

        app._flow_destroy()
        await pilot.pause()
        await pilot.click('#n-601')
        await pilot.pause()
        await pilot.click('#confirm-destroy')
        await pilot.pause()
        run.assert_called_once_with(['nodes', 'destroy', 'example', '--vmid', '601'])
