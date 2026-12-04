# headless-cutter

Headless networked daemon (`cutterd`), pure-Python SVG CAM pipeline, CLI (`cutter`), and agent skill for driving a **Silhouette Cameo 5 Alpha (`SILH-CAMEO-5A`, USB `3844:0001`)** over your LAN from a Raspberry Pi (including a 512 MB Pi 3A+) with zero Silhouette Studio or Inkscape dependency.

## Architecture

```text
Workstation / Coding Agent (Antigravity, Codex, CLI)
  ├── .agents/skills/vinyl-cutter/SKILL.md   ← Agent instructions & safety gates
  └── cutter CLI                              ← SVG preflight, previews, HTTP client
          │  HTTP (LAN, port 8765)
          ▼
Raspberry Pi (cutterd systemd service, ~50 MB RSS)
  ├── FastAPI HTTP server + serialized job queue + confirmation gate
  ├── Pure-Python CAM pipeline (SVG parsing, inner-first ordering, weeding box, bounds checks)
  ├── Cameo 5 Alpha GPGL protocol engine (with built-in Mock simulator)
  └── PyUSB bulk I/O ──► USB-B ──► Silhouette Cameo 5 Alpha
```

## Hardware Tested

- **Cutter:** Silhouette Cameo 5 Alpha (`SILH-CAMEO-5A`, USB `3844:0001`, firmware `CAMEO 5 ALPHA V1.04`) — also includes definitions for Cameo 5 Alpha Plus (`3844:0002`) and Cameo 5 / 5 Plus (`0b4d:1140` / `1141`).
- **Host:** Raspberry Pi 3A+ running Raspberry Pi OS Lite (64-bit, Debian Trixie, Python 3.13).

## Local CLI Installation

Install globally with [`uv`](https://docs.astral.sh/uv/) (or inside a local virtualenv):

```bash
uv tool install --editable .
```

Or for local development and running tests:

```bash
uv venv
uv pip install -e ".[dev]"
.venv/bin/pytest -v
```

### Configuring Your Daemon URL

`cutter` resolves the server URL in order: `--url`, `CUTTER_URL` environment variable, `~/.config/headless-cutter/config.yaml`, or `http://localhost:8765`.

Create `~/.config/headless-cutter/config.yaml`:

```yaml
url: http://cutter.local:8765
```

## Raspberry Pi Deployment

1. Flash **Raspberry Pi OS Lite (64-bit)** with SSH and Wi-Fi enabled, connect the Cameo 5A via a **USB-A to USB-B cable**, and verify it enumerates (`lsusb` should show `3844:0001`).
2. Sync the codebase and install the Python venv on the Pi:
   ```bash
   ./deploy/sync-to-pi.sh pi@cutter.local
   ```
3. Install `udev` rules (`3844:*` and `0b4d:*`) and the `cutterd` systemd service (one-time `sudo`):
   ```bash
   ssh -t pi@cutter.local 'sudo ~/headless-cutter/deploy/install-pi-system.sh'
   ```
4. Verify a non-destructive live USB handshake from your workstation:
   ```bash
   cutter status
   ```

## Common Commands

```bash
cutter status
cutter profiles
cutter preflight decal.svg --profile vinyl-kiss-cut --weeding-box --preview-out preview.svg
cutter trace decal.svg --profile vinyl-kiss-cut --offset-x 10 --offset-y 10
cutter cut decal.svg --profile vinyl-kiss-cut --weeding-box --offset-x 10 --offset-y 10
cutter confirm <job_id> --wait
cutter test-cut --profile vinyl-kiss-cut --origin-x 10 --origin-y 10
cutter calibrate --spec 1:14,1:18,2:12,2:16 --origin-x 10 --origin-y 10 --yes --wait
```

## Agent Skill Installation (Antigravity & Codex)

Symlink [`.agents/skills/vinyl-cutter`](.agents/skills/vinyl-cutter/SKILL.md) into your agent's global skills directory so any session can prepare SVGs, run preflight checks, and safely confirm before cutting:

```bash
# Antigravity
mkdir -p ~/.gemini/config/skills
ln -sfn "$(pwd)/.agents/skills/vinyl-cutter" ~/.gemini/config/skills/vinyl-cutter

# Codex
mkdir -p ~/.codex/skills
ln -sfn "$(pwd)/.agents/skills/vinyl-cutter" ~/.codex/skills/vinyl-cutter
```

## Offline / Mock Development

Run `cutterd` locally against the built-in Cameo 5 Alpha simulator (no physical hardware needed):

```bash
CUTTER_BACKEND=mock cutterd --port 8765
CUTTER_URL=http://127.0.0.1:8765 cutter status
```

## Protocol Attribution

The Silhouette/Graphtec GPGL wire protocol encoder in [`src/headless_cutter/driver/protocol.py`](src/headless_cutter/driver/protocol.py) implements the command specifications documented by the open-source [`fablabnbg/inkscape-silhouette`](https://github.com/fablabnbg/inkscape-silhouette) project.

## License

MIT — see [`LICENSE`](LICENSE).
