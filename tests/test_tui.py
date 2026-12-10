import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from textual.widgets import DataTable, Input

from devbox_tui import ConfirmActionModal, CreateNodeModal, DevboxTUI, _node_rows


CONFIG = SimpleNamespace(
    dev_id=600, node="lab", network_mask=24, vmip=lambda vmid: f"192.0.2.{vmid - 599}",
)


def guest(vmid, name, status="running", **kwargs):
    return {"type": "qemu", "vmid": vmid, "node": "lab", "name": name, "status": status, **kwargs}


class TUIWorkflow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.resources = [guest(602, "one"), guest(603, "two", "stopped")]
        for patcher in (
            patch("devbox_tui._cfg", CONFIG),
            patch("devbox_tui.cluster_vms", side_effect=lambda: self.resources),
        ):
            mock = patcher.start()
            if patcher.attribute == "cluster_vms":
                self.cluster = mock
            self.addCleanup(patcher.stop)

    async def test_keyboard_opens_ssh_and_console_for_highlighted_vm(self):
        app = DevboxTUI()
        with patch("devbox_tui.require_owned") as ownership, patch.object(app, "_run_interactive") as launch:
            async with app.run_test(size=(80, 24)) as pilot:
                await app.workers.wait_for_complete()
                await pilot.pause()
                table = app.query_one("#nodes-table", DataTable)
                self.assertTrue(table.has_focus)
                self.assertEqual(table.row_count, 2)
                await pilot.click("#nodes-table", offset=(3, 2))
                launch.assert_not_called()
                table.move_cursor(row=0)
                await pilot.press("down", "enter")
                await app.workers.wait_for_complete()
                launch.assert_called_once_with(["nodes", "ssh", "two"])
                ownership.assert_called_with(CONFIG, 603, name="two")
                await pilot.press("t")
                await app.workers.wait_for_complete()
                launch.assert_called_with(["nodes", "terminal", "two"])
                self.cluster.assert_called_once()

    async def test_cancel_and_confirm_node_deletion(self):
        app = DevboxTUI()
        with patch.object(app, "_run") as run:
            async with app.run_test() as pilot:
                await app.workers.wait_for_complete()
                await pilot.press("down")
                await pilot.click("#nd-destroy")
                await pilot.pause()
                self.assertIsInstance(app.screen, ConfirmActionModal)
                self.assertEqual(app.screen._target, "two (VMID 603)")
                await pilot.press("escape")
                await pilot.pause()
                run.assert_not_called()

                await pilot.click("#nd-destroy")
                await pilot.pause()
                await pilot.click("#confirm-action")
                await pilot.pause()
                run.assert_called_once_with(["nodes", "destroy", "two", "--vmid", "603"])

    async def test_target_must_still_match_and_reboot_requires_confirmation(self):
        app = DevboxTUI()
        with patch("devbox_tui.require_owned", side_effect=RuntimeError("VM changed")) as ownership, \
             patch.object(app, "_run_interactive") as launch, patch.object(app, "_run") as run:
            async with app.run_test() as pilot:
                await app.workers.wait_for_complete()
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                launch.assert_not_called()
                await pilot.click("#nd-reboot")
                self.assertIsInstance(app.screen, ConfirmActionModal)
                await pilot.press("escape")
                run.assert_not_called()
                ownership.side_effect = None
                await pilot.click("#nd-reboot")
                await pilot.click("#confirm-action")
                await app.workers.wait_for_complete()
                run.assert_called_once_with(["nodes", "reboot", "one"])

    async def test_refresh_keeps_selected_vmid_and_displays_untagged_nodes(self):
        app = DevboxTUI()
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("down")
            self.assertEqual(app._selected().vmid, 603)
            self.resources = [guest(601, "new"), *self.resources]
            await pilot.press("r")
            await app.workers.wait_for_complete()
            self.assertEqual(app._selected().vmid, 603)
            self.assertEqual(app.query_one("#nodes-table", DataTable).row_count, 3)
            self.assertEqual(self.cluster.call_count, 2)

    async def test_coalesces_refreshes_without_blocking_navigation(self):
        app = DevboxTUI()
        async with app.run_test() as pilot:
            await app.workers.wait_for_complete()
            unblock = threading.Event()
            started = threading.Event()

            def blocked_refresh():
                started.set()
                unblock.wait(2)
                return self.resources

            self.cluster.side_effect = blocked_refresh
            try:
                app.action_refresh()
                await pilot.pause()
                self.assertTrue(started.is_set())
                await pilot.press("r", "r", "down")
                self.assertEqual(app._selected().vmid, 603)
                self.assertEqual(self.cluster.call_count, 2)
            finally:
                unblock.set()
            await app.workers.wait_for_complete()

    async def test_refresh_updates_main_screen_while_create_dialog_is_open(self):
        app = DevboxTUI()
        async with app.run_test() as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("down")
            started = threading.Event()
            release = threading.Event()

            def blocked_refresh():
                started.set()
                release.wait(4)
                return [guest(601, "new"), *self.resources]

            self.cluster.side_effect = blocked_refresh
            try:
                await pilot.press("r")
                self.assertTrue(started.is_set())
                await pilot.press("n")
                self.assertIsInstance(app.screen, CreateNodeModal)
                await pilot.press("b", "o", "x")
                release.set()
                for _ in range(50):
                    if not app._refreshing:
                        break
                    await pilot.pause(0.02)
                self.assertFalse(app._refreshing)
                self.assertIsInstance(app.screen, CreateNodeModal)
                self.assertEqual(app.screen.query_one(Input).value, "box")
                main = app.screen_stack[0]
                self.assertEqual(main.query_one("#nodes-table", DataTable).row_count, 3)
                self.assertEqual(app._selected().vmid, 603)
                await pilot.press("escape")
                self.assertIs(app.screen, main)
            finally:
                release.set()

    async def test_small_terminal_has_visible_buttons_and_escape_cancels_create(self):
        app = DevboxTUI()
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            self.assertTrue(app.screen.has_class("compact"))
            self.assertLess(app.query_one("#nd-destroy").region.bottom, 24)
            self.assertGreater(app.query_one("#nodes-table", DataTable).size.height, 3)
            await pilot.press("n")
            self.assertIsInstance(app.screen, CreateNodeModal)
            self.assertTrue(app.screen.query_one(Input).has_focus)
            await pilot.press("escape")
            self.assertNotIsInstance(app.screen, CreateNodeModal)

    def test_catalog_filters_template_and_other_nodes(self):
        self.assertEqual(
            [vm.vmid for vm in _node_rows([*self.resources, guest(600, "configured"),
                                           guest(604, "template", template=1),
                                           {**guest(605, "remote"), "node": "other"}])],
            [602, 603],
        )
