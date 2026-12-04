"""Tests for SVG parsing, CAM optimization, bounds checks, and preview rendering."""

from headless_cutter.cam.optimize import (
    add_weeding_box,
    compute_bbox,
    generate_test_cut_paths,
    mirror_paths_x,
    optimize_cut_order,
)
from headless_cutter.cam.pipeline import prepare_job
from headless_cutter.cam.svg_parser import parse_svg_to_mm
from headless_cutter.models import CutSettings, JobSubmission, MatType

SAMPLE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">
  <rect x="10" y="10" width="40" height="40" fill="none" stroke="black" />
  <rect x="20" y="20" width="20" height="20" fill="none" stroke="black" />
</svg>"""


def test_parse_svg_mm_units_and_inner_first_ordering():
    parsed = parse_svg_to_mm(SAMPLE_SVG)
    assert len(parsed.paths_mm) == 2
    assert parsed.warnings == []

    ordered = optimize_cut_order(parsed.paths_mm)
    # Inner 20x20 square (min_x=20) must come BEFORE outer 40x40 square (min_x=10)
    bb_first = compute_bbox([ordered[0]])
    bb_second = compute_bbox([ordered[1]])
    assert bb_first is not None and bb_second is not None
    assert abs(bb_first.width_mm - 20.0) < 0.2
    assert abs(bb_second.width_mm - 40.0) < 0.2


def test_svg_text_and_image_warnings():
    svg = """<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="50mm" viewBox="0 0 50 50">
      <rect x="5" y="5" width="20" height="20" />
      <text x="10" y="20">Hello</text>
    </svg>"""
    parsed = parse_svg_to_mm(svg)
    assert any("<text>" in w for w in parsed.warnings)


def test_weeding_box_and_mirror():
    paths = [[(10.0, 10.0), (30.0, 10.0), (30.0, 20.0)]]
    mirrored = mirror_paths_x(paths)
    assert mirrored[0][0] == (30.0, 10.0)
    assert mirrored[0][1] == (10.0, 10.0)

    with_box = add_weeding_box(paths, margin_mm=5.0)
    assert len(with_box) == 2
    bb = compute_bbox(with_box)
    assert bb is not None
    assert bb.min_x == 5.0 and bb.min_y == 5.0
    assert bb.max_x == 35.0 and bb.max_y == 25.0


def test_preflight_valid_and_out_of_bounds():
    ok = prepare_job(
        JobSubmission(
            name="decal",
            svg=SAMPLE_SVG,
            profile="vinyl-kiss-cut",
            settings=CutSettings(weeding_box=True, weeding_box_margin_mm=5.0),
        )
    )
    assert ok.preflight.valid is True
    assert ok.preflight.gpgl_bytes > 0
    assert "<svg" in ok.preflight.preview_svg
    assert ok.preflight.path_count == 3  # inner rect + outer rect + weeding box

    too_big = prepare_job(
        JobSubmission(
            name="too-big",
            svg=SAMPLE_SVG,
            profile="vinyl-kiss-cut",
            settings=CutSettings(cutting_mat=MatType.CAMEO_12X12, offset_x_mm=280.0),
        )
    )
    assert too_big.preflight.valid is False
    assert any("exceeds workspace width" in e for e in too_big.preflight.errors)


def test_generate_test_cut_paths():
    paths = generate_test_cut_paths(size_mm=15.0, origin_x_mm=10.0, origin_y_mm=10.0)
    assert len(paths) == 2
    bb = compute_bbox(paths)
    assert bb is not None
    assert bb.min_x == 10.0 and bb.max_x == 25.0
    assert bb.min_y == 10.0 and bb.max_y == 25.0
