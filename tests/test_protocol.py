"""Tests for Cameo 5 Alpha GPGL protocol encoding & decoding."""

from headless_cutter.driver.protocol import (
    CAMEO_5_ALPHA,
    CMD_ETX,
    build_end_commands,
    build_mat_and_boundary_commands,
    build_path_commands,
    build_tool_setup_commands,
    build_trace_bounds_commands,
    decode_status_response,
    decode_tool_setup,
    delimit_commands,
    mm_to_su,
    regmark_quad_cmd,
    split_safe_chunks,
)
from headless_cutter.models import BoundingBox, CutSettings, EndPosition, MachineState, MatType


def test_cameo5alpha_constants_and_units():
    assert CAMEO_5_ALPHA.vendor_id == 0x3844
    assert CAMEO_5_ALPHA.product_id == 0x0001
    assert CAMEO_5_ALPHA.max_pressure == 40
    assert CAMEO_5_ALPHA.quad_regmarks is True
    assert mm_to_su(10.0) == 200
    assert mm_to_su(0.05) == 1


def test_decode_status_and_tools():
    assert decode_status_response(b"0\x03") == MachineState.READY
    assert decode_status_response(b"1\x03") == MachineState.MOVING
    assert decode_status_response(b"2\x03") == MachineState.UNLOADED

    tools = decode_tool_setup("2,0")
    assert len(tools) == 2
    assert tools[0].slot == 1 and tools[0].tool_name == "autoblade"
    assert tools[1].slot == 2 and tools[1].tool_name == "empty"


def test_tool_setup_autoblade_and_high_pressure():
    settings = CutSettings(
        toolholder=1,
        pen=False,
        autoblade=True,
        depth=3,
        pressure=38,  # Above legacy 33, valid on Cameo 5 Alpha (max 40)
        speed=7,
        blade_diameter_mm=0.9,
        sharpen_corners=True,
        sharpen_corners_start_mm=0.1,
        sharpen_corners_end_mm=0.1,
    )
    cmds = build_tool_setup_commands(settings, CAMEO_5_ALPHA, detected_tool_code=2)
    assert cmds[0] == "J1"
    assert cmds.count("FX38,1") == 2
    assert "!7,1" in cmds
    assert "TJ0" in cmds and "TJ3" in cmds
    assert "FE1,1" in cmds
    assert "FC18,1,1" in cmds
    assert "TF3,1" in cmds


def test_tool_setup_pen_mode_disables_autoblade_and_offset():
    settings = CutSettings(
        toolholder=1,
        pen=True,
        autoblade=True,
        depth=5,
        pressure=18,
        speed=20,
        blade_diameter_mm=0.9,
        sharpen_corners=True,
    )
    cmds = build_tool_setup_commands(settings, CAMEO_5_ALPHA, detected_tool_code=7)
    assert "FE0,1" in cmds
    assert "FF0,0,1" in cmds
    assert "FC0,1,1" in cmds
    assert not any(c.startswith("TF") for c in cmds)


def test_mat_boundary_and_path_axes_swap():
    settings = CutSettings(cutting_mat=MatType.CAMEO_12X12, offset_x_mm=10.0, offset_y_mm=20.0)
    mat_cmds = build_mat_and_boundary_commands(settings, CAMEO_5_ALPHA)
    assert mat_cmds == ["TG1", "FN0", "TB50,0", "\\0,0", "Z6096,6096"]

    # Cameo GPGL puts Y first, X second: point (x=5, y=2) + offset (10, 20) -> y=22 (440 SU), x=15 (300 SU)
    path_cmds = build_path_commands([[(5.0, 2.0), (15.0, 2.0)]], settings, CAMEO_5_ALPHA)
    assert path_cmds == ["M440,300", "D440,500"]


def test_trace_bounds_is_strictly_blade_up():
    settings = CutSettings(cutting_mat=MatType.CAMEO_12X12, offset_x_mm=5.0, offset_y_mm=5.0)
    bbox = BoundingBox(min_x=10.0, min_y=10.0, max_x=50.0, max_y=30.0)
    cmds = build_trace_bounds_commands(bbox, settings, CAMEO_5_ALPHA, passes=2)
    assert len(cmds) == 10
    assert all(c.startswith("M") for c in cmds)
    assert not any(c.startswith("D") for c in cmds)


def test_safe_chunk_splitting_preserves_etx_boundaries():
    cmds = [f"D{i * 20},{i * 20}" for i in range(250)]
    raw = delimit_commands(cmds)
    chunks = split_safe_chunks(raw, max_chunk_size=1024)
    assert len(chunks) > 1
    assert all(len(c) <= 1024 for c in chunks)
    assert all(c.endswith(CMD_ETX) for c in chunks)
    assert b"".join(chunks) == raw


def test_quad_regmarks_and_end_commands():
    assert regmark_quad_cmd(230.0, 180.0, 10.0, 5.0) == "TB124,4600,3600,200,100"
    end_start = build_end_commands(CutSettings(end_position=EndPosition.START))
    assert end_start == ["L0", "\\0,0", "M0,0", "J0", "FN0", "TB50,0"]
    end_below = build_end_commands(
        CutSettings(end_position=EndPosition.BELOW, end_paper_offset_mm=10.0), max_y_mm=50.0
    )
    assert end_below == ["M1200,0", "SO0"]
