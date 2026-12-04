---
name: vinyl-cutter
description: Prepare cut-ready SVG designs, validate bounds and toolpaths, calibrate blade settings, and send vinyl decal, cardstock, or pen plotting jobs to a networked Silhouette Cameo 5 Alpha via the `cutter` CLI and `cutterd` HTTP API.
---

# Silhouette Cameo 5 Alpha — Headless Cutting & Plotting Skill

Use this skill whenever the user wants to design, preflight, preview, calibrate, trace, or cut/plot vector artwork on a networked Silhouette Cameo 5 Alpha managed by `headless-cutter`.

`cutter` resolves the daemon URL in this order: `--url`, `CUTTER_URL` env var, `~/.config/headless-cutter/config.yaml` (`url: http://<host>:8765`), or `http://localhost:8765`.

## Golden Safety Rules

1. **Never fire a live cut without explicit human confirmation.** Always stage jobs first (default `require_confirm=true` / omit `--yes`), summarize the exact bounding box, material profile, AutoBlade depth/pressure/speed, and ask the user to confirm that the mat/material and tool are physically loaded before running `cutter confirm <job_id>` (or `cutter cut ... --yes`).
2. **Always check machine status first** (`cutter status`) to verify the cutter is connected, `state == "ready"` (not `unloaded` or `moving`), and the expected tool is detected in Tool 1 (`autoblade` vs `pen`).
3. **Always run `cutter preflight` before staging a job.** Inspect warnings (especially `<text>` or `<image>` warnings) and verify dimensions in millimetres match what the user asked for.
4. **Offer a blade-UP trace (`cutter trace <file.svg>`)** when placing decals on scrap vinyl or tight margins so the user can visually verify alignment before cutting.

## Authoring Cut-Ready SVGs

When generating SVGs programmatically for vinyl decals or pen plotting:

- **Use explicit millimetre units** on the root element:
  `<svg xmlns="http://www.w3.org/2000/svg" width="80mm" height="40mm" viewBox="0 0 80 40">`
- **Only emit vector geometry (`<path>`, `<rect>`, `<circle>`, `<ellipse>`, `<polygon>`, `<polyline>`, `<line>`).**
  - **Never use `<text>`** — cutters ignore text nodes. Convert glyphs to vector `<path>` outlines first (e.g., via `fontTools`).
  - **Never embed raster `<image>` tags** without vectorizing their contour first.
- **No overlapping duplicate lines** and **no tiny unweedable fragments**:
  - For adhesive vinyl decals, keep minimum feature/stroke widths `>= 1.5 mm` (`>= 2.0 mm` preferred for small lettering) so pieces do not lift during cutting or weeding.
  - Keep every cut contour closed cleanly (`Z`), and avoid hair-thin self-intersecting loops.
- **Leave a safe margin** (e.g., `>= 5 mm` from `(0, 0)` or pass `--offset-x 10 --offset-y 10` / `--weeding-box`).
- **For Heat Transfer Vinyl (HTV):** Use `--profile htv-mirror` (automatically mirrors horizontally) — do not manually mirror the SVG too or it will double-mirror.

## Standard Workflow

### 1. Check Machine & Profiles
```bash
cutter status
cutter profiles
```

### 2. Preflight & Generate Preview
```bash
cutter preflight design.svg --profile vinyl-kiss-cut --weeding-box --offset-x 10 --offset-y 10 --preview-out design.preview.svg
```
- Confirm `Valid: True`, zero errors, zero `<text>`/`<image>` warnings, and expected `BBox (mm)`.
- Open or inspect `design.preview.svg` (teal = cut paths, red dashed = pen-up travel, blue dashed = bounding box on the mat grid).

### 3. Optional Alignment Trace (Blade UP)
If the user wants to check where the decal will land on loaded vinyl:
```bash
cutter trace design.svg --profile vinyl-kiss-cut --offset-x 10 --offset-y 10
```

### 4. Stage Job & Request User Confirmation
```bash
cutter cut design.svg --profile vinyl-kiss-cut --weeding-box --offset-x 10 --offset-y 10
```
This stages the job in `pending_confirmation` and prints a `Job ID`. Report to the user:
- Dimensions (`W x H mm`) and offset on the mat (or `--mat no_mat` if loaded matless)
- Profile & settings (e.g., `vinyl-kiss-cut`: AutoBlade depth 2, pressure 12, speed 5, weeding box enabled)
- Detected machine state & Tool 1

Once the user confirms media & tool are loaded, execute:
```bash
cutter confirm <job_id> --wait
```

## Calibration / New Material Roll

When starting a new brand/thickness of vinyl, run a single 15 mm triangle-in-square test cut or a horizontal calibration sweep across depth/pressure pairs (`depth:pressure`):
```bash
# Single corner test cut
cutter test-cut --profile vinyl-kiss-cut --origin-x 10 --origin-y 10

# 4-step calibration sweep along the top strip (15mm squares, 5mm gap)
cutter calibrate --spec 1:14,1:18,2:12,2:16 --origin-x 10 --origin-y 10 --yes --wait
```
Adjust `--pressure` (1–40 on Cameo 5 Alpha) or `--depth` (1–10) until the outer square peels cleanly while the inner triangle stays stuck and the paper backing remains intact.

## HTTP API Reference (`$CUTTER_URL`)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Daemon liveness & backend (`usb` or `mock`) |
| `GET` | `/status` | Non-destructive USB probe (`state`, `firmware_version`, `tools`) |
| `GET` | `/profiles` | List material presets |
| `POST` | `/jobs/preflight` | Validate SVG/paths, return stats + `preview_svg` |
| `POST` | `/jobs` | Stage (`require_confirm: true`) or queue a cut/plot job |
| `POST` | `/jobs/{id}/confirm` | Start a staged job |
| `POST` | `/jobs/{id}/cancel` | Cancel pending/queued/running job |
| `POST` | `/machine/trace-bounds` | Blade-UP perimeter trace |
| `POST` | `/machine/home` | Return carriage to `(0, 0)` |
| `POST` | `/machine/feed` | Feed media (`{"feed_mm": 50}`) |
