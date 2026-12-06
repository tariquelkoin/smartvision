from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Tenant, get_db, get_settings_dep, get_tenant
from app.api.schemas import EventOut, EventPage, Verification, VerificationUpdate
from app.core.config import Settings
from app.evidence.store import resolve_evidence
from app.persistence.models import Event
from app.sources import service

router = APIRouter(prefix="/events", tags=["events"])


def _out(e: Event) -> EventOut:
    return EventOut(id=e.id, job_id=e.job_id, camera_id=e.camera_id, module=e.module, event_type=e.event_type,
                    zone=e.zone, started_at=e.started_at, ended_at=e.ended_at,
                    video_offset_s=float(e.video_offset_s) if e.video_offset_s is not None else None,
                    confidence=e.confidence, payload=e.payload, has_evidence=bool(e.evidence_path),
                    verification=e.verification)


@router.get("", response_model=EventPage, summary="Search events")
def list_events(
    camera_id: uuid.UUID | None = None,
    module: str | None = None,
    event_type: str | None = None,
    zone: str | None = None,
    verification: Verification | None = None,
    start: datetime | None = Query(None, alias="from", description="events starting at or after this time"),
    end: datetime | None = Query(None, alias="to", description="events starting before this time"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
) -> EventPage:
    q = select(Event).where(Event.organization_id == tenant.org.id)
    for col, val in ((Event.camera_id, camera_id), (Event.module, module), (Event.event_type, event_type),
                     (Event.zone, zone), (Event.verification, verification)):
        if val is not None:
            q = q.where(col == val)
    if start:
        q = q.where(Event.started_at >= start)
    if end:
        q = q.where(Event.started_at < end)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(q.order_by(Event.started_at, Event.id).limit(limit).offset(offset)).scalars()
    return EventPage(total=total, items=[_out(e) for e in rows])


def _event(db: Session, tenant: Tenant, event_id: int) -> Event:
    e = db.get(Event, event_id)
    if e is None or e.organization_id != tenant.org.id:
        raise HTTPException(404, "event not found")
    return e


@router.get("/{event_id}", response_model=EventOut, summary="Get one event")
def get_event(event_id: int, db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> EventOut:
    return _out(_event(db, tenant, event_id))


@router.get("/{event_id}/evidence", summary="Evidence image (JPEG) for an event",
            response_class=FileResponse, responses={200: {"content": {"image/jpeg": {}}}})
def get_evidence(event_id: int, db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                 settings: Settings = Depends(get_settings_dep)) -> FileResponse:
    e = _event(db, tenant, event_id)
    if not e.evidence_path:
        raise HTTPException(404, "this event has no evidence image")
    path = resolve_evidence(settings.evidence_dir, e.evidence_path)
    if not path.is_file():
        raise HTTPException(410, "evidence file is missing from storage")
    return FileResponse(path, media_type="image/jpeg")


@router.patch("/{event_id}/verification", response_model=EventOut, summary="Confirm or reject an event")
def set_verification(event_id: int, body: VerificationUpdate, db: Session = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)) -> EventOut:
    e = _event(db, tenant, event_id)
    before = {"verification": e.verification}
    e.verification = body.verification
    db.flush()
    service.audit(db, tenant.org.id, "event.verify", "event", e.id, before,
                  {"verification": e.verification, "note": body.note})
    return _out(e)
