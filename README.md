# prox-devbox

A lightweight CLI (and TUI) for spinning up ephemeral Ubuntu development VMs on a Proxmox VE node. Each devbox is a thin clone of a shared cloud-image template, pre-configured with cloud-init, a static IP, and a QEMU guest agent.

---

## How it works

1. A single Ubuntu cloud image is downloaded, customised, and registered as a Proxmox template (`image create`).
2. Every devbox is a linked clone of that template, assigned the next free IP in a configured range (`nodes create`).
3. All VMs share the same cloud-init user, password, and SSH key defined in `devbox.ini`.

---

## Requirements

| Requirement | Notes |
|---|---|
| Python 3.9+ | Runs on the Proxmox node |
| Proxmox VE | `qm` and `pvesh` must be available on the local node |
| `virt-customize` | `apt install libguestfs-tools` on the Proxmox node |
| Root or non-interactive sudo | Required for `qm`, `pvesh`, and `virt-customize` |

Run the CLI and TUI directly on the Proxmox node hosting the template and its linked clones.

Install Python dependencies:

```bash
pip install -r requirements.txt
```

---

## Quick start

### 1. Clone and configure

```bash
git clone https://github.com/teamzuzu/prox-devbox
cd prox-devbox
```

Run the CLI once to generate a blank `devbox.ini`:

```bash
python3 devbox.py
```

Edit `devbox.ini` — the key fields are described below.

### 2. Check the configuration

```bash
python3 devbox.py config check
```

The check validates the INI settings, local Proxmox access, storage, bridge or
SDN vnet, and VM ID availability. If a template exists, it checks the boot disk
against the configured storage and disk size. A free template ID is expected
before the first image build. The command reads host state and exits with a
nonzero status if a check fails.

### 3. Create the base image

Downloads the Ubuntu cloud image, installs `qemu-guest-agent`, and registers a Proxmox template:

```bash
python3 devbox.py image create
```

Run the same command again to refresh the devbox template at the same VMID. It prepares the new cloud image before replacing the old template, and recognises templates made before ownership tags were added. It will not overwrite a regular VM or unrelated template. If Proxmox refuses removal because linked clones depend on the template, the refresh stops without replacing it. This is a rebuild, not an atomic swap: back up the current template first if you need to recover it after a failed import.

### 4. Create a devbox

```bash
python3 devbox.py nodes create mydev
```

The VM is cloned, configured, started, and checked for internet access. Failed provisioning attempts clean up only the VM created by that invocation; if the VM started and only the connectivity check failed, it is kept and the CLI reports its VMID.

---

## Configuration (`devbox.ini`)

Generated automatically on first run. Edit before calling `image create`.

### `[proxmox]`

| Key | Description | Example |
|---|---|---|
| `node` | Optional local node name check. Defaults to the current host’s short hostname | `pve` |
| `storage` | Storage pool for VM disks | `local-lvm` |

Existing configurations can keep their `[proxmox]` section. The old `prox_endpoint`, `port`, `user`, `token_name`, and `api_key` fields are ignored and can be removed.

### `[devbox]`

| Key | Description | Example |
|---|---|---|
| `dev_id` | Base Proxmox VM ID (must be > 100). The template gets this ID; nodes get `dev_id+1`, `dev_id+2`, … | `600` |
| `cloud_image_url` | URL of the upstream Ubuntu cloud image | *(default: Ubuntu 26.04 Resolute minimal)* |
| `vm_cpu` | CPU cores per VM | `1` |
| `vm_ram` | RAM in GB per VM | `2` |
| `vm_disk` | Disk size in GB per VM | `20` |
| `cloudinituser` | Username created by cloud-init | `dev` |
| `cloudinitpass` | Password for the cloud-init user | `changeme` |
| `cloudinitsshkey` | SSH public key for the cloud-init user | `ssh-ed25519 AAAA…` |
| `network_bridge` | Proxmox bridge (or `sdn/zone/vnet` for SDN) | `vmbr0` |
| `network_ip` | First IP in the devbox range (assigned to the template) | `192.168.0.160` |
| `network_mask` | CIDR prefix length | `24` |
| `network_gw` | Default gateway | `192.168.0.1` |
| `network_dns` | DNS server | `192.168.0.1` |
| `network_mtu` | Interface MTU (use `1450` for SDN/VXLAN) | `1500` |

#### IP assignment

IPs are assigned sequentially starting from `network_ip`:

