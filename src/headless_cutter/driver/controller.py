"""High-level thread-safe Cameo 5 Alpha controller."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from ..models import BoundingBox, CutSettings, DeviceStatus, MachineState, ToolSlotInfo
from .protocol import (
    CAMEO_5_ALPHA,
    CMD_ENQ,
    CMD_EOT,
    CMD_ESC,
    CMD_ETX,
    CMD_NAK,
    QUERY_CARRIAGE_CALIBRATION,
    QUERY_FIRMWARE_VERSION,
    QUERY_OPTICS_CALIBRATION,
    build_end_commands,
    build_mat_and_boundary_commands,
    build_path_commands,
    build_tool_setup_commands,
    build_trace_bounds_commands,
    decode_status_response,
    decode_tool_setup,
    delimit_commands,
    move_mm_cmd,
    split_safe_chunks,
    upper_left_cmd,
)
from .transport import (
    DeviceIdentity,
    DeviceNotFoundError,
    MockTransport,
    PyUSBTransport,
    Transport,
    TransportError,
    USBPermissionError,
)

logger = logging.getLogger(__name__)


class CameoController:
    """Thread-safe controller owning a single Silhouette Cameo transport."""

    def __init__(self, transport: Transport | None = None) -> None:
        self.transport: Transport = transport or PyUSBTransport()
        self._lock = threading.RLock()
        self._identity: DeviceIdentity | None = None
        self._firmware_cache: str | None = None

    def _ensure_connected(self) -> DeviceIdentity:
        if not self.transport.is_connected() or self._identity is None:
            self._identity = self.transport.connect()
        return self._identity

    def _drain_rx(self) -> None:
        """Best-effort non-blocking drain of any stale inbound bytes."""
        try:
            stale = self.transport.read_bytes(64, timeout_ms=10)
            if stale:
                logger.debug("Drained stale RX bytes: %r", stale)
        except Exception:
            pass

    def _send_raw(self, payload: bytes, timeout_ms: int = 10000) -> None:
        self._drain_rx()
        written = 0
        while written < len(payload):
            chunk = payload[written : written + 4096]
            n = self.transport.write_bytes(chunk, timeout_ms=timeout_ms)
            if n <= 0:
                raise TransportError(f"Short write: {n} bytes")
            written += n

    def _send_commands(self, cmds: str | list[str]) -> bytes:
        payload = delimit_commands(cmds)
        if payload:
            self._send_raw(payload)
        return payload

    def _query_command(self, cmd: str | bytes, rx_timeout_ms: int = 2000) -> str | None:
        payload = delimit_commands(cmd)
        self._send_raw(payload)
        try:
            resp = self.transport.read_bytes(64, timeout_ms=rx_timeout_ms)
            if resp and resp[-1:] == CMD_ETX:
                return resp[:-1].decode("ascii", errors="replace").strip()
        except TimeoutError:
            return None
        return None

    def query_state(self) -> MachineState:
        """Read-only status query (ESC + ENQ). Does not move motors."""
        with self._lock:
            self._ensure_connected()
            self._send_raw(CMD_ESC + CMD_ENQ)
            resp = self.transport.read_bytes(64, timeout_ms=5000)
            return decode_status_response(resp)

    def query_firmware(self) -> str | None:
        """Read-only firmware version query (FG). Does not move motors."""
        with self._lock:
            self._ensure_connected()
            fw = self._query_command(QUERY_FIRMWARE_VERSION, rx_timeout_ms=3000)
            if fw:
                self._firmware_cache = fw
            return fw

    def query_tools(self) -> list[ToolSlotInfo]:
        """Read-only tool holder query (ESC + NAK). Does not move motors."""
        with self._lock:
            self._ensure_connected()
            self._send_raw(CMD_ESC + CMD_NAK)
            try:
                resp = self.transport.read_bytes(64, timeout_ms=1500)
                if resp and resp[-1:] == CMD_ETX:
                    text = resp[:-1].decode("ascii", errors="replace").strip()
                    return decode_tool_setup(text)
            except TimeoutError:
                return []
            return []

    def get_status(self, active_job_id: str | None = None) -> DeviceStatus:
        """Non-destructive status probe suitable for GET /status."""
        backend = "mock" if isinstance(self.transport, MockTransport) else "usb"
        with self._lock:
            try:
                identity = self._ensure_connected()
                state = self.query_state()
                fw = self.query_firmware() or self._firmware_cache
                tools = self.query_tools()
                hw = identity.hardware
                return DeviceStatus(
                    backend=backend,
                    connected=True,
                    state=state,
                    hardware_name=hw.name,
                    vendor_id=f"0x{identity.vendor_id:04x}",
                    product_id=f"0x{identity.product_id:04x}",
                    serial_number=identity.serial_number,
                    firmware_version=fw,
                    tools=tools,
                    max_width_mm=hw.width_mm,
                    max_length_mm=hw.length_mm,
                    max_pressure=hw.max_pressure,
                    quad_regmarks=hw.quad_regmarks,
                    active_job_id=active_job_id,
                )
            except USBPermissionError as exc:
                return DeviceStatus(
                    backend=backend,
                    connected=False,
                    state=MachineState.PERMISSION_DENIED,
                    active_job_id=active_job_id,
                    error=str(exc),
                )
            except DeviceNotFoundError as exc:
                return DeviceStatus(
                    backend=backend,
                    connected=False,
                    state=MachineState.DISCONNECTED,
                    active_job_id=active_job_id,
                    error=str(exc),
                )
            except Exception as exc:
                logger.warning("Device status probe failed: %s", exc)
                self.transport.close()
                self._identity = None
                return DeviceStatus(
                    backend=backend,
                    connected=False,
                    state=MachineState.ERROR,
                    active_job_id=active_job_id,
                    error=str(exc),
                )

    def wait_for_ready(
        self,
        timeout_s: float = 120.0,
        poll_interval_s: float = 0.05,
        cancel_check: Callable[[], bool] | None = None,
    ) -> MachineState:
        deadline = time.monotonic() + timeout_s
        while True:
            if cancel_check and cancel_check():
                raise InterruptedError("Job cancelled while waiting for machine ready")
            state = self.query_state()
            if state == MachineState.READY:
                return state
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out after {timeout_s:.1f}s waiting for ready (last state={state.value})"
                )
            time.sleep(poll_interval_s)

    def _initialize_for_motion(self) -> DeviceIdentity:
        """Send ESC+EOT init sequence and read device calibration replies."""
        identity = self._ensure_connected()
        self._send_raw(CMD_ESC + CMD_EOT)
        self._firmware_cache = self._query_command(QUERY_FIRMWARE_VERSION, rx_timeout_ms=5000)
        # Cameo 3/4/5/5A calibration queries (response logged, non-fatal if omitted)
        optics = self._query_command(QUERY_OPTICS_CALIBRATION, rx_timeout_ms=1000)
        carriage = self._query_command(QUERY_CARRIAGE_CALIBRATION, rx_timeout_ms=1000)
        logger.debug(
            "Initialized %s (fw=%s, TB71=%s, FA=%s)",
            identity.hardware.name,
            self._firmware_cache,
            optics,
            carriage,
        )
        return identity

    def _safe_stream(
        self,
        cmds: list[str],
        cancel_check: Callable[[], bool] | None = None,
    ) -> int:
        payload = delimit_commands(cmds)
        chunks = split_safe_chunks(payload)
        sent = 0
        for chunk in chunks:
            if cancel_check and cancel_check():
                raise InterruptedError("Job cancelled during streaming")
            self._send_raw(chunk)
            sent += len(chunk)
            self.wait_for_ready(timeout_s=120.0, poll_interval_s=0.05, cancel_check=cancel_check)
        return sent

    def compile_job_gpgl(
        self,
        paths_mm: list[list[tuple[float, float]]],
        settings: CutSettings,
        detected_tool_code: int | None = None,
    ) -> tuple[bytes, int]:
        """Compile full GPGL command stream (excluding interactive queries) for dry-run / byte count."""
        hw = self._identity.hardware if self._identity else CAMEO_5_ALPHA
        mat_cmds = build_mat_and_boundary_commands(settings, hw)
        tool_cmds = build_tool_setup_commands(settings, hw, detected_tool_code=detected_tool_code)
        path_cmds = build_path_commands(paths_mm, settings, hw)
        max_y = max((pt[1] for p in paths_mm for pt in p), default=0.0)
        end_cmds = build_end_commands(settings, max_y_mm=max_y)
        full = delimit_commands(mat_cmds + tool_cmds + path_cmds + end_cmds)
        return full, len(full)

    def execute_paths(
        self,
        paths_mm: list[list[tuple[float, float]]],
        settings: CutSettings,
        dry_run: bool = False,
        cancel_check: Callable[[], bool] | None = None,
    ) -> int:
        """Execute a complete cut/plot job on the connected Cameo 5 Alpha."""
        if dry_run:
            _, byte_count = self.compile_job_gpgl(paths_mm, settings)
            return byte_count

        with self._lock:
            identity = self._initialize_for_motion()
            hw = identity.hardware
            state = self.query_state()
            if state == MachineState.UNLOADED:
                raise RuntimeError("Cutter reports 'unloaded' — load mat/media before cutting.")
            if state != MachineState.READY:
                self.wait_for_ready(timeout_s=30.0, poll_interval_s=0.2, cancel_check=cancel_check)

            total_bytes = 0
            # 1. Mat and boundary
            total_bytes += len(self._send_commands(build_mat_and_boundary_commands(settings, hw)))

            # 2. Query installed tools to guard AutoBlade TF command
            tools = self.query_tools()
            detected_code: int | None = None
            for slot in tools:
                if slot.slot == settings.toolholder:
                    detected_code = slot.raw_code
                    break

            # 3. Tool setup (speed, force, offset, sharpen corners, AutoBlade depth)
            total_bytes += len(
                self._send_commands(
                    build_tool_setup_commands(settings, hw, detected_tool_code=detected_code)
                )
            )

            # 4. Stream path commands in safe chunks
            path_cmds = build_path_commands(paths_mm, settings, hw)
            total_bytes += self._safe_stream(path_cmds, cancel_check=cancel_check)

            # 5. Park / return media
            max_y = max((pt[1] for p in paths_mm for pt in p), default=0.0)
            end_cmds = build_end_commands(settings, max_y_mm=max_y)
            total_bytes += len(self._send_commands(end_cmds))
            self.wait_for_ready(timeout_s=30.0, poll_interval_s=0.1, cancel_check=cancel_check)
            return total_bytes

    def trace_bounds(
        self,
        bbox: BoundingBox,
        settings: CutSettings,
        passes: int = 1,
    ) -> int:
        """Air-trace the job bounding box with blade strictly UP (M commands only)."""
        with self._lock:
            identity = self._initialize_for_motion()
            hw = identity.hardware
            state = self.query_state()
            if state == MachineState.UNLOADED:
                raise RuntimeError("Cutter reports 'unloaded' — load mat/media before tracing.")
            if state != MachineState.READY:
                self.wait_for_ready(timeout_s=30.0, poll_interval_s=0.2)

            total_bytes = 0
            total_bytes += len(self._send_commands(build_mat_and_boundary_commands(settings, hw)))
            # Use gentle speed for visual tracing; never set AutoBlade depth or drop tool
            total_bytes += len(self._send_commands([f"J{settings.toolholder}", f"!8,{settings.toolholder}"]))
            trace_cmds = build_trace_bounds_commands(bbox, settings, hw, passes=passes)
            total_bytes += self._safe_stream(trace_cmds)
            total_bytes += len(
                self._send_commands(
                    ["L0", upper_left_cmd(0, 0), move_mm_cmd(0.0, 0.0), "J0", "FN0", "TB50,0"]
                )
            )
            self.wait_for_ready(timeout_s=30.0, poll_interval_s=0.1)
            return total_bytes

    def home(self) -> None:
        """Return carriage to top-left origin with tool lifted."""
        with self._lock:
            self._ensure_connected()
            self._send_commands(
                ["L0", upper_left_cmd(0, 0), move_mm_cmd(0.0, 0.0), "J0", "FN0", "TB50,0"]
            )
            self.wait_for_ready(timeout_s=30.0, poll_interval_s=0.1)

    def feed(self, feed_mm: float) -> None:
        """Advance or retract loaded media and set new origin."""
        with self._lock:
            self._ensure_connected()
            self.wait_for_ready(timeout_s=30.0, poll_interval_s=0.1)
            self._send_commands([move_mm_cmd(feed_mm, 0.0), "SO0", "FN0"])
            self.wait_for_ready(timeout_s=30.0, poll_interval_s=0.1)
