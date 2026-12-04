"""Pure-Python SVG ingestion, CAM optimization, test-cut generation, and preview rendering."""

from .optimize import (
    add_weeding_box,
    align_to_origin,
    compute_bbox,
    generate_test_cut_paths,
    measure_paths,
    mirror_paths_x,
    optimize_cut_order,
)
from .pipeline import PreparedJob, prepare_job
from .preview import render_preview_svg
from .svg_parser import ParsedSVG, parse_svg_to_mm

__all__ = [
    "ParsedSVG",
    "PreparedJob",
    "add_weeding_box",
    "align_to_origin",
    "compute_bbox",
    "generate_test_cut_paths",
    "measure_paths",
    "mirror_paths_x",
    "optimize_cut_order",
    "parse_svg_to_mm",
    "prepare_job",
    "render_preview_svg",
]
