"""The job queue and job execution.

Queue = the processing_jobs table. Several workers can run at once:
`SELECT ... FOR UPDATE SKIP LOCKED` hands each queued job to exactly one worker.
A worker that dies leaves its job 'running' with an old heartbeat; the next
claim re-queues it after `job_stale_minutes`.
"""
from __future__ import annotations

import logging
import shutil
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.evidence.store import save_evidence
from app.frames.sampler import sample_frames
from app.modules.base import EventDraft
from app.modules.registry import get_module
from app.persistence.models import Camera, Event, ProcessingError, ProcessingJob, VideoFile

log = logging.getLogger(__name__)

HEARTBEAT_EVERY_S = 10.0
EVENT_BATCH = 200


def now() -> datetime:
    return datetime.now(timezone.utc)


def requeue_stale(s: Session, stale_minutes: int) -> int:
    res = s.execute(
        update(ProcessingJob)
        .where(ProcessingJob.status == "running",
               ProcessingJob.heartbeat_at < now() - timedelta(minutes=stale_minutes))
        .values(status="queued", worker_id=None)
    )
    return res.rowcount or 0


def claim_job(Session_: sessionmaker[Session], worker_id: str, stale_minutes: int) -> uuid.UUID | None:
    """Atomically take the oldest queued job. Returns its id, or None if the queue is empty."""
    with Session_() as s, s.begin():
        n = requeue_stale(s, stale_minutes)
        if n:
            log.warning("re-queued %d stale job(s)", n)
        job = s.execute(
            select(ProcessingJob)
            .where(ProcessingJob.status == "queued",
                   ProcessingJob.attempts < ProcessingJob.max_attempts)
            .order_by(ProcessingJob.queued_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        ).scalar_one_or_none()
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        job.started_at = job.heartbeat_at = now()
        job.worker_id = worker_id
        job.progress = 0.0
        job.last_error = None
        return job.id


def _to_row(draft: EventDraft, job: ProcessingJob, video: VideoFile, camera: Camera,
            evidence_path: str | None) -> Event:
    start = video.started_at + timedelta(seconds=draft.start_offset_s)
    end = video.started_at + timedelta(seconds=draft.end_offset_s) if draft.end_offset_s is not None else None
    return Event(
        organization_id=job.organization_id, job_id=job.id, camera_id=camera.id,
        module=job.module, event_type=draft.event_type, zone=draft.zone,
        started_at=start, ended_at=end, video_offset_s=Decimal(f"{draft.start_offset_s:.2f}"),
        confidence=draft.confidence, payload=draft.payload, evidence_path=evidence_path,
        verification=draft.verification,
    )


def run_job(Session_: sessionmaker[Session], job_id: uuid.UUID, settings: Settings) -> str:
    """Process one claimed job. Returns the final status."""
    with Session_() as s:
        job = s.get(ProcessingJob, job_id)
        if job is None or job.status != "running":
            return "skipped"
        camera = s.get(Camera, job.camera_id)
        video = s.get(VideoFile, job.video_file_id) if job.video_file_id else None
        stage = "setup"
        try:
            if video is None:
                raise ValueError("job has no video file (live RTSP jobs arrive in Milestone 6)")
            module_cls = get_module(job.module)
            zones = list(camera.zones or [])
            cfg = dict((camera.module_config or {}).get(job.module, {}))
            module = module_cls(zones, cfg)
            job.model_version = f"{module_cls.name}@{module_cls.version}"
            job.config_snapshot = {"zones": zones, "module_config": module.config,
                                   "sample_fps": float(camera.sample_fps)}
            # re-running a job replaces its events and evidence
            s.execute(delete(Event).where(Event.job_id == job.id))
            shutil.rmtree(settings.evidence_dir / str(job.id), ignore_errors=True)
            s.commit()

            stage = "processing"
            duration = float(video.duration_s or 0) or None
            pending: list[Event] = []
            n_events = 0
            last_beat = time.monotonic()
            last_offset = 0.0

            def flush() -> None:
                nonlocal pending
                if pending:
                    s.add_all(pending)
                    s.commit()
                    pending = []

            def handle(drafts: list[EventDraft]) -> None:
                nonlocal n_events
                for d in drafts:
                    n_events += 1
                    ev_path = None
                    if d.evidence_image is not None:
                        ev_path = save_evidence(settings.evidence_dir, str(job.id), f"{n_events:05d}",
                                                d.evidence_image, zones, d.zone)
                    pending.append(_to_row(d, job, video, camera, ev_path))
                if len(pending) >= EVENT_BATCH:
                    flush()

            for frame in sample_frames(video.storage_path, float(camera.sample_fps)):
                last_offset = frame.offset_s
                handle(module.on_frame(frame))
                if time.monotonic() - last_beat >= HEARTBEAT_EVERY_S:
                    flush()
                    job.heartbeat_at = now()
                    job.progress = min(0.99, last_offset / duration) if duration else 0.0
                    s.commit()
                    last_beat = time.monotonic()
            handle(module.on_end(last_offset))
            flush()

            job.status, job.progress, job.finished_at = "done", 1.0, now()
            s.commit()
            log.info("job %s done: %s on %s, %d events", job.id, job.module, video.original_name, n_events)
            return "done"
        except Exception as e:  # record, then retry or fail
            s.rollback()
            job = s.get(ProcessingJob, job_id)
            s.add(ProcessingError(job_id=job.id, attempt=job.attempts, stage=stage, message=str(e)[:2000],
                                  details={"traceback": traceback.format_exc()[-8000:]}))
            job.last_error = f"{type(e).__name__}: {e}"[:2000]
            job.status = "queued" if job.attempts < job.max_attempts else "failed"
            job.finished_at = now() if job.status == "failed" else None
            job.worker_id = None
            s.commit()
            log.error("job %s %s at %s (attempt %d/%d): %s", job.id,
                      "will retry" if job.status == "queued" else "FAILED",
                      stage, job.attempts, job.max_attempts, e)
            return job.status


def ping_db(Session_: sessionmaker[Session]) -> None:
    with Session_() as s:
        s.execute(text("SELECT 1"))
