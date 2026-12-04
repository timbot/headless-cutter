"""Unified job preparation & preflight validation pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..driver.protocol import (
    CAMEO_5_ALPHA,
    HardwareSpec,
    build_end_commands,
    build_mat_and_boundary_commands,
    build_path_commands,
    build_tool_setup_commands,
    delimit_commands,
    workspace_dimensions_mm,
)
from ..models import BoundingBox, CutSettings, JobSubmission, PreflightResult
from ..profiles import resolve_settings
from .optimize import (
    add_weeding_box,
    align_to_origin,
    compute_bbox,
    measure_paths,
    mirror_paths_x,
    optimize_cut_order,
)
from .preview import render_preview_svg
from .svg_parser import parse_svg_to_mm


@dataclass
class PreparedJob:
    paths_mm: list[list[tuple[float, float]]]
    settings: CutSettings
    preflight: PreflightResult


def prepare_job(
    submission: JobSubmission,
    hardware: HardwareSpec = CAMEO_5_ALPHA,
    profiles_file: Path | None = None,
) -> PreparedJob:
    """Parse SVG/paths, apply CAM transforms, validate safety bounds, and produce preview."""
    errors: list[str] = []
    warnings: list[str] = []

    settings = resolve_settings(submission.profile, submission.settings, custom_file=profiles_file)

    paths: list[list[tuple[float, float]]] = []
    if submission.svg is not None:
        parsed = parse_svg_to_mm(
            submission.svg, flatten_tolerance_mm=submission.flatten_tolerance_mm
        )
        paths = parsed.paths_mm
        warnings.extend(parsed.warnings)
    elif submission.paths_mm is not None:
        paths = [[(float(x), float(y)) for x, y in p] for p in submission.paths_mm]
    else:
        errors.append("Either 'svg' or 'paths_mm' must be provided.")

    if not paths:
        errors.append("No drawable vector paths found in input.")

    if paths:
        if submission.align_origin:
            paths = align_to_origin(paths, margin_mm=0.0)
        if settings.mirror_x:
            paths = mirror_paths_x(paths)
        if submission.optimize_paths:
            paths = optimize_cut_order(paths)
        if settings.weeding_box:
            paths = add_weeding_box(paths, margin_mm=settings.weeding_box_margin_mm)

    ws_w, ws_h = workspace_dimensions_mm(settings, hardware)
    bbox = compute_bbox(paths)

    if bbox is not None:
        eff_min_x = bbox.min_x + settings.offset_x_mm
        eff_min_y = bbox.min_y + settings.offset_y_mm
        eff_max_x = bbox.max_x + settings.offset_x_mm
        eff_max_y = bbox.max_y + settings.offset_y_mm

        if eff_min_x < -0.05 or eff_min_y < -0.05:
            errors.append(
                f"Design has negative coordinates ({eff_min_x:.2f}, {eff_min_y:.2f}) mm. "
                "Use align_origin=true or shift your SVG viewBox."
            )
        if eff_max_x > ws_w + 0.05:
            errors.append(
                f"Design exceeds workspace width: max X = {eff_max_x:.2f} mm > {ws_w:.2f} mm "
                f"({settings.cutting_mat.value})."
            )
        if eff_max_y > ws_h + 0.05:
            errors.append(
                f"Design exceeds workspace height: max Y = {eff_max_y:.2f} mm > {ws_h:.2f} mm "
                f"({settings.cutting_mat.value})."
            )
        if bbox.width_mm < 1.0 and bbox.height_mm < 1.0:
            warnings.append(
                f"Design is very small ({bbox.width_mm:.2f} x {bbox.height_mm:.2f} mm) — check SVG units."
            )

    if settings.pressure > hardware.max_pressure:
        warnings.append(
            f"Pressure {settings.pressure} exceeds hardware max {hardware.max_pressure} and will be clamped."
        )

    path_count, point_count, cut_len, travel_len = measure_paths(paths)

    # Rough speed model: speed 1..30 roughly maps to ~15..300 mm/s
    cut_speed_mm_s = max(12.0, settings.speed * 10.0)
    travel_speed_mm_s = 120.0
    est_seconds = round(
        ((cut_len * settings.passes) / cut_speed_mm_s)
        + ((travel_len * settings.passes) / travel_speed_mm_s)
        + (path_count * 0.15)
        + 3.0,
        1,
    )

    gpgl_bytes = 0
    if paths and not errors:
        cmds = (
            build_mat_and_boundary_commands(settings, hardware)
            + build_tool_setup_commands(settings, hardware)
            + build_path_commands(paths, settings, hardware)
            + build_end_commands(settings, max_y_mm=bbox.max_y if bbox else 0.0)
        )
        gpgl_bytes = len(delimit_commands(cmds))

    preview_svg = render_preview_svg(paths, ws_w, ws_h, settings, bbox=bbox) if paths else ""

    preflight = PreflightResult(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        path_count=path_count,
        point_count=point_count,
        cut_length_mm=cut_len,
        travel_length_mm=travel_len,
        estimated_seconds=est_seconds,
        bbox=bbox,
        workspace_width_mm=ws_w,
        workspace_height_mm=ws_h,
        effective_settings=settings,
        gpgl_bytes=gpgl_bytes,
        preview_svg=preview_svg,
    )
    return PreparedJob(paths_mm=paths, settings=settings, preflight=preflight)
