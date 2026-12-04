"""CAM path operations: bounds, mirroring, weeding boxes, nesting/travel ordering, and test cuts."""

from __future__ import annotations

import math

from ..models import BoundingBox

Point = tuple[float, float]
Polyline = list[Point]


def _dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def compute_bbox(paths: list[Polyline]) -> BoundingBox | None:
    xs = [pt[0] for p in paths for pt in p]
    ys = [pt[1] for p in paths for pt in p]
    if not xs:
        return None
    return BoundingBox(min_x=min(xs), min_y=min(ys), max_x=max(xs), max_y=max(ys))


def align_to_origin(paths: list[Polyline], margin_mm: float = 0.0) -> list[Polyline]:
    """Translate all paths so the design's top-left bounding box starts at (margin_mm, margin_mm)."""
    bb = compute_bbox(paths)
    if bb is None:
        return []
    dx = margin_mm - bb.min_x
    dy = margin_mm - bb.min_y
    return [[(x + dx, y + dy) for x, y in p] for p in paths]


def mirror_paths_x(paths: list[Polyline]) -> list[Polyline]:
    """Mirror paths horizontally within their own bounding box (for HTV)."""
    bb = compute_bbox(paths)
    if bb is None:
        return []
    span = bb.min_x + bb.max_x
    return [[(span - x, y) for x, y in p] for p in paths]


def add_weeding_box(paths: list[Polyline], margin_mm: float = 5.0) -> list[Polyline]:
    """Append a rectangular weeding border around the design, shifting if needed to stay >= 0."""
    bb = compute_bbox(paths)
    if bb is None:
        return []
    shift_x = max(0.0, margin_mm - bb.min_x)
    shift_y = max(0.0, margin_mm - bb.min_y)
    shifted = [[(x + shift_x, y + shift_y) for x, y in p] for p in paths]
    sbb = compute_bbox(shifted)
    assert sbb is not None
    x0 = sbb.min_x - margin_mm
    y0 = sbb.min_y - margin_mm
    x1 = sbb.max_x + margin_mm
    y1 = sbb.max_y + margin_mm
    box: Polyline = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return shifted + [box]


def _path_signature(path: Polyline, quant_mm: float = 0.05) -> tuple[tuple[int, int], ...]:
    return tuple((int(round(x / quant_mm)), int(round(y / quant_mm))) for x, y in path)


def deduplicate_paths(paths: list[Polyline]) -> list[Polyline]:
    """Drop exact duplicate polylines (including reversed duplicates) to prevent double-cuts."""
    seen: set[tuple[tuple[int, int], ...]] = set()
    result: list[Polyline] = []
    for p in paths:
        if len(p) < 2:
            continue
        sig = _path_signature(p)
        rev = tuple(reversed(sig))
        if sig in seen or rev in seen:
            continue
        seen.add(sig)
        result.append(p)
    return result


def _bbox_of(path: Polyline) -> tuple[float, float, float, float]:
    xs = [pt[0] for pt in path]
    ys = [pt[1] for pt in path]
    return min(xs), min(ys), max(xs), max(ys)


def _strictly_contains(
    outer: tuple[float, float, float, float], inner: tuple[float, float, float, float]
) -> bool:
    eps = 0.05
    return (
        outer[0] < inner[0] - eps
        and outer[1] < inner[1] - eps
        and outer[2] > inner[2] + eps
        and outer[3] > inner[3] + eps
    )


def optimize_cut_order(paths: list[Polyline]) -> list[Polyline]:
    """Deduplicate, order inner contours before outer contours, and minimize pen-up travel."""
    cleaned = deduplicate_paths(paths)
    if len(cleaned) <= 1:
        return cleaned

    bboxes = [_bbox_of(p) for p in cleaned]
    # Nesting depth = how many other paths' bounding boxes strictly enclose this path.
    # Deeper (inner) paths must be cut FIRST so material stays anchored by outer contours.
    depths: list[int] = []
    for i, bb_i in enumerate(bboxes):
        depth = 0
        for j, bb_j in enumerate(bboxes):
            if i != j and _strictly_contains(bb_j, bb_i):
                depth += 1
        depths.append(depth)

    ordered: list[Polyline] = []
    cursor: Point = (0.0, 0.0)

    for target_depth in sorted(set(depths), reverse=True):
        remaining = [cleaned[i] for i, d in enumerate(depths) if d == target_depth]
        while remaining:
            best_idx = 0
            best_rev = False
            best_dist = float("inf")
            for idx, poly in enumerate(remaining):
                d_start = _dist(cursor, poly[0])
                if d_start < best_dist:
                    best_dist = d_start
                    best_idx = idx
                    best_rev = False
                d_end = _dist(cursor, poly[-1])
                if d_end < best_dist:
                    best_dist = d_end
                    best_idx = idx
                    best_rev = True
            chosen = remaining.pop(best_idx)
            if best_rev:
                chosen = list(reversed(chosen))
            ordered.append(chosen)
            cursor = chosen[-1]

    return ordered


def measure_paths(paths: list[Polyline]) -> tuple[int, int, float, float]:
    """Return (path_count, point_count, cut_length_mm, travel_length_mm)."""
    path_count = len(paths)
    point_count = sum(len(p) for p in paths)
    cut_len = 0.0
    travel_len = 0.0
    cursor: Point = (0.0, 0.0)
    for p in paths:
        if len(p) < 2:
            continue
        travel_len += _dist(cursor, p[0])
        for a, b in zip(p, p[1:]):
            cut_len += _dist(a, b)
        cursor = p[-1]
    return path_count, point_count, round(cut_len, 2), round(travel_len, 2)


def generate_test_cut_paths(
    size_mm: float = 15.0, origin_x_mm: float = 10.0, origin_y_mm: float = 10.0
) -> list[Polyline]:
    """Classic vinyl calibration test cut: triangle inside a square (inner cut first)."""
    pad = size_mm * 0.2
    x0, y0 = origin_x_mm, origin_y_mm
    x1, y1 = x0 + size_mm, y0 + size_mm

    # Inner triangle (tests acute corners and drag-knife swivel)
    tri: Polyline = [
        (x0 + size_mm * 0.5, y0 + pad),
        (x1 - pad, y1 - pad),
        (x0 + pad, y1 - pad),
        (x0 + size_mm * 0.5, y0 + pad),
    ]
    # Outer square (tests 90-degree corners & clean weeding separation)
    sq: Polyline = [
        (x0, y0),
        (x1, y0),
        (x1, y1),
        (x0, y1),
        (x0, y0),
    ]
    return [tri, sq]
