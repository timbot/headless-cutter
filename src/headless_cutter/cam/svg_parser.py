"""Pure-Python SVG -> millimeter polylines parser using svgelements."""

from __future__ import annotations

import io
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from svgelements import SVG, Arc, Close, CubicBezier, Line, Move, Path, QuadraticBezier, Shape

# CSS/SVG standard: 96 px = 1 inch = 25.4 mm
MM_PER_PX = 25.4 / 96.0


@dataclass
class ParsedSVG:
    paths_mm: list[list[tuple[float, float]]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    doc_width_mm: float | None = None
    doc_height_mm: float | None = None


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _flatten_cubic(
    seg: CubicBezier, scale: float, tol_mm: float, max_steps: int = 128
) -> list[tuple[float, float]]:
    # Chord + control polygon upper bound for segment count
    p0 = (seg.start.x * scale, seg.start.y * scale)
    p1 = (seg.control1.x * scale, seg.control1.y * scale)
    p2 = (seg.control2.x * scale, seg.control2.y * scale)
    p3 = (seg.end.x * scale, seg.end.y * scale)
    poly_len = _dist(p0, p1) + _dist(p1, p2) + _dist(p2, p3)
    if poly_len <= tol_mm:
        return [p3]
    steps = max(4, min(max_steps, int(math.ceil(poly_len / max(tol_mm * 2.5, 0.05)))))
    pts: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        pt = seg.point(i / steps)
        pts.append((pt.x * scale, pt.y * scale))
    return pts


def _flatten_quadratic(
    seg: QuadraticBezier, scale: float, tol_mm: float, max_steps: int = 96
) -> list[tuple[float, float]]:
    p0 = (seg.start.x * scale, seg.start.y * scale)
    p1 = (seg.control.x * scale, seg.control.y * scale)
    p2 = (seg.end.x * scale, seg.end.y * scale)
    poly_len = _dist(p0, p1) + _dist(p1, p2)
    if poly_len <= tol_mm:
        return [p2]
    steps = max(4, min(max_steps, int(math.ceil(poly_len / max(tol_mm * 2.5, 0.05)))))
    pts: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        pt = seg.point(i / steps)
        pts.append((pt.x * scale, pt.y * scale))
    return pts


def _flatten_arc(
    seg: Arc, scale: float, tol_mm: float, max_steps: int = 180
) -> list[tuple[float, float]]:
    arc_len = seg.length() * scale
    if arc_len <= tol_mm:
        return [(seg.end.x * scale, seg.end.y * scale)]
    r = max(abs(seg.rx), abs(seg.ry)) * scale
    if r > tol_mm:
        # Sagitta formula: dtheta = 2 * acos(1 - tol / r)
        ratio = max(-1.0, min(1.0, 1.0 - tol_mm / r))
        dtheta = max(0.02, 2.0 * math.acos(ratio))
        steps_angle = int(math.ceil(abs(seg.sweep) / dtheta))
    else:
        steps_angle = 8
    steps = max(6, min(max_steps, max(steps_angle, int(math.ceil(arc_len / max(tol_mm * 4.0, 0.1))))))
    pts: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        pt = seg.point(i / steps)
        pts.append((pt.x * scale, pt.y * scale))
    return pts


def _extract_polylines_from_path(
    path: Path, scale: float, tol_mm: float
) -> list[list[tuple[float, float]]]:
    polylines: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []

    for seg in path:
        if isinstance(seg, Move):
            if len(current) >= 2:
                polylines.append(current)
            current = [(seg.end.x * scale, seg.end.y * scale)]
        elif isinstance(seg, Line):
            if not current:
                current = [(seg.start.x * scale, seg.start.y * scale)]
            end_pt = (seg.end.x * scale, seg.end.y * scale)
            if _dist(current[-1], end_pt) > 1e-4:
                current.append(end_pt)
        elif isinstance(seg, Close):
            if current:
                end_pt = (seg.end.x * scale, seg.end.y * scale)
                if _dist(current[-1], end_pt) > 1e-4:
                    current.append(end_pt)
                if len(current) >= 2:
                    polylines.append(current)
                current = []
        elif isinstance(seg, CubicBezier):
            if not current:
                current = [(seg.start.x * scale, seg.start.y * scale)]
            current.extend(_flatten_cubic(seg, scale, tol_mm))
        elif isinstance(seg, QuadraticBezier):
            if not current:
                current = [(seg.start.x * scale, seg.start.y * scale)]
            current.extend(_flatten_quadratic(seg, scale, tol_mm))
        elif isinstance(seg, Arc):
            if not current:
                current = [(seg.start.x * scale, seg.start.y * scale)]
            current.extend(_flatten_arc(seg, scale, tol_mm))

    if len(current) >= 2:
        polylines.append(current)
    return polylines


def _inspect_unsupported_elements(svg_text: str) -> list[str]:
    warnings: list[str] = []
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError:
        return warnings

    has_text = False
    has_image = False
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag in ("text", "tspan"):
            has_text = True
        elif tag == "image":
            has_image = True

    if has_text:
        warnings.append(
            "SVG contains <text> elements which are ignored by cutters — convert text to vector <path> outlines first."
        )
    if has_image:
        warnings.append(
            "SVG contains embedded raster <image> elements which cannot be cut directly."
        )
    return warnings


def parse_svg_to_mm(svg_text: str, flatten_tolerance_mm: float = 0.15) -> ParsedSVG:
    """Parse an SVG string into millimeter-space polylines."""
    warnings = _inspect_unsupported_elements(svg_text)
    # svgelements resolves CSS/SVG lengths into 96 DPI user-space pixels (ppi=96.0)
    svg = SVG.parse(io.StringIO(svg_text), ppi=96.0)
    scale = MM_PER_PX

    doc_w = float(svg.width) * scale if svg.width is not None else None
    doc_h = float(svg.height) * scale if svg.height is not None else None

    polylines: list[list[tuple[float, float]]] = []
    for elem in svg.elements():
        if not isinstance(elem, Shape):
            continue
        # Skip invisible/display:none elements
        values = getattr(elem, "values", {}) or {}
        if values.get("display") == "none" or values.get("visibility") == "hidden":
            continue
        try:
            path = Path(elem)
            path.reify()
        except Exception as exc:
            warnings.append(f"Skipped unconvertible SVG element {type(elem).__name__}: {exc}")
            continue
        polylines.extend(_extract_polylines_from_path(path, scale, flatten_tolerance_mm))

    return ParsedSVG(
        paths_mm=polylines,
        warnings=warnings,
        doc_width_mm=doc_w,
        doc_height_mm=doc_h,
    )
