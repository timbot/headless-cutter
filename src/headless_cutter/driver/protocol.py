"""GPGL protocol encoder/decoder and hardware definitions for Silhouette Cameo 5 Alpha.

Implements the Silhouette/Graphtec GPGL wire protocol as documented by
fablabnbg/inkscape-silhouette.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..models import BoundingBox, CutSettings, EndPosition, MachineState, MatType, ToolSlotInfo

# USB Vendor & Product IDs
VENDOR_ID_GRAPHTEC = 0x0B4D
VENDOR_ID_SILHOUETTE_5A = 0x3844

PRODUCT_ID_CAMEO5 = 0x1140
PRODUCT_ID_CAMEO5_PLUS = 0x1141
PRODUCT_ID_CAMEO5_ALPHA = 0x0001
PRODUCT_ID_CAMEO5_ALPHA_PLUS = 0x0002

# GPGL control bytes
CMD_ETX = b"\x03"  # End Of Text — terminates GPGL text commands
CMD_ESC = b"\x1b"  # Escape prefix for single-byte status/control queries
CMD_EOT = b"\x04"  # ESC + EOT: Initialize device
CMD_ENQ = b"\x05"  # ESC + ENQ: Query machine status
CMD_NAK = b"\x15"  # ESC + NAK: Query installed tools (Cameo 4 / 5 / 5A)

QUERY_FIRMWARE_VERSION = b"FG"
QUERY_OPTICS_CALIBRATION = b"TB71"
QUERY_CARRIAGE_CALIBRATION = b"FA"

# Status response decoding
STATUS_MAP: dict[bytes, MachineState] = {
    b"0": MachineState.READY,
    b"1": MachineState.MOVING,
    b"2": MachineState.UNLOADED,
}

# Cameo 4/5/5A tool codes returned by ESC+NAK (e.g. "2,0")
TOOL_CODE_NAMES: dict[int, str] = {
    0: "empty",
    1: "ratchet_blade",
    2: "autoblade",
    3: "deep_cut_blade",
    4: "kraft_blade",
    5: "rotary_blade",
    7: "pen",
    255: "error",
}

# Cutting mats: (TG code, height_in, width_in)
MAT_DEFINITIONS: dict[MatType, tuple[str, float | None, float | None]] = {
    MatType.NO_MAT: ("0", None, None),
    MatType.CAMEO_12X12: ("1", 12.0, 12.0),
    MatType.CAMEO_12X24: ("2", 24.0, 12.0),
    MatType.PORTRAIT_8X12: ("3", 12.0, 8.0),
    MatType.CAMEO_PLUS_15X15: ("8", 15.0, 15.0),
}

# Native resolution: 1 mm = 20 Silhouette Units (SU); 1 inch = 508 SU
SU_PER_MM = 20.0
SU_PER_INCH = 508.0
SAFE_CHUNK_BYTES = 1024


@dataclass(frozen=True)
class HardwareSpec:
    vendor_id: int
    product_id: int
    name: str
    width_mm: float
    length_mm: float
    max_pressure: int = 33
    max_speed: int = 30
    max_depth: int = 10
    margin_left_mm: float = 0.0
    margin_top_mm: float = 0.0
    regmark: bool = True
    quad_regmarks: bool = False
    dual_carriage: bool = True


CAMEO_5_ALPHA = HardwareSpec(
    vendor_id=VENDOR_ID_SILHOUETTE_5A,
    product_id=PRODUCT_ID_CAMEO5_ALPHA,
    name="Silhouette_Cameo5_Alpha",
    width_mm=330.2,
    length_mm=3000.0,
    max_pressure=40,
    max_speed=30,
    max_depth=10,
    regmark=True,
    quad_regmarks=True,
    dual_carriage=True,
)

HARDWARE_SPECS: tuple[HardwareSpec, ...] = (
    CAMEO_5_ALPHA,
    HardwareSpec(
        vendor_id=VENDOR_ID_SILHOUETTE_5A,
        product_id=PRODUCT_ID_CAMEO5_ALPHA_PLUS,
        name="Silhouette_Cameo5_Alpha_Plus",
        width_mm=372.0,
        length_mm=3000.0,
        max_pressure=40,
        max_speed=30,
        max_depth=10,
        regmark=True,
        quad_regmarks=True,
        dual_carriage=True,
    ),
    HardwareSpec(
        vendor_id=VENDOR_ID_GRAPHTEC,
        product_id=PRODUCT_ID_CAMEO5,
        name="Silhouette_Cameo5",
        width_mm=330.2,
        length_mm=3000.0,
        max_pressure=33,
        max_speed=30,
        max_depth=10,
        regmark=True,
        quad_regmarks=False,
        dual_carriage=True,
    ),
    HardwareSpec(
        vendor_id=VENDOR_ID_GRAPHTEC,
        product_id=PRODUCT_ID_CAMEO5_PLUS,
        name="Silhouette_Cameo5_Plus",
        width_mm=372.0,
        length_mm=3000.0,
        max_pressure=33,
        max_speed=30,
        max_depth=10,
        regmark=True,
        quad_regmarks=False,
        dual_carriage=True,
    ),
)


def mm_to_su(mm: float) -> int:
    """Convert millimetres to integer Silhouette Units (20 SU/mm)."""
    return int(round(mm * SU_PER_MM))


def inch_to_su(inches: float) -> int:
    """Convert inches to integer Silhouette Units (508 SU/in)."""
    return int(round(inches * SU_PER_INCH))


def delimit_commands(cmds: str | bytes | list[str | bytes]) -> bytes:
    """Serialize one or more GPGL commands terminated by ETX (0x03)."""
    items = cmds if isinstance(cmds, list) else [cmds]
    parts: list[bytes] = []
    for item in items:
        raw = item.encode("ascii") if isinstance(item, str) else item
        parts.append(raw + CMD_ETX)
    return b"".join(parts)


def split_safe_chunks(payload: bytes, max_chunk_size: int = SAFE_CHUNK_BYTES) -> list[bytes]:
    """Split a GPGL byte stream into chunks <= max_chunk_size ending on ETX boundaries."""
    if not payload:
        return []
    chunks: list[bytes] = []
    offset = 0
    total = len(payload)
    while offset < total:
        end = min(offset + max_chunk_size, total)
        candidate = payload[offset:end]
        last_etx = candidate.rfind(CMD_ETX)
        if last_etx == -1:
            # Single command exceeds max_chunk_size; advance to its ETX
            next_etx = payload.find(CMD_ETX, offset)
            if next_etx == -1:
                chunks.append(payload[offset:])
                break
            chunks.append(payload[offset : next_etx + 1])
            offset = next_etx + 1
        else:
            chunks.append(candidate[: last_etx + 1])
            offset += last_etx + 1
    return chunks


def decode_status_response(raw: bytes) -> MachineState:
    """Decode ESC+ENQ reply bytes (e.g. b'0\\x03')."""
    if not raw or raw[-1:] != CMD_ETX:
        raise ValueError(f"Status response not ETX-terminated: {raw!r}")
    code = raw[:-1].strip()
    return STATUS_MAP.get(code, MachineState.ERROR)


def decode_tool_setup(raw: str | None) -> list[ToolSlotInfo]:
    """Decode ESC+NAK response like '2,0' into per-slot ToolSlotInfo."""
    if not raw:
        return []
    slots: list[ToolSlotInfo] = []
    for idx, token in enumerate(raw.split(","), start=1):
        token = token.strip()
        try:
            code = int(token)
        except ValueError:
            slots.append(ToolSlotInfo(slot=idx, raw_code=None, tool_name=token or "unknown"))
            continue
        slots.append(
            ToolSlotInfo(
                slot=idx,
                raw_code=code,
                tool_name=TOOL_CODE_NAMES.get(code, f"code_{code}"),
            )
        )
    return slots


def workspace_dimensions_mm(settings: CutSettings, hardware: HardwareSpec) -> tuple[float, float]:
    """Return effective (width_mm, height_mm) workspace bounds for the selected mat/media."""
    _, mat_h_in, mat_w_in = MAT_DEFINITIONS[settings.cutting_mat]
    if mat_w_in is not None and mat_h_in is not None:
        return (
            min(mat_w_in * 25.4, hardware.width_mm),
            min(mat_h_in * 25.4, hardware.length_mm),
        )
    return (
        min(settings.media_width_mm, hardware.width_mm),
        min(settings.media_height_mm, hardware.length_mm),
    )


# --- Individual GPGL command builders ---
# Note: Cameo coordinates are (Y, X) where Y runs top-to-bottom (media feed)
# and X runs left-to-right (carriage travel).


def move_mm_cmd(y_mm: float, x_mm: float) -> str:
    return f"M{mm_to_su(y_mm)},{mm_to_su(x_mm)}"


def draw_mm_cmd(y_mm: float, x_mm: float) -> str:
    return f"D{mm_to_su(y_mm)},{mm_to_su(x_mm)}"


def upper_left_cmd(top_su: int, left_su: int) -> str:
    return f"\\{top_su},{left_su}"


def lower_right_cmd(bottom_su: int, right_su: int) -> str:
    return f"Z{bottom_su},{right_su}"


def regmark_quad_cmd(height_mm: float, width_mm: float, top_mm: float, left_mm: float) -> str:
    """Cameo 5 Alpha 4-point registration mark search command (TB124)."""
    return (
        f"TB124,{mm_to_su(height_mm)},{mm_to_su(width_mm)},"
        f"{mm_to_su(top_mm)},{mm_to_su(left_mm)}"
    )


def regmark_tri_cmd(height_mm: float, width_mm: float, top_mm: float, left_mm: float) -> str:
    """Standard 3-point registration mark search command (TB123)."""
    return (
        f"TB123,{mm_to_su(height_mm)},{mm_to_su(width_mm)},"
        f"{mm_to_su(top_mm)},{mm_to_su(left_mm)}"
    )


def build_mat_and_boundary_commands(
    settings: CutSettings, hardware: HardwareSpec
) -> list[str]:
    """Build TG/FN0/TB50/boundary commands matching Cameo 4/5/5A protocol."""
    mat_code, mat_h_in, mat_w_in = MAT_DEFINITIONS[settings.cutting_mat]
    cmds = [f"TG{mat_code}", "FN0", "TB50,0"]
    if mat_h_in is not None and mat_w_in is not None:
        bottom_su = inch_to_su(mat_h_in)
        right_su = inch_to_su(mat_w_in)
    else:
        bottom_su = mm_to_su(min(settings.media_height_mm, hardware.length_mm))
        right_su = mm_to_su(min(settings.media_width_mm, hardware.width_mm))
    cmds.append(upper_left_cmd(0, 0))
    cmds.append(lower_right_cmd(bottom_su, right_su))
    return cmds


def build_tool_setup_commands(
    settings: CutSettings,
    hardware: HardwareSpec,
    detected_tool_code: int | None = None,
) -> list[str]:
    """Build Cameo 4/5/5A tool setup command sequence (J, FX, TJ, !, FC, FE, FF, TF)."""
    th = settings.toolholder
    pressure = max(1, min(settings.pressure, hardware.max_pressure))
    speed = max(1, min(settings.speed, hardware.max_speed))

    cmds: list[str] = [
        f"J{th}",
        f"FX{pressure},{th}",
        "TJ0",
        f"!{speed},{th}",
        f"FC0,{mm_to_su(0.05)},{th}",
        f"FE{1 if (settings.sharpen_corners and not settings.pen) else 0},{th}",
    ]

    if settings.pen:
        cmds.extend([f"FF0,0,{th}", f"FF0,0,{th}"])
    else:
        start_tenth = int((settings.sharpen_corners_start_mm + 0.05) * 10.0)
        end_tenth = int((settings.sharpen_corners_end_mm + 0.05) * 10.0)
        cmds.extend([f"FF{start_tenth},0,{th}", f"FF{start_tenth},{end_tenth},{th}"])

    # Second pass pressure + acceleration 3 + final blade offset
    cmds.append(f"FX{pressure},{th}")
    cmds.append("TJ3")
    if settings.pen:
        cmds.append(f"FC0,{mm_to_su(0.05)},{th}")
    else:
        cmds.append(f"FC{mm_to_su(settings.blade_diameter_mm)},{mm_to_su(0.05)},{th}")

    # AutoBlade tap-depth adjustment (Tool Holder 1 only)
    if (
        not settings.pen
        and settings.autoblade
        and settings.depth is not None
        and th == 1
        and detected_tool_code in (None, 0, 2)
    ):
        depth = max(0, min(settings.depth, hardware.max_depth))
        cmds.append(f"TF{depth},1")

    if settings.track_enhancing:
        cmds.append("FY0")

    return cmds


def build_path_commands(
    paths_mm: list[list[tuple[float, float]]],
    settings: CutSettings,
    hardware: HardwareSpec,
) -> list[str]:
    """Encode 2D polylines in mm into Cameo GPGL M/D commands with hard bounds clipping."""
    max_w, max_h = workspace_dimensions_mm(settings, hardware)
    x_off = hardware.margin_left_mm + settings.offset_x_mm
    y_off = hardware.margin_top_mm + settings.offset_y_mm
    fuzz = 0.05

    def clamp_pt(x: float, y: float) -> tuple[float, float, bool]:
        inside = True
        if x < -fuzz:
            x = 0.0
            inside = False
        elif x > max_w + fuzz:
            x = max_w
            inside = False
        if y < -fuzz:
            y = 0.0
            inside = False
        elif y > max_h + fuzz:
            y = max_h
            inside = False
        return max(0.0, min(x, max_w)), max(0.0, min(y, max_h)), inside

    cmds: list[str] = []
    for _pass_idx in range(settings.passes):
        for path in paths_mm:
            if len(path) < 2:
                continue
            x0, y0, last_inside = clamp_pt(path[0][0] + x_off, path[0][1] + y_off)
            cmds.append(move_mm_cmd(y0, x0))
            for pt in path[1:]:
                x, y, inside = clamp_pt(pt[0] + x_off, pt[1] + y_off)
                if inside and last_inside:
                    cmds.append(draw_mm_cmd(y, x))
                else:
                    cmds.append(move_mm_cmd(y, x))
                last_inside = inside
    return cmds


def build_trace_bounds_commands(
    bbox: BoundingBox,
    settings: CutSettings,
    hardware: HardwareSpec,
    passes: int = 1,
) -> list[str]:
    """Generate strictly blade-UP (M-only) commands tracing a bounding box perimeter."""
    max_w, max_h = workspace_dimensions_mm(settings, hardware)
    x0 = max(0.0, min(bbox.min_x + settings.offset_x_mm, max_w))
    y0 = max(0.0, min(bbox.min_y + settings.offset_y_mm, max_h))
    x1 = max(0.0, min(bbox.max_x + settings.offset_x_mm, max_w))
    y1 = max(0.0, min(bbox.max_y + settings.offset_y_mm, max_h))

    cmds: list[str] = []
    for _ in range(passes):
        cmds.extend(
            [
                move_mm_cmd(y0, x0),
                move_mm_cmd(y0, x1),
                move_mm_cmd(y1, x1),
                move_mm_cmd(y1, x0),
                move_mm_cmd(y0, x0),
            ]
        )
    return cmds


def build_end_commands(
    settings: CutSettings,
    max_y_mm: float = 0.0,
) -> list[str]:
    """Build end-of-job park/advance sequence for Cameo 4/5/5A."""
    if settings.end_position == EndPosition.START:
        return [
            "L0",
            upper_left_cmd(0, 0),
            move_mm_cmd(0.0, 0.0),
            "J0",
            "FN0",
            "TB50,0",
        ]
    target_y = max(0.0, max_y_mm + settings.offset_y_mm + settings.end_paper_offset_mm)
    return [move_mm_cmd(target_y, 0.0), "SO0"]
