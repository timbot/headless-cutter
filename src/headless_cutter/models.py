"""Shared Pydantic models for cutterd API, CAM pipeline, and CLI."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class MachineState(str, Enum):
    READY = "ready"
    MOVING = "moving"
    UNLOADED = "unloaded"
    DISCONNECTED = "disconnected"
    PERMISSION_DENIED = "permission_denied"
    ERROR = "error"


class MatType(str, Enum):
    NO_MAT = "no_mat"
    CAMEO_12X12 = "cameo_12x12"
    CAMEO_12X24 = "cameo_12x24"
    PORTRAIT_8X12 = "portrait_8x12"
    CAMEO_PLUS_15X15 = "cameo_plus_15x15"


class EndPosition(str, Enum):
    START = "start"
    BELOW = "below"


class JobStatus(str, Enum):
    PENDING_CONFIRMATION = "pending_confirmation"
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class BoundingBox(BaseModel):
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @property
    def width_mm(self) -> float:
        return max(0.0, self.max_x - self.min_x)

    @property
    def height_mm(self) -> float:
        return max(0.0, self.max_y - self.min_y)


class CutSettings(BaseModel):
    """Hardware cut/plot parameters for Cameo 5 Alpha."""

    toolholder: int = Field(default=1, ge=1, le=2)
    pen: bool = Field(default=False)
    autoblade: bool = Field(default=True)
    depth: int | None = Field(default=1, ge=0, le=10)
    pressure: int = Field(default=10, ge=1, le=40)
    speed: int = Field(default=5, ge=1, le=30)
    passes: int = Field(default=1, ge=1, le=5)
    blade_diameter_mm: float = Field(default=0.9, ge=0.0, le=2.5)
    sharpen_corners: bool = Field(default=True)
    sharpen_corners_start_mm: float = Field(default=0.1, ge=0.0, le=1.0)
    sharpen_corners_end_mm: float = Field(default=0.1, ge=0.0, le=1.0)
    cutting_mat: MatType = Field(default=MatType.CAMEO_12X12)
    media_width_mm: float = Field(default=304.8, gt=0.0, le=330.2)
    media_height_mm: float = Field(default=304.8, gt=0.0, le=3000.0)
    offset_x_mm: float = Field(default=0.0, ge=0.0)
    offset_y_mm: float = Field(default=0.0, ge=0.0)
    end_position: EndPosition = Field(default=EndPosition.START)
    end_paper_offset_mm: float = Field(default=0.0, ge=-50.0, le=200.0)
    mirror_x: bool = Field(default=False)
    weeding_box: bool = Field(default=False)
    weeding_box_margin_mm: float = Field(default=5.0, ge=1.0, le=50.0)
    track_enhancing: bool = Field(default=False)


class MaterialProfile(BaseModel):
    """Named material preset with sensible defaults for Cameo 5 Alpha."""

    name: str
    description: str
    settings: CutSettings


class ToolSlotInfo(BaseModel):
    slot: int
    raw_code: int | None = None
    tool_name: str = "unknown"


class DeviceStatus(BaseModel):
    backend: Literal["usb", "mock"]
    connected: bool
    state: MachineState
    hardware_name: str | None = None
    vendor_id: str | None = None
    product_id: str | None = None
    serial_number: str | None = None
    firmware_version: str | None = None
    tools: list[ToolSlotInfo] = Field(default_factory=list)
    max_width_mm: float = 330.2
    max_length_mm: float = 3000.0
    max_pressure: int = 40
    quad_regmarks: bool = True
    active_job_id: str | None = None
    error: str | None = None


class JobSubmission(BaseModel):
    """Request payload for preflight, trace-bounds, or job submission."""

    name: str = Field(default="untitled")
    svg: str | None = None
    paths_mm: list[list[tuple[float, float]]] | None = None
    profile: str | None = None
    settings: CutSettings | None = None
    dry_run: bool = False
    require_confirm: bool = True
    flatten_tolerance_mm: float = Field(default=0.15, ge=0.02, le=2.0)
    optimize_paths: bool = True
    align_origin: bool = False

    @field_validator("paths_mm")
    @classmethod
    def _validate_paths(cls, v: list[list[tuple[float, float]]] | None):
        if v is not None and len(v) == 0:
            raise ValueError("paths_mm must not be empty when provided")
        return v


class PreflightResult(BaseModel):
    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    path_count: int
    point_count: int
    cut_length_mm: float
    travel_length_mm: float
    estimated_seconds: float
    bbox: BoundingBox | None = None
    workspace_width_mm: float
    workspace_height_mm: float
    effective_settings: CutSettings
    gpgl_bytes: int = 0
    preview_svg: str = ""


class JobRecord(BaseModel):
    id: str
    name: str
    status: JobStatus
    dry_run: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    started_at: datetime | None = None
    finished_at: datetime | None = None
    profile: str | None = None
    settings: CutSettings
    preflight: PreflightResult
    error: str | None = None
    gpgl_byte_count: int = 0


class TraceBoundsRequest(BaseModel):
    bbox: BoundingBox | None = None
    svg: str | None = None
    paths_mm: list[list[tuple[float, float]]] | None = None
    profile: str | None = None
    settings: CutSettings | None = None
    passes: int = Field(default=1, ge=1, le=3)
    align_origin: bool = False


class FeedRequest(BaseModel):
    feed_mm: float = Field(..., ge=-300.0, le=500.0)
