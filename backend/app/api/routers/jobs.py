from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Tenant, get_db, get_tenant
from app.api.schemas import JobDetail, JobErrorOut, JobOut, VideoOut
from app.persistence.models import Event, ProcessingError, ProcessingJob, VideoFile
from app.sources import service

router = APIRouter(tags=["videos and jobs"])


@router.get("/videos", response_model=list[VideoOut], summary="List recordings")
def list_videos(camera_id: uuid.UUID | None = None, limit: int = Query(100, le=1000), offset: int = 0,
                db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> list[VideoFile]:
    q = select(VideoFile).where(VideoFile.organization_id == tenant.org.id)
    if camera_id:
        q = q.where(VideoFile.camera_id == camera_id)
    return list(db.execute(q.order_by(VideoFile.started_at.desc()).limit(limit).offset(offset)).scalars())


@router.get("/videos/{video_id}", response_model=VideoOut, summary="Get one recording")
def get_video(video_id: uuid.UUID, db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> VideoFile:
    v = db.get(VideoFile, video_id)
    if v is None or v.organization_id != tenant.org.id:
        raise HTTPException(404, "video not found")
    return v


@router.get("/jobs", response_model=list[JobOut], summary="List processing jobs")
def list_jobs(status: str | None = None, camera_id: uuid.UUID | None = None,
              limit: int = Query(100, le=1000), offset: int = 0,
              db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> list[ProcessingJob]:
    q = select(ProcessingJob).where(ProcessingJob.organization_id == tenant.org.id)
    if status:
        q = q.where(ProcessingJob.status == status)
    if camera_id:
        q = q.where(ProcessingJob.camera_id == camera_id)
    return list(db.execute(q.order_by(ProcessingJob.queued_at.desc()).limit(limit).offset(offset)).scalars())


def _job(db: Session, tenant: Tenant, job_id: uuid.UUID) -> ProcessingJob:
    j = db.get(ProcessingJob, job_id)
    if j is None or j.organization_id != tenant.org.id:
        raise HTTPException(404, "job not found")
    return j


@router.get("/jobs/{job_id}", response_model=JobDetail, summary="Job status, settings used and errors")
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> JobDetail:
    j = _job(db, tenant, job_id)
    errors = db.execute(select(ProcessingError).where(ProcessingError.job_id == j.id)
                        .order_by(ProcessingError.occurred_at)).scalars()
    n = db.execute(select(func.count()).select_from(Event).where(Event.job_id == j.id)).scalar_one()
    return JobDetail(**JobOut.model_validate(j).model_dump(), config_snapshot=j.config_snapshot,
                     errors=[JobErrorOut.model_validate(e) for e in errors], event_count=n)


@router.post("/jobs/{job_id}/retry", response_model=JobOut, summary="Run a failed or finished job again")
def retry_job(job_id: uuid.UUID, db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> ProcessingJob:
    j = _job(db, tenant, job_id)
    if j.status in ("queued", "running"):
        raise HTTPException(409, f"job is {j.status}")
    before = {"status": j.status, "attempts": j.attempts}
    j.status, j.attempts, j.progress, j.last_error = "queued", 0, 0.0, None
    j.started_at = j.finished_at = j.heartbeat_at = None
    j.queued_at = func.now()
    db.flush()
    service.audit(db, tenant.org.id, "job.retry", "job", j.id, before, {"status": "queued"})
    db.refresh(j)
    return j
