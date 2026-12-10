#!/usr/bin/env python3
"""
devbox TUI — interactive terminal interface for devbox.
Run from the project root:  python3 devbox_tui.py
"""

import asyncio
import os
import signal
import sys
import subprocess
from typing import NamedTuple

# ── path setup ────────────────────────────────────────────────────────────────
_root = os.path.dirname(os.path.abspath(__file__))
sys.path[0:0] = [os.path.join(_root, 'lib')]

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label
from textual.widgets import RichLog, Static
from textual import on, work
from rich.text import Text

from devbox_config import cluster_vms, devbox_volume, local_candidates, load_settings, require_owned


_cfg = None
_cfg_error = ''
try:
    _cfg = load_settings()
except (RuntimeError, OSError) as exc:
    _cfg_error = str(exc)


def _has_cfg() -> bool:
    return _cfg is not None


class NodeRow(NamedTuple):
    vmid: int
    name: str
    address: str
    state: str


def _node_rows(resources) -> list[NodeRow]:
    # The table is read-only. The CLI still verifies ownership before actions.
    return sorted(
        NodeRow(int(vm["vmid"]), vm.get("name") or "", f"{_cfg.vmip(int(vm['vmid']))}/{_cfg.network_mask}",
                vm.get("status") or "unknown")
        for vm in local_candidates(_cfg, resources)
        if int(vm["vmid"]) != _cfg.dev_id and not vm.get("template")
    )


def _image_info(resources) -> tuple[str, str]:
    if not any(int(vm['vmid']) == _cfg.dev_id for vm in local_candidates(_cfg, resources)):
        return ("No image", "")
    template = require_owned(_cfg, _cfg.dev_id, template=True)
    return (template.get('description', ''), devbox_volume(_cfg, template)['volid'])


class NodesTable(DataTable):
    def action_select_cursor(self) -> None:
        # DataTable also emits RowSelected on mouse clicks. Only Enter opens SSH.
        self.app.action_ssh_selected()


class CancelableModal(ModalScreen):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def action_cancel(self) -> None:
        self.cancel()


class ConfirmActionModal(CancelableModal):
    DEFAULT_CSS = """
    ConfirmActionModal { align: center middle; }
    ConfirmActionModal > Vertical { width: 64; max-width: 94%; height: auto; border: thick $warning; padding: 1 2; }
    ConfirmActionModal.danger > Vertical { border: thick $error; }
    """

    def __init__(self, target: str, *, destroy: bool = False) -> None:
        super().__init__(classes="danger" if destroy else "")
        self._target = target
        self._destroy = destroy

    def compose(self) -> ComposeResult:
        with Vertical():
            question = (f"Delete {self._target}? This cannot be undone." if self._destroy
                        else f"Reboot {self._target}? Active sessions may disconnect.")
            yield Label(Text(question))
            yield Button("Cancel", id="cancel-action")
            yield Button("Delete permanently" if self._destroy else "Reboot",
                         id="confirm-action", variant="error" if self._destroy else "warning")

    @on(Button.Pressed, "#cancel-action")
    def cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#confirm-action")
    def confirm(self) -> None:
        self.dismiss(True)


