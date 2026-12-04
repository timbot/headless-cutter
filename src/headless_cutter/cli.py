"""Command-line interface (`cutter`) for interacting with cutterd and local CAM preflight."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Annotated

import httpx
import typer
import yaml

from .cam.optimize import generate_test_cut_paths
from .cam.pipeline import prepare_job
from .models import CutSettings, EndPosition, JobSubmission, MatType

CONFIG_PATH = Path.home() / ".config" / "headless-cutter" / "config.yaml"


def _resolve_default_url(config_path: Path = CONFIG_PATH) -> str:
    env_url = os.environ.get("CUTTER_URL")
    if env_url:
        return env_url.strip()
    if config_path.exists():
        try:
            cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            if isinstance(cfg, dict) and cfg.get("url"):
                return str(cfg["url"]).strip()
        except Exception:
            pass
    return "http://localhost:8765"


DEFAULT_URL = _resolve_default_url()

app = typer.Typer(
    name="cutter",
    help="Headless Silhouette Cameo 5 Alpha CLI — preflight, trace, and send cut/plot jobs.",
    no_args_is_help=True,
)


def _client(url: str) -> httpx.Client:
    return httpx.Client(base_url=url.rstrip("/"), timeout=60.0)


def _print_json(data: object) -> None:
    typer.echo(json.dumps(data, indent=2, default=str))


def _build_override(
    mat: MatType | None,
    depth: int | None,
    pressure: int | None,
    speed: int | None,
    passes: int | None,
    offset_x: float | None,
    offset_y: float | None,
    mirror_x: bool | None,
    weeding_box: bool | None,
    weeding_margin: float | None,
    end_position: EndPosition | None,
    pen: bool | None,
) -> CutSettings | None:
    fields: dict[str, object] = {}
    if mat is not None:
        fields["cutting_mat"] = mat
    if depth is not None:
        fields["depth"] = depth
    if pressure is not None:
        fields["pressure"] = pressure
    if speed is not None:
        fields["speed"] = speed
    if passes is not None:
        fields["passes"] = passes
    if offset_x is not None:
        fields["offset_x_mm"] = offset_x
    if offset_y is not None:
        fields["offset_y_mm"] = offset_y
    if mirror_x is not None:
        fields["mirror_x"] = mirror_x
    if weeding_box is not None:
        fields["weeding_box"] = weeding_box
    if weeding_margin is not None:
        fields["weeding_box_margin_mm"] = weeding_margin
    if end_position is not None:
        fields["end_position"] = end_position
    if pen is not None:
        fields["pen"] = pen
        if pen:
            fields["autoblade"] = False
            fields["blade_diameter_mm"] = 0.0
            fields["sharpen_corners"] = False
    return CutSettings.model_validate(fields) if fields else None


def _handle_http_error(exc: Exception) -> None:
    if isinstance(exc, httpx.HTTPStatusError):
        typer.secho(
            f"HTTP {exc.response.status_code}: {exc.response.text}",
            fg=typer.colors.RED,
            err=True,
        )
    else:
        typer.secho(f"Connection error: {exc}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


@app.command()
def status(
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
    as_json: Annotated[bool, typer.Option("--json", help="Output raw JSON")] = False,
) -> None:
    """Query Cameo 5A USB connection, firmware version, installed tools, and ready state."""
    try:
        with _client(url) as client:
            resp = client.get("/status")
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        _handle_http_error(exc)
        return

    if as_json:
        _print_json(data)
        return

    typer.echo(f"Backend:   {data['backend']}")
    typer.echo(f"Connected: {data['connected']}")
    typer.echo(f"State:     {data['state']}")
    if data.get("hardware_name"):
        typer.echo(
            f"Hardware:  {data['hardware_name']} ({data.get('vendor_id')}:{data.get('product_id')})"
        )
    if data.get("serial_number"):
        typer.echo(f"Serial:    {data['serial_number']}")
    if data.get("firmware_version"):
        typer.echo(f"Firmware:  {data['firmware_version']}")
    if data.get("tools"):
        tools_str = ", ".join(f"Tool {t['slot']}={t['tool_name']}" for t in data["tools"])
        typer.echo(f"Tools:     {tools_str}")
    if data.get("active_job_id"):
        typer.echo(f"ActiveJob: {data['active_job_id']}")
    if data.get("error"):
        typer.secho(f"Error:     {data['error']}", fg=typer.colors.YELLOW)


@app.command()
def profiles(
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """List available material presets from cutterd."""
    try:
        with _client(url) as client:
            resp = client.get("/profiles")
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        _handle_http_error(exc)
        return

    if as_json:
        _print_json(data)
        return

    for p in data:
        s = p["settings"]
        mode = "pen" if s["pen"] else f"depth={s['depth']}"
        typer.echo(
            f"{p['name']:18s} [{mode}, pressure={s['pressure']}, speed={s['speed']}, passes={s['passes']}]"
        )
        typer.echo(f"  {p['description']}")


@app.command()
def preflight(
    svg_file: Annotated[Path, typer.Argument(exists=True, readable=True)],
    profile: Annotated[str, typer.Option("--profile", "-p")] = "vinyl-kiss-cut",
    mat: Annotated[MatType | None, typer.Option("--mat")] = None,
    depth: Annotated[int | None, typer.Option("--depth")] = None,
    pressure: Annotated[int | None, typer.Option("--pressure")] = None,
    speed: Annotated[int | None, typer.Option("--speed")] = None,
    passes: Annotated[int | None, typer.Option("--passes")] = None,
    offset_x: Annotated[float | None, typer.Option("--offset-x")] = None,
    offset_y: Annotated[float | None, typer.Option("--offset-y")] = None,
    mirror_x: Annotated[bool | None, typer.Option("--mirror/--no-mirror")] = None,
    weeding_box: Annotated[bool | None, typer.Option("--weeding-box/--no-weeding-box")] = None,
    weeding_margin: Annotated[float | None, typer.Option("--weeding-margin")] = None,
    align_origin: Annotated[bool, typer.Option("--align-origin")] = False,
    preview_out: Annotated[Path | None, typer.Option("--preview-out", "-o")] = None,
    local: Annotated[bool, typer.Option("--local", help="Run preflight offline without contacting Pi")] = False,
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Validate an SVG, inspect bounds/cut stats, and optionally write a toolpath preview SVG."""
    override = _build_override(
        mat, depth, pressure, speed, passes, offset_x, offset_y, mirror_x, weeding_box, weeding_margin, None, None
    )
    sub = JobSubmission(
        name=svg_file.stem,
        svg=svg_file.read_text(encoding="utf-8"),
        profile=profile,
        settings=override,
        align_origin=align_origin,
    )

    if local:
        data = prepare_job(sub).preflight.model_dump(mode="json")
    else:
        try:
            with _client(url) as client:
                resp = client.post("/jobs/preflight", json=sub.model_dump(mode="json", exclude_unset=True))
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            _handle_http_error(exc)
            return

    if preview_out and data.get("preview_svg"):
        preview_out.write_text(data["preview_svg"], encoding="utf-8")
        typer.echo(f"Wrote preview SVG to {preview_out}")

    if as_json:
        out = dict(data)
        out.pop("preview_svg", None)
        _print_json(out)
        return

    typer.echo(f"Valid:      {data['valid']}")
    typer.echo(f"Paths:      {data['path_count']} ({data['point_count']} pts)")
    typer.echo(f"Cut length: {data['cut_length_mm']} mm  |  Travel: {data['travel_length_mm']} mm")
    typer.echo(f"Est. time:  ~{data['estimated_seconds']} s  |  GPGL: {data['gpgl_bytes']} bytes")
    if data.get("bbox"):
        bb = data["bbox"]
        w = bb["max_x"] - bb["min_x"]
        h = bb["max_y"] - bb["min_y"]
        typer.echo(
            f"BBox (mm):  ({bb['min_x']:.1f}, {bb['min_y']:.1f}) -> ({bb['max_x']:.1f}, {bb['max_y']:.1f})  [{w:.1f} x {h:.1f} mm]"
        )
    typer.echo(f"Workspace:  {data['workspace_width_mm']:.1f} x {data['workspace_height_mm']:.1f} mm")
    for w_msg in data.get("warnings", []):
        typer.secho(f"WARNING: {w_msg}", fg=typer.colors.YELLOW)
    for e_msg in data.get("errors", []):
        typer.secho(f"ERROR:   {e_msg}", fg=typer.colors.RED)

    if not data["valid"]:
        raise typer.Exit(code=2)


