# Repository Guidelines

## Project Structure

- `devbox.py` dispatches CLI commands to `lib/verb_image.py` and `lib/verb_nodes.py`. Verb modules execute on import, so verify changes through the CLI.
- `devbox_tui.py` contains the Textual interface, including its styles and dialogs. It invokes the CLI for VM operations.
- `lib/devbox_config.py` loads configuration and provides shared state. `lib/devbox_proxmox.py` wraps Proxmox operations, and `lib/devbox_kmsg.py` handles logging.
- `lib/devbox_ini.py` generates the local configuration. Check `devbox.ini.default` and `README.md` when changing configuration fields.

## Development Commands

Run commands from the repository root with Python 3.9 or newer.

- `python3 -m pip install -r requirements.txt` installs the runtime dependencies.
- `python3 devbox.py` generates `devbox.ini` on first run and shows CLI usage on subsequent runs.
- `python3 devbox_tui.py` starts the interactive terminal interface.
- `python3 -m compileall -q devbox.py devbox_tui.py lib` checks Python syntax without connecting to Proxmox. The scripts run directly and require no build step.

## Coding Style

Use snake_case for Python functions and variables and PascalCase for classes. Follow the surrounding indentation, including two spaces in the CLI dispatcher and four in the TUI. Reuse shared Proxmox and logging helpers. The repository has no configured formatter or linter.

## Testing and Configuration

The repository has no automated test suite or coverage threshold. Smoke-test relevant CLI or TUI paths on a configured development Proxmox node. Use `python3 devbox.py nodes info` to check node listing and verify TUI refresh if the change affects it. Use disposable VMs and templates to verify lifecycle changes. Keep API tokens and cloud-init passwords in the ignored `devbox.ini`.

## Commits and Pull Requests

Create commits only under the repository owner’s Git identity. Verify the author and committer identities before committing. Never use Codex or Claude as an author, committer, or co-author.

Use short, imperative commit subjects, following recent examples such as “Fix SSH reliability and TUI crash on disconnect.” In pull requests, describe the behavior change and the checks you ran. Link related issues when available and include a terminal capture when it helps reviewers assess a TUI change.
