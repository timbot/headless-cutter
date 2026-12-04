"""FastAPI application and single-worker job queue for cutterd."""

from __future__ import annotations

import logging
import os
import queue
import threading
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException

from .. import __version__
from ..cam.pipeline import PreparedJob, prepare_job
from ..driver.controller import CameoController
from ..driver.protocol import CAMEO_5_ALPHA
from ..driver.transport import MockTransport, PyUSBTransport
from ..models import (
    DeviceStatus,
    FeedRequest,
    JobRecord,
    JobStatus,
    JobSubmission,
    MaterialProfile,
    PreflightResult,
    TraceBoundsRequest,
)
from ..profiles import load_profiles, resolve_settings

logger = logging.getLogger(__name__)


@dataclass
class _StoredJob:
    record: JobRecord
    prepared: PreparedJob
    cancel_event: threading.Event


class JobManager:
    """Thread-safe job queue ensuring serialized USB execution."""

    def __init__(self, controller: CameoController) -> None:
        self.controller = controller
        self._lock = threading.RLock()
        self._jobs: dict[str, _StoredJob] = {}
        self._order: list[str] = []
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._active_job_id: str | None = None
        self._stop_event = threading.Event()
        self._worker = threading.Thread(target=self._run_loop, name="cutterd-worker", daemon=True)

    @property
    def active_job_id(self) -> str | None:
        with self._lock:
            return self._active_job_id

    def start(self) -> None:
        if not self._worker.is_alive():
            self._worker.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put(None)
        if self._worker.is_alive():
            self._worker.join(timeout=2.0)

    def create(self, submission: JobSubmission, prepared: PreparedJob) -> JobRecord:
        job_id = uuid.uuid4().hex[:12]
        initial_status = (
            JobStatus.QUEUED
            if (submission.dry_run or not submission.require_confirm)
            else JobStatus.PENDING_CONFIRMATION
        )
        record = JobRecord(
            id=job_id,
            name=submission.name,
            status=initial_status,
            dry_run=submission.dry_run,
            profile=submission.profile,
            settings=prepared.settings,
            preflight=prepared.preflight,
        )
        stored = _StoredJob(record=record, prepared=prepared, cancel_event=threading.Event())
        with self._lock:
            self._jobs[job_id] = stored
            self._order.append(job_id)
            if initial_status == JobStatus.QUEUED:
                self._queue.put(job_id)
        return record

    def list_jobs(self) -> list[JobRecord]:
        with self._lock:
            return [self._jobs[jid].record.model_copy(deep=True) for jid in reversed(self._order)]

    def get(self, job_id: str) -> JobRecord:
        with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None:
                raise KeyError(job_id)
            return stored.record.model_copy(deep=True)

    def confirm(self, job_id: str) -> JobRecord:
        with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None:
                raise KeyError(job_id)
            if stored.record.status != JobStatus.PENDING_CONFIRMATION:
                raise ValueError(
                    f"Job '{job_id}' cannot be confirmed in state '{stored.record.status.value}'"
                )
            stored.record.status = JobStatus.QUEUED
            self._queue.put(job_id)
            return stored.record.model_copy(deep=True)

    def cancel(self, job_id: str) -> JobRecord:
        with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None:
                raise KeyError(job_id)
            if stored.record.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
                return stored.record.model_copy(deep=True)
            stored.cancel_event.set()
            if stored.record.status in (JobStatus.PENDING_CONFIRMATION, JobStatus.QUEUED):
                stored.record.status = JobStatus.CANCELLED
                stored.record.finished_at = datetime.now(timezone.utc)
            return stored.record.model_copy(deep=True)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            job_id = self._queue.get()
            if job_id is None:
                break
            with self._lock:
                stored = self._jobs.get(job_id)
                if stored is None or stored.cancel_event.is_set():
                    continue
                if stored.record.status != JobStatus.QUEUED:
                    continue
                stored.record.status = JobStatus.RUNNING
                stored.record.started_at = datetime.now(timezone.utc)
                self._active_job_id = job_id

            try:
                byte_count = self.controller.execute_paths(
                    paths_mm=stored.prepared.paths_mm,
                    settings=stored.prepared.settings,
                    dry_run=stored.record.dry_run,
                    cancel_check=stored.cancel_event.is_set,
                )
                with self._lock:
                    stored.record.gpgl_byte_count = byte_count
                    stored.record.status = JobStatus.COMPLETED
                    stored.record.finished_at = datetime.now(timezone.utc)
            except InterruptedError:
                with self._lock:
                    stored.record.status = JobStatus.CANCELLED
                    stored.record.error = "Cancelled by user"
                    stored.record.finished_at = datetime.now(timezone.utc)
            except Exception as exc:
                logger.exception("Job %s failed", job_id)
                with self._lock:
                    stored.record.status = JobStatus.FAILED
                    stored.record.error = str(exc)
                    stored.record.finished_at = datetime.now(timezone.utc)
            finally:
                with self._lock:
                    self._active_job_id = None