class CreateNodeModal(CancelableModal):
    """Enter a hostname for a new node."""

    DEFAULT_CSS = """
    CreateNodeModal { align: center middle; }
    #create-box {
        width: 54; max-width: 94%;
        border: thick $success;
        background: $surface;
        padding: 1 2;
    }
    #create-title  { text-style: bold; margin-bottom: 1; }
    #create-input  { margin-bottom: 1; }
    #create-row    { layout: horizontal; height: 3; }
    #create-ok     { width: 1fr; margin-right: 1; }
    #create-cancel { width: 1fr; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="create-box"):
            yield Label("Create node — enter hostname:", id="create-title")
            yield Input(placeholder="hostname", id="create-input")
            with Horizontal(id="create-row"):
                yield Button("Create", id="create-ok",     variant="success")
                yield Button("Cancel", id="create-cancel", variant="default")

    def _submit(self) -> None:
        val = self.query_one("#create-input", Input).value.strip()
        self.dismiss(val or None)

    @on(Button.Pressed,  "#create-ok")
    def ok(self)        -> None: self._submit()

    @on(Button.Pressed,  "#create-cancel")
    def cancel(self)    -> None: self.dismiss(None)

    @on(Input.Submitted)
    def submitted(self) -> None: self._submit()


# ── main application ──────────────────────────────────────────────────────────

class DevboxTUI(App):

    TITLE     = "devbox"
    SUB_TITLE = "Proxmox DevBox Manager"

    CSS = """
    /* ── global ── */
    Screen { layout: vertical; }

    /* ── main content row ── */
    #main { layout: horizontal; height: 1fr; }

    /* ── sidebar ── */
    #sidebar {
        width: 18;
        height: 100%;
        border-right: solid $primary-darken-2;
        background: $panel;
        padding: 0 1;
        overflow-y: auto;
    }
    .sec {
        text-style: bold;
        color: $primary;
        padding: 1 0 0 0;
        height: 2;
    }
    #sidebar Button { width: 100%; height: 1; min-height: 1; border: none; margin: 0 0 1 0; }
    #sidebar Button:focus { text-style: bold reverse; }
    .compact #sidebar Button { margin: 0; }
    #node-selection { height: 1; padding: 0 1; color: $text-muted; }
    .compact #top-panels { layout: vertical; height: 60%; }
    .compact #nodes-panel { width: 100%; height: 1fr; }
    .compact #image-panel { width: 100%; height: 4; }
    .compact #image-desc { padding: 0 1; }

    /* ── right pane ── */
    #right { width: 1fr; height: 100%; layout: vertical; }

    /* ── top split: node table + image info ── */
    #top-panels { layout: horizontal; height: 40%; }

    #nodes-panel {
        width: 2fr;
        border: solid $primary-darken-2;
    }
    #nodes-panel-title {
        background: $primary-darken-2;
        color: $text;
        padding: 0 1;
        height: 1;
        text-style: bold;
    }
    DataTable { height: 1fr; }

    #image-panel {
        width: 1fr;
        border: solid $accent-darken-2;
    }
    #image-panel-title {
        background: $accent-darken-2;
        color: $text;
        padding: 0 1;
        height: 1;
        text-style: bold;
    }
    #image-desc  { padding: 1 1 0 1; }
    #image-store { padding: 0 1;     color: $text-muted; }

    /* ── log panel ── */
    #log-panel { border: solid $surface-lighten-2; height: 1fr; }
    #log-panel-title {
        background: $surface-lighten-1;
        color: $text;
        padding: 0 1;
        height: 1;
        text-style: bold;
    }
    RichLog { height: 1fr; padding: 0 1; }

    /* ── status bar ── */
    #statusbar {
        height: 1;
        background: $primary-darken-3;
        padding: 0 1;
        color: $text-muted;
    }
    """

    BINDINGS = [
        Binding("s",      "ssh_selected", "SSH"),
        Binding("t",      "terminal_selected", "Console"),
        Binding("n",      "new_node",  "New VM"),
        Binding("r",      "refresh",   "Refresh"),
        Binding("ctrl+l", "clear_log", "Clear log"),
        Binding("q",      "quit",      "Quit"),
    ]

    # ── layout ────────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield Header()

        with Horizontal(id="main"):

            # sidebar
            with Vertical(id="sidebar"):
                yield Label("── Image ──", classes="sec")
                yield Button("Create",  id="img-create",  variant="success")
                yield Button("Info",    id="img-info")
                yield Button("Destroy", id="img-destroy", variant="error")

                yield Label("── Nodes ──", classes="sec")
                yield Button("Create (N)", id="nd-create",  variant="success")
                yield Button("Info",     id="nd-info")
                yield Button("SSH (S)",  id="nd-ssh")
                yield Button("Console (T)", id="nd-terminal")
                yield Button("Reboot",   id="nd-reboot")
                yield Button("Destroy",  id="nd-destroy", variant="error")

                yield Button("⟳  Refresh", id="btn-refresh", variant="primary")

            # right pane
            with Vertical(id="right"):

                with Horizontal(id="top-panels"):

                    # node table
                    with Vertical(id="nodes-panel"):
                        yield Label(" Devboxes", id="nodes-panel-title")
                        yield NodesTable(id="nodes-table", cursor_type="row", zebra_stripes=True)
                        yield Label("↑/↓ select  ·  Enter SSH", id="node-selection", markup=False)

                    # image info
                    with Vertical(id="image-panel"):
                        yield Label(" Image", id="image-panel-title")
                        yield Label("", id="image-desc")
                        yield Label("", id="image-store")

                # log
                with Vertical(id="log-panel"):
                    yield Label(" Log", id="log-panel-title")
                    yield RichLog(id="log", highlight=True, markup=True, wrap=True, max_lines=800)

        yield Static("", id="statusbar")
        yield Footer()

    # ── lifecycle ─────────────────────────────────────────────────────────────

    @property
    def _main_screen(self):
        # Refresh and log callbacks may run while a modal is the active screen.
        return self.screen_stack[0]

    def on_mount(self) -> None:
        t = self._main_screen.query_one("#nodes-table", DataTable)
        t.add_columns("VMID", "Hostname", "IP / Mask", "State")
        self._rows: list[NodeRow] = []
        self._refreshing = False
        self._refresh_queued = False
        self._checking_selection = False
        t.focus()

        if not _has_cfg():
            self._log(f"[bold red]Config error:[/] {_cfg_error}")
            self._status("Config error — fix devbox.ini and restart", err=True)
        else:
            self._refresh_all()

    def on_resize(self, event) -> None:
        self._main_screen.set_class(event.size.width < 86 or event.size.height < 28, "compact")

    # ── UI helpers ────────────────────────────────────────────────────────────

    def _log(self, msg) -> None:
        self._main_screen.query_one("#log", RichLog).write(msg)

    def _status(self, msg: str, err: bool = False) -> None:
        colour = "red" if err else "green"
        self._main_screen.query_one("#statusbar", Static).update(Text(msg, style=colour))

    # ── actions ───────────────────────────────────────────────────────────────

    def action_refresh(self) -> None:
        if _has_cfg():
            self._refresh_all()

    def action_clear_log(self) -> None:
        self._main_screen.query_one("#log", RichLog).clear()

    # ── background refresh ────────────────────────────────────────────────────

    def _selected(self):
        index = self._main_screen.query_one("#nodes-table", DataTable).cursor_row
        return self._rows[index] if 0 <= index < len(self._rows) else None

    def _apply_rows(self, rows: list[NodeRow], update_status: bool) -> None:
        previous = self._selected()
        if rows != self._rows:
            table = self._main_screen.query_one("#nodes-table", DataTable)
            self._rows = rows
            table.clear()
            for row in rows:
                colour = {"running": "green", "stopped": "yellow"}.get(row.state, "dim")
                table.add_row(str(row.vmid), Text(row.name), row.address, Text(row.state, style=colour),
                              key=str(row.vmid))
            if previous:
                table.move_cursor(row=next((i for i, row in enumerate(rows) if row.vmid == previous.vmid), 0),
                                  animate=False)
        self._update_selection()
        if update_status:
            self._status(f"Ready · {len(rows)} VM{'s' if len(rows) != 1 else ''}")

    @on(DataTable.RowHighlighted, "#nodes-table")
    def _update_selection(self) -> None:
        row = self._selected()
        label = f"{row.name} (VMID {row.vmid}) · Enter SSH" if row else "No VMs · N to create"
        self._main_screen.query_one("#node-selection", Label).update(label)

    def _refresh_all(self, update_status: bool = True) -> None:
        if self._refreshing:
            # Ignore repeated manual requests; a VM operation merits one follow-up.
            self._refresh_queued |= not update_status
            return
        self._refreshing = True
        if update_status:
            self._status("Refreshing…")
        self._refresh_snapshot(update_status)

    @work(thread=True)
    def _refresh_snapshot(self, update_status: bool) -> None:
        try:
            resources = cluster_vms()
            self.call_from_thread(self._apply_rows, _node_rows(resources), update_status)
            try:
                desc, store = _image_info(resources)
            except RuntimeError as exc:
                desc, store = "Cannot read template", ""
                self.call_from_thread(self._log, Text(str(exc), style="red"))
            self.call_from_thread(self._apply_image, desc, store)
        except RuntimeError as exc:
            self.call_from_thread(self._log, Text(f"Could not refresh nodes: {exc}", style="red"))
            if update_status:
                self.call_from_thread(self._status, "Refresh failed · showing last results", True)
        finally:
            self.call_from_thread(self._refresh_finished)

    def _apply_image(self, desc: str, store: str) -> None:
        self._main_screen.query_one("#image-desc", Label).update(Text(desc.strip() or "No image"))
        self._main_screen.query_one("#image-store", Label).update(Text(store))

    def _refresh_finished(self) -> None:
        self._refreshing = False
        if self._refresh_queued:
            self._refresh_queued = False
            self._refresh_all(False)

    # ── subprocess runner (non-interactive) ───────────────────────────────────

    @work(thread=True)
    def _run(self, args: list[str]) -> None:
        """Run devbox CLI as a subprocess and stream coloured output to the log."""
        label = "devbox " + " ".join(args)
        self.call_from_thread(self._log, f"\n[bold cyan]$ {label}[/]")
        self.call_from_thread(self._status, f"Running:  {label}")

        cmd = [sys.executable, os.path.join(_root, 'devbox.py')] + args
        env = {**os.environ, 'FORCE_COLOR': '1', 'PYTHONUNBUFFERED': '1'}

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=env,
                cwd=_root,
            )
            # BUG FIX: never call query_one() from a worker thread.
            # Use call_from_thread(self._log, ...) so the write happens on the
            # main thread where widget access is safe.
            for raw in proc.stdout:
                self.call_from_thread(self._log, Text.from_ansi(raw.rstrip()))
            proc.wait()

            ok = proc.returncode == 0
            self.call_from_thread(
                self._status,
                f"Done:  {label}" if ok else f"Failed (rc={proc.returncode}):  {label}",
                not ok,
            )
        except Exception as e:
            self.call_from_thread(self._log, f"[red]Error launching process: {e}[/]")
            self.call_from_thread(self._status, "Process error", True)

        # refresh status panels after any state-changing operation
        if len(args) > 1 and args[1] in ('create', 'destroy', 'reboot'):
            self.call_from_thread(self._refresh_all, False)

    # ── interactive runner (SSH / terminal — suspends TUI) ────────────────────

    @work(thread=True)
    def _run_interactive(self, args: list[str]) -> None:
        """Suspend the TUI, hand the terminal back, then resume.

        Handles abrupt SSH disconnects gracefully: the terminal is always
        restored (Textual's suspend() context guarantees this even on
        exception), and any error is surfaced in the log panel.
        """
        cmd = [sys.executable, os.path.join(_root, 'devbox.py')] + args
        label = " ".join(args)
        try:
            with self.suspend():
                result = subprocess.run(cmd, cwd=_root)
            rc = result.returncode
            self.call_from_thread(self._status, f"Session ended: {label}", rc != 0)
            if rc == 0:
                self.call_from_thread(self._log, f"[green]Session ended:[/] {label}")
            else:
                self.call_from_thread(
                    self._log,
                    f"[yellow]Session ended (rc={rc}):[/] {label}  "
                    f"[dim](connection lost or remote exit)[/dim]",
                )
        except Exception as exc:
            # Terminal is restored by suspend()'s __exit__ before we get here.
            self.call_from_thread(
                self._log, f"[red]Interactive session error ({label}):[/] {exc}"
            )
            self.call_from_thread(self._status, "Session error — terminal restored", True)

    # ── button handlers ───────────────────────────────────────────────────────
    # Simple commands: sync handler calls _run directly.
    # Modal commands: sync handler starts a @work async flow so that
    # push_screen_wait has the required worker context (Textual 0.53+).

    @on(Button.Pressed, "#img-create")
    def h_img_create(self) -> None:
        self._run(['image', 'create'])

    @on(Button.Pressed, "#img-info")
    def h_img_info(self) -> None:
        self._run(['image', 'info'])

    @on(Button.Pressed, "#img-destroy")
    def h_img_destroy(self) -> None:
        if _has_cfg():
            self._flow_image_destroy()

    @work
    async def _flow_image_destroy(self) -> None:
        try:
            current = await asyncio.to_thread(require_owned, _cfg, _cfg.dev_id, template=True)
        except RuntimeError as exc:
            self._log(Text(str(exc), style="red"))
            return
        label = f"{current.get('name', 'template')} (VMID {_cfg.dev_id})"
        if await self.push_screen_wait(ConfirmActionModal(label, destroy=True)):
            self._run(['image', 'destroy', '--vmid', str(_cfg.dev_id)])

    @on(Button.Pressed, "#nd-info")
    def h_nd_info(self) -> None:
        self._run(['nodes', 'info'])

    # ── modal flows (each @on handler kicks off a @work async flow) ───────────

    @on(Button.Pressed, "#nd-create")
    def h_nd_create(self) -> None:
        self.action_new_node()

    def action_new_node(self) -> None:
        if _has_cfg():
            self._flow_create()

    @work
    async def _flow_create(self) -> None:
        hostname = await self.push_screen_wait(CreateNodeModal())
        if hostname:
            self._run(['nodes', 'create', hostname])

    @on(Button.Pressed, "#nd-ssh")
    def action_ssh_selected(self) -> None:
        self._start_selected("ssh")

    @on(Button.Pressed, "#nd-terminal")
    def action_terminal_selected(self) -> None:
        self._start_selected("terminal")

    @on(Button.Pressed, "#nd-reboot")
    def h_nd_reboot(self) -> None:
        self._start_selected("reboot")

    @on(Button.Pressed, "#nd-destroy")
    def h_nd_destroy(self) -> None:
        self._start_selected("destroy")

    def _start_selected(self, command: str) -> None:
        if not _has_cfg() or self._checking_selection:
            return
        row = self._selected()
        if not row or not row.name:
            self._status("Select a VM first", err=True)
            return
        self._checking_selection = True
        self._flow_selected(command, row)

    @work
    async def _flow_selected(self, command: str, row: NodeRow) -> None:
        try:
            if command in ("reboot", "destroy"):
                label = f"{row.name} (VMID {row.vmid})"
                if not await self.push_screen_wait(ConfirmActionModal(label, destroy=command == "destroy")):
                    return
                if command == "destroy":
                    self._run(['nodes', command, row.name, '--vmid', str(row.vmid)])
                    return
            # Refresh the identity of just the selected VM, not the whole list.
            self._status(f"Checking {row.name}…")
            await asyncio.to_thread(require_owned, _cfg, row.vmid, name=row.name)
            if command in ("ssh", "terminal"):
                self._status(f"Opening {command} to {row.name}…")
                self._run_interactive(['nodes', command, row.name])
            else:
                self._run(['nodes', command, row.name])
        except RuntimeError as exc:
            self._log(Text(str(exc), style="red"))
            self._status(f"Could not open {command} for {row.name}", err=True)
        finally:
            self._checking_selection = False

    @on(Button.Pressed, "#btn-refresh")
    def h_refresh(self) -> None:
        self.action_refresh()


# ── entry point ───────────────────────────────────────────────────────────────

if __name__ == '__main__':
    # Ignore SIGHUP so the TUI survives outer SSH disconnects.
    # The app can still be quit cleanly with 'q' or Ctrl+C.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    DevboxTUI().run()