@app.command()
def trace(
    svg_file: Annotated[Path, typer.Argument(exists=True, readable=True)],
    profile: Annotated[str, typer.Option("--profile", "-p")] = "vinyl-kiss-cut",
    mat: Annotated[MatType | None, typer.Option("--mat")] = None,
    offset_x: Annotated[float | None, typer.Option("--offset-x")] = None,
    offset_y: Annotated[float | None, typer.Option("--offset-y")] = None,
    align_origin: Annotated[bool, typer.Option("--align-origin")] = False,
    passes: Annotated[int, typer.Option("--passes")] = 1,
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
) -> None:
    """Air-trace an SVG's bounding box with the blade UP to verify alignment on media."""
    override = _build_override(mat, None, None, None, None, offset_x, offset_y, None, None, None, None, None)
    payload: dict[str, object] = {
        "svg": svg_file.read_text(encoding="utf-8"),
        "profile": profile,
        "passes": passes,
        "align_origin": align_origin,
    }
    if override is not None:
        payload["settings"] = override.model_dump(mode="json", exclude_unset=True)
    try:
        with _client(url) as client:
            resp = client.post("/machine/trace-bounds", json=payload)
            resp.raise_for_status()
            _print_json(resp.json())
    except Exception as exc:
        _handle_http_error(exc)