def create_app(
    controller: CameoController | None = None,
    profiles_file: Path | None = None,
) -> FastAPI:
    """Construct the cutterd FastAPI application."""
    if controller is None:
        backend = os.environ.get("CUTTER_BACKEND", "usb").strip().lower()
        transport = MockTransport() if backend == "mock" else PyUSBTransport()
        controller = CameoController(transport=transport)

    if profiles_file is None:
        env_profiles = os.environ.get("CUTTER_PROFILES_FILE")
        if env_profiles:
            profiles_file = Path(env_profiles)

    manager = JobManager(controller)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        manager.start()
        try:
            yield
        finally:
            manager.stop()
            controller.transport.close()

    app = FastAPI(
        title="headless-cutter (cutterd)",
        version=__version__,
        description="Networked headless GPGL daemon for the Silhouette Cameo 5 Alpha",
        lifespan=lifespan,
    )
    app.state.controller = controller
    app.state.jobs = manager

    @app.get("/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "version": __version__,
            "backend": controller.transport.backend_name,
        }

    @app.get("/status", response_model=DeviceStatus)
    def status() -> DeviceStatus:
        return controller.get_status(active_job_id=manager.active_job_id)

    @app.get("/profiles", response_model=list[MaterialProfile])
    def profiles() -> list[MaterialProfile]:
        return list(load_profiles(profiles_file).values())

    @app.post("/jobs/preflight", response_model=PreflightResult)
    def preflight(submission: JobSubmission) -> PreflightResult:
        try:
            prepared = prepare_job(submission, hardware=CAMEO_5_ALPHA, profiles_file=profiles_file)
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return prepared.preflight

    @app.post("/jobs", response_model=JobRecord, status_code=201)
    def submit_job(submission: JobSubmission) -> JobRecord:
        try:
            prepared = prepare_job(submission, hardware=CAMEO_5_ALPHA, profiles_file=profiles_file)
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not prepared.preflight.valid:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "Job failed preflight safety validation",
                    "errors": prepared.preflight.errors,
                    "warnings": prepared.preflight.warnings,
                },
            )
        return manager.create(submission, prepared)

    @app.get("/jobs", response_model=list[JobRecord])
    def list_jobs() -> list[JobRecord]:
        return manager.list_jobs()

    @app.get("/jobs/{job_id}", response_model=JobRecord)
    def get_job(job_id: str) -> JobRecord:
        try:
            return manager.get(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found") from exc

    @app.post("/jobs/{job_id}/confirm", response_model=JobRecord)
    def confirm_job(job_id: str) -> JobRecord:
        try:
            return manager.confirm(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/jobs/{job_id}/cancel", response_model=JobRecord)
    def cancel_job(job_id: str) -> JobRecord:
        try:
            return manager.cancel(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found") from exc

    @app.post("/machine/trace-bounds")
    def trace_bounds(req: TraceBoundsRequest) -> dict[str, object]:
        if manager.active_job_id is not None:
            raise HTTPException(status_code=409, detail="Cannot trace while a job is running")

        if req.bbox is not None:
            bbox = req.bbox
            try:
                settings = resolve_settings(req.profile, req.settings, custom_file=profiles_file)
            except KeyError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        elif req.svg is not None or req.paths_mm is not None:
            sub = JobSubmission(
                name="trace-bounds",
                svg=req.svg,
                paths_mm=req.paths_mm,
                profile=req.profile,
                settings=req.settings,
                align_origin=req.align_origin,
            )
            try:
                prepared = prepare_job(sub, hardware=CAMEO_5_ALPHA, profiles_file=profiles_file)
            except KeyError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not prepared.preflight.valid or prepared.preflight.bbox is None:
                raise HTTPException(status_code=422, detail=prepared.preflight.errors)
            bbox = prepared.preflight.bbox
            settings = prepared.settings
        else:
            raise HTTPException(
                status_code=400,
                detail="Provide 'bbox', 'svg', or 'paths_mm' for trace-bounds.",
            )

        try:
            byte_count = controller.trace_bounds(bbox=bbox, settings=settings, passes=req.passes)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        return {
            "status": "traced",
            "bbox": bbox.model_dump(),
            "passes": req.passes,
            "gpgl_bytes": byte_count,
        }

    @app.post("/machine/home")
    def home() -> dict[str, str]:
        if manager.active_job_id is not None:
            raise HTTPException(status_code=409, detail="Cannot home while a job is running")
        try:
            controller.home()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"status": "homed"}

    @app.post("/machine/feed")
    def feed(req: FeedRequest) -> dict[str, object]:
        if manager.active_job_id is not None:
            raise HTTPException(status_code=409, detail="Cannot feed while a job is running")
        try:
            controller.feed(req.feed_mm)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"status": "fed", "feed_mm": req.feed_mm}

    return app
