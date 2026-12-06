"""Business operations shared by the API and command-line tools."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.ingestion.probe import VideoInfo, probe_video, start_time_from_filename
from app.persistence.models import AuditLog, Camera, Organization, ProcessingJob, Site, VideoFile

log = logging.getLogger(__name__)


class Conflict(Exception):
    def __init__(self, message: str, existing_id: Any = None):
        super().__init__(message)
        self.existing_id = existing_id


def ensure_default_tenant(s: Session, settings: Settings) -> tuple[Organization, Site]:
    """Until multi-tenant login exists (M5) everything belongs to one organisation and site."""
    org = s.execute(select(Organization).where(Organization.name == settings.default_org_name)).scalar_one_or_none()
    if org is None:
        org = Organization(name=settings.default_org_name)
        s.add(org)
        s.flush()
    site = s.execute(select(Site).where(Site.organization_id == org.id,
                                        Site.name == settings.default_site_name)).scalar_one_or_none()
    if site is None:
        site = Site(organization_id=org.id, name=settings.default_site_name, timezone=settings.default_timezone)
        s.add(site)
        s.flush()
    return org, site


def audit(s: Session, org_id: uuid.UUID, action: str, entity_type: str, entity_id: Any,
          before: dict | None = None, after: dict | None = None, actor: str = "api-key") -> None:
    s.add(AuditLog(organization_id=org_id, actor=actor, action=action, entity_type=entity_type,
                   entity_id=str(entity_id), before=before, after=after))


def camera_snapshot(c: Camera) -> dict[str, Any]:
    return {"name": c.name, "description": c.description, "source_type": c.source_type,
            "sample_fps": float(c.sample_fps), "zones": c.zones, "modules": list(c.modules),
            "module_config": c.module_config, "active": c.active}


def resolve_start_time(original_name: str, requested: datetime | None, tz: str, file_path: Path) -> tuple[datetime, str]:
    if requested is not None:
        if requested.tzinfo is None:
            requested = requested.replace(tzinfo=ZoneInfo(tz))
        return requested, "request"
    from_name = start_time_from_filename(original_name, tz)
    if from_name:
        return from_name, "filename"
    log.warning("no start time in %r; using file modification time", original_name)
    return datetime.fromtimestamp(file_path.stat().st_mtime, ZoneInfo(tz)), "file_mtime"


def add_video(s: Session, settings: Settings, camera: Camera, stored_path: Path, sha: str, size: int,
              original_name: str, requested_start: datetime | None) -> tuple[VideoFile, list[ProcessingJob]]:
    """Record a stored video and queue one job per module enabled on the camera."""
    existing = s.execute(select(VideoFile).where(VideoFile.camera_id == camera.id,
                                                 VideoFile.sha256 == sha)).scalar_one_or_none()
    if existing:
        raise Conflict("this video was already added for this camera", existing.id)
    info: VideoInfo = probe_video(stored_path)
    site = s.get(Site, camera.site_id)
    started_at, source = resolve_start_time(original_name, requested_start, site.timezone, stored_path)
    video = VideoFile(
        organization_id=camera.organization_id, camera_id=camera.id, original_name=original_name,
        storage_path=str(stored_path), sha256=sha, size_bytes=size, started_at=started_at,
        started_at_source=source,
        duration_s=Decimal(f"{info.duration_s:.2f}") if info.duration_s else None,
        fps=Decimal(f"{info.fps:.2f}") if info.fps else None,
        width=info.width, height=info.height, codec=info.codec,
    )
    s.add(video)
    s.flush()
    jobs = [enqueue(s, settings, camera, video, m) for m in camera.modules]
    audit(s, camera.organization_id, "video.add", "video_file", video.id,
          after={"name": original_name, "camera": camera.name, "started_at": started_at.isoformat(),
                 "jobs": [str(j.id) for j in jobs]})
    return video, jobs


def enqueue(s: Session, settings: Settings, camera: Camera, video: VideoFile, module: str) -> ProcessingJob:
    job = ProcessingJob(organization_id=camera.organization_id, camera_id=camera.id,
                        video_file_id=video.id, module=module, max_attempts=settings.job_max_attempts)
    s.add(job)
    s.flush()
    return job
