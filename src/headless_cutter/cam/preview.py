"""Render a clean SVG toolpath preview overlaid on the Cameo workspace/mat."""

from __future__ import annotations

from ..models import BoundingBox, CutSettings


def render_preview_svg(
    paths_mm: list[list[tuple[float, float]]],
    workspace_width_mm: float,
    workspace_height_mm: float,
    settings: CutSettings,
    bbox: BoundingBox | None = None,
) -> str:
    """Render a standalone SVG showing workspace grid, travel moves, cut paths, and bounds."""
    w = workspace_width_mm
    h = workspace_height_mm
    ox = settings.offset_x_mm
    oy = settings.offset_y_mm

    # Keep viewBox readable for tall roll media by capping display height around design
    display_h = h
    if h > 400.0 and bbox is not None:
        display_h = max(304.8, min(h, bbox.max_y + oy + 40.0))

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.2f} {display_h:.2f}" '
        f'width="{w:.1f}mm" height="{display_h:.1f}mm">',
        "  <style>",
        "    .bg { fill: #f8fafc; stroke: #334155; stroke-width: 0.6; }",
        "    .grid { stroke: #e2e8f0; stroke-width: 0.25; }",
        "    .grid-major { stroke: #cbd5e1; stroke-width: 0.45; }",
        "    .travel { fill: none; stroke: #ef4444; stroke-width: 0.35; stroke-dasharray: 1.5,1.5; opacity: 0.65; }",
        "    .cut { fill: none; stroke: #0f766e; stroke-width: 0.55; stroke-linecap: round; stroke-linejoin: round; }",
        "    .bbox { fill: none; stroke: #2563eb; stroke-width: 0.5; stroke-dasharray: 3,2; }",
        "    .start { fill: #f59e0b; }",
        "    .label { font-family: monospace; font-size: 5px; fill: #1e293b; }",
        "  </style>",
        f'  <rect class="bg" x="0" y="0" width="{w:.2f}" height="{display_h:.2f}" />',
    ]

    # 10mm minor / 50mm major grid
    x = 10.0
    while x < w:
        cls = "grid-major" if int(round(x)) % 50 == 0 else "grid"
        lines.append(f'  <line class="{cls}" x1="{x:.2f}" y1="0" x2="{x:.2f}" y2="{display_h:.2f}" />')
        x += 10.0
    y = 10.0
    while y < display_h:
        cls = "grid-major" if int(round(y)) % 50 == 0 else "grid"
        lines.append(f'  <line class="{cls}" x1="0" y1="{y:.2f}" x2="{w:.2f}" y2="{y:.2f}" />')
        y += 10.0

    # Travel moves + cut paths
    cursor = (0.0, 0.0)
    for path in paths_mm:
        if len(path) < 2:
            continue
        p0 = (path[0][0] + ox, path[0][1] + oy)
        lines.append(
            f'  <line class="travel" x1="{cursor[0]:.2f}" y1="{cursor[1]:.2f}" '
            f'x2="{p0[0]:.2f}" y2="{p0[1]:.2f}" />'
        )
        pts_str = " ".join(f"{px + ox:.2f},{py + oy:.2f}" for px, py in path)
        lines.append(f'  <polyline class="cut" points="{pts_str}" />')
        lines.append(f'  <circle class="start" cx="{p0[0]:.2f}" cy="{p0[1]:.2f}" r="0.7" />')
        cursor = (path[-1][0] + ox, path[-1][1] + oy)

    # Bounding box overlay + label
    if bbox is not None:
        bx = bbox.min_x + ox
        by = bbox.min_y + oy
        bw = bbox.width_mm
        bh = bbox.height_mm
        lines.append(
            f'  <rect class="bbox" x="{bx:.2f}" y="{by:.2f}" width="{bw:.2f}" height="{bh:.2f}" />'
        )
        label_y = max(6.0, by - 2.0)
        lines.append(
            f'  <text class="label" x="{bx:.2f}" y="{label_y:.2f}">'
            f"{bw:.1f} x {bh:.1f} mm (origin {bx:.1f},{by:.1f})</text>"
        )

    lines.append("</svg>")
    return "\n".join(lines)