```
dev_id+0  →  network_ip+0  (template — not a usable devbox)
dev_id+1  →  network_ip+1  (first devbox)
dev_id+2  →  network_ip+2
…
dev_id+9  →  network_ip+9  (max 9 devboxes per cluster)
```

#### SDN / VXLAN networks

Set `network_bridge = sdn/zone/vnet` and `network_mtu = 1450`.

---

## CLI reference

```
python3 devbox.py <verb> <command> [hostname]
```

### Configuration commands

| Command | Description |
|---|---|
| `config check` | Validate local configuration and Proxmox readiness |

### Image commands

| Command | Description |
|---|---|
| `image create` | Download cloud image, customise it, register as Proxmox template |
| `image info` | Show template description and storage details |
| `image adopt` | Explicitly claim the existing local template at `dev_id` |
| `image destroy` | Delete the template VM |

### Adopting VMs from an older installation

Read-only `nodes info` still lists local VMs in the configured range, including untagged VMs. Listing a VM does not give devbox permission to manage it. Verify that the VMIDs belong to this installation before adopting them:

    python3 devbox.py image adopt
    python3 devbox.py nodes adopt 601

### Node commands

| Command | Description |
|---|---|
| `nodes create <hostname>` | Clone template → new VM with next available IP |
| `nodes info` | List all devbox VMs with their IPs and Proxmox node |
| `nodes ssh <hostname>` | Open an SSH session to the VM |
| `nodes terminal <hostname>` | Open a serial console via `qm terminal` |
| `nodes reboot <hostname>` | Reboot the VM |
| `nodes adopt <vmid>` | Explicitly claim a local guest in the configured node range |
| `nodes destroy <hostname>` | Power off and delete the VM |

---

## TUI

An interactive terminal UI is available as an alternative to the CLI:

```bash
python3 devbox_tui.py
```

Requires `textual>=0.50.0` (included in `requirements.txt`).

```
┌─ devbox ─ Proxmox DevBox Manager ─────────────────────────────────────────┐
│ ┌── Image ───┐  ┌── Cluster Nodes ──────────────────┐ ┌── Image ─────────┐│
│ │ Create     │  │ VMID  Hostname  IP / Mask   Node  │ │ devbox 2024-...  ││
│ │ Info       │  │ 601   dev1      .161/24     pve   │ │ local-lvm/vm-600 ││
│ │ Destroy    │  │ 602   dev2      .162/24     pve   │ └──────────────────┘│
│ ├── Nodes ───┤  └──────────────────────────────────-┘                     │
│ │ Create     │  ┌── Log ───────────────────────────────────────────────── ┐│
│ │ Info       │  │ $ devbox nodes create dev3                              ││
│ │ SSH        │  │ proxmox:clone: dev3 192.168.0.163/24 1c/2G ram 20G disk ││
│ │ Terminal   │  │ ...                                                     ││
│ │ Reboot     │  └─────────────────────────────────────────────────────────┘│
│ │ Destroy    │                                                              │
│ ├────────────┤                                                              │
│ │ ⟳ Refresh  │                                                              │
└─┴────────────┴──────────────────────────────────────────────────────────── ┘
  r Refresh    ctrl+l Clear log    q Quit
```

**Features:**
- Live VM table refreshed automatically after every create/destroy
- Node picker modal for operations that require a hostname (SSH, terminal, reboot, destroy)
- Hostname input modal for creating new nodes
- Command output streamed in real time with colours preserved
- SSH and terminal sessions suspend the TUI and restore it cleanly on exit

---

## Project structure

```
prox-devbox/
├── devbox.py          # CLI entry point
├── devbox_tui.py      # TUI entry point
├── devbox.ini         # Your config (git-ignored, auto-generated on first run)
├── devbox.ini.default # Config template for reference
├── requirements.txt
└── lib/
    ├── devbox_config.py   # Config loading, local discovery, shared state
    ├── devbox_proxmox.py  # VM lifecycle and guest-agent operations
    ├── devbox_pve.py      # Local qm and pvesh command runner
    ├── devbox_ini.py      # Generates the default devbox.ini
    ├── devbox_kmsg.py     # Coloured log output helper
    ├── verb_image.py      # Implements `image` commands
    └── verb_nodes.py      # Implements `nodes` commands
```

## Tests

Run `python3 -m unittest discover -s tests -v` after installing dependencies. The tests stub Proxmox, SSH and image downloads and can run off-host.