@app.command()
def cut(
    svg_file: Annotated[Path, typer.Argument(exists=True, readable=True)],
    profile: Annotated[str, typer.Option("--profile", "-p")] = "vinyl-kiss-cut",
    name: Annotated[str | None, typer.Option("--name")] = None,
    mat: Annotated[MatType | None, typer.Option("--mat")] = None,
    depth: Annotated[int | None, typer.Option("--depth")] = None,
    pressure: Annotated[int | None, typer.Option("--pressure")] = None,
    speed: Annotated[int | None, typer.Option("--speed")] = None,
    passes: Annotated[int | None, typer.Option("--passes")] = None,
    offset_x: Annotated[float | None, typer.Option("--offset-x")] = None,
    offset_y: Annotated[float | None, typer.Option("--offset-y")] = None,
    mirror_x: Annotated[bool | None, typer.Option("--mirror/--no-mirror")] = None,
    weeding_box: Annotated[bool | None, typer.Option("--weeding-box/--no-weeding-box")] = None,
    weeding_margin: Annotated[float | None, typer.Option("--weeding-margin")] = None,
    end_position: Annotated[EndPosition | None, typer.Option("--end-position")] = None,
    pen: Annotated[bool | None, typer.Option("--pen/--blade")] = None,
    align_origin: Annotated[bool, typer.Option("--align-origin")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Compile & validate without touching hardware")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Immediately confirm and start cutting")] = False,
    wait: Annotated[bool, typer.Option("--wait", help="Poll until the job completes")] = False,
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Submit an SVG cut/plot job. Stages in pending_confirmation unless --yes or --dry-run is set."""
    override = _build_override(
        mat, depth, pressure, speed, passes, offset_x, offset_y, mirror_x, weeding_box, weeding_margin, end_position, pen
    )
    sub = JobSubmission(
        name=name or svg_file.stem,
        svg=svg_file.read_text(encoding="utf-8"),
        profile=profile,
        settings=override,
        dry_run=dry_run,
        require_confirm=(not yes),
        align_origin=align_origin,
    )
    try:
        with _client(url) as client:
            resp = client.post("/jobs", json=sub.model_dump(mode="json", exclude_unset=True))
            resp.raise_for_status()
            job = resp.json()

            if wait and job["status"] in ("queued", "running"):
                while job["status"] in ("queued", "running"):
                    time.sleep(0.5)
                    r = client.get(f"/jobs/{job['id']}")
                    r.raise_for_status()
                    job = r.json()
    except Exception as exc:
        _handle_http_error(exc)
        return

    if as_json:
        out = dict(job)
        if "preflight" in out and isinstance(out["preflight"], dict):
            out["preflight"] = {k: v for k, v in out["preflight"].items() if k != "preview_svg"}
        _print_json(out)
        return

    typer.echo(f"Job ID: {job['id']}  |  Name: {job['name']}  |  Status: {job['status']}")
    if job["status"] == "pending_confirmation":
        typer.echo(f"Confirm when media is loaded: cutter confirm {job['id']}")


@app.command("test-cut")
def test_cut(
    profile: Annotated[str, typer.Option("--profile", "-p")] = "vinyl-kiss-cut",
    mat: Annotated[MatType | None, typer.Option("--mat")] = None,
    size_mm: Annotated[float, typer.Option("--size")] = 15.0,
    origin_x: Annotated[float, typer.Option("--origin-x")] = 10.0,
    origin_y: Annotated[float, typer.Option("--origin-y")] = 10.0,
    depth: Annotated[int | None, typer.Option("--depth")] = None,
    pressure: Annotated[int | None, typer.Option("--pressure")] = None,
    speed: Annotated[int | None, typer.Option("--speed")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
    wait: Annotated[bool, typer.Option("--wait")] = False,
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
) -> None:
    """Queue a classic triangle-in-square vinyl calibration test cut."""
    paths = generate_test_cut_paths(size_mm=size_mm, origin_x_mm=origin_x, origin_y_mm=origin_y)
    override = _build_override(mat, depth, pressure, speed, None, None, None, None, None, None, None, None)
    sub = JobSubmission(
        name=f"test-cut-{size_mm:.0f}mm",
        paths_mm=paths,
        profile=profile,
        settings=override,
        dry_run=dry_run,
        require_confirm=(not yes),
        optimize_paths=False,
    )
    try:
        with _client(url) as client:
            resp = client.post("/jobs", json=sub.model_dump(mode="json", exclude_unset=True))
            resp.raise_for_status()
            job = resp.json()
            if wait and job["status"] in ("queued", "running"):
                while job["status"] in ("queued", "running"):
                    time.sleep(0.5)
                    r = client.get(f"/jobs/{job['id']}")
                    r.raise_for_status()
                    job = r.json()
    except Exception as exc:
        _handle_http_error(exc)
        return
    typer.echo(f"Job ID: {job['id']}  |  Status: {job['status']}")
    if job["status"] == "pending_confirmation":
        typer.echo(f"Confirm when media is loaded: cutter confirm {job['id']}")


def _parse_calibration_specs(spec_str: str) -> list[tuple[int, int]]:
    """Parse 'depth:pressure,...' specs (e.g. '1:14,1:18,2:12,2:16')."""
    pairs: list[tuple[int, int]] = []
    for raw_item in spec_str.split(","):
        item = raw_item.strip()
        if not item:
            continue
        if ":" not in item:
            raise typer.BadParameter(
                f"Invalid spec '{item}'. Expected 'depth:pressure' pairs like '1:14,2:12'."
            )
        d_str, p_str = item.split(":", 1)
        try:
            depth = int(d_str.strip())
            pressure = int(p_str.strip())
        except ValueError as exc:
            raise typer.BadParameter(
                f"Invalid numeric values in spec '{item}'. Expected integers 'depth:pressure'."
            ) from exc
        if not (0 <= depth <= 10):
            raise typer.BadParameter(f"Depth {depth} out of range 0..10 in '{item}'.")
        if not (1 <= pressure <= 40):
            raise typer.BadParameter(f"Pressure {pressure} out of range 1..40 in '{item}'.")
        pairs.append((depth, pressure))
    if not pairs:
        raise typer.BadParameter("At least one 'depth:pressure' pair is required.")
    return pairs


@app.command()
def calibrate(
    spec: Annotated[
        str,
        typer.Option(
            "--spec",
            "-s",
            help="Comma-separated depth:pressure pairs to sweep left-to-right",
        ),
    ] = "1:14,1:18,2:12,2:16",
    profile: Annotated[str, typer.Option("--profile", "-p")] = "vinyl-kiss-cut",
    mat: Annotated[MatType | None, typer.Option("--mat")] = None,
    size_mm: Annotated[float, typer.Option("--size")] = 15.0,
    gap_mm: Annotated[float, typer.Option("--gap")] = 5.0,
    origin_x: Annotated[float, typer.Option("--origin-x")] = 10.0,
    origin_y: Annotated[float, typer.Option("--origin-y")] = 10.0,
    speed: Annotated[int | None, typer.Option("--speed")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
    wait: Annotated[bool, typer.Option("--wait")] = False,
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
) -> None:
    """Queue a horizontal calibration array of triangle-in-square test cuts across depth/pressure."""
    pairs = _parse_calibration_specs(spec)
    queued: list[tuple[str, int, float, int, int]] = []
    try:
        with _client(url) as client:
            for idx, (depth, pressure) in enumerate(pairs, start=1):
                ox = origin_x + (idx - 1) * (size_mm + gap_mm)
                paths = generate_test_cut_paths(
                    size_mm=size_mm, origin_x_mm=ox, origin_y_mm=origin_y
                )
                override = _build_override(
                    mat, depth, pressure, speed, None, None, None, None, None, None, None, None
                )
                sub = JobSubmission(
                    name=f"cal-{idx}-d{depth}-p{pressure}",
                    paths_mm=paths,
                    profile=profile,
                    settings=override,
                    dry_run=dry_run,
                    require_confirm=(not yes),
                    optimize_paths=False,
                )
                resp = client.post("/jobs", json=sub.model_dump(mode="json", exclude_unset=True))
                resp.raise_for_status()
                job = resp.json()
                queued.append((job["id"], idx, ox, depth, pressure))
                typer.echo(
                    f"#{idx}  x={ox:5.1f}..{ox + size_mm:5.1f} mm  depth={depth:2d}  "
                    f"pressure={pressure:2d}  -> {job['id']} ({job['status']})"
                )

            if wait and (yes or dry_run):
                while True:
                    states = [client.get(f"/jobs/{jid}").json() for jid, *_ in queued]
                    if all(s["status"] not in ("queued", "running") for s in states):
                        typer.echo("Calibration array finished:")
                        for s, (_, idx, ox, depth, pressure) in zip(states, queued):
                            typer.echo(
                                f"  #{idx} (d={depth}, p={pressure} @ x={ox:.0f}mm): {s['status']}"
                                + (f" [error: {s['error']}]" if s.get("error") else "")
                            )
                        break
                    time.sleep(0.5)
    except Exception as exc:
        _handle_http_error(exc)
        return

    if not yes and not dry_run:
        typer.echo("Jobs staged. Confirm each or re-run with --yes --wait when ready.")


@app.command()
def confirm(
    job_id: Annotated[str, typer.Argument()],
    wait: Annotated[bool, typer.Option("--wait")] = False,
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
) -> None:
    """Confirm a staged job and start cutting."""
    try:
        with _client(url) as client:
            resp = client.post(f"/jobs/{job_id}/confirm")
            resp.raise_for_status()
            job = resp.json()
            if wait:
                while job["status"] in ("queued", "running"):
                    time.sleep(0.5)
                    r = client.get(f"/jobs/{job_id}")
                    r.raise_for_status()
                    job = r.json()
    except Exception as exc:
        _handle_http_error(exc)
        return
    typer.echo(f"Job {job['id']}: {job['status']}")


@app.command()
def cancel(
    job_id: Annotated[str, typer.Argument()],
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
) -> None:
    """Cancel a pending, queued, or running job."""
    try:
        with _client(url) as client:
            resp = client.post(f"/jobs/{job_id}/cancel")
            resp.raise_for_status()
            job = resp.json()
    except Exception as exc:
        _handle_http_error(exc)
        return
    typer.echo(f"Job {job['id']}: {job['status']}")


@app.command()
def jobs(
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """List recent jobs on cutterd."""
    try:
        with _client(url) as client:
            resp = client.get("/jobs")
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        _handle_http_error(exc)
        return
    if as_json:
        _print_json(data)
        return
    if not data:
        typer.echo("No jobs yet.")
        return
    for j in data:
        typer.echo(f"{j['id']}  {j['status']:20s}  {j['name']}  (profile={j.get('profile')})")


@app.command()
def home(
    url: Annotated[str, typer.Option("--url", envvar="CUTTER_URL")] = DEFAULT_URL,
) -> None:
    """Return the carriage to origin (0, 0) with blade up."""
    try:
        with _client(url) as client:
            resp = client.post("/machine/home")
            resp.raise_for_status()
            _print_json(resp.json())
    except Exception as exc:
        _handle_http_error(exc)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
