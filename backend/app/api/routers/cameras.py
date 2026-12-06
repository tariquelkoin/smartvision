from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Tenant, get_db, get_settings_dep, get_tenant
from app.api.schemas import (CameraCreate, CameraOut, CameraUpdate, JobOut, RegisterVideo, VideoAdded,
                             VideoOut, ZonesUpdate)
from app.core.config import Settings
from app.ingestion.probe import ProbeError
from app.ingestion.storage import TooLargeError, register_existing, save_stream
from app.modules.registry import available_modules
from app.persistence.models import Camera
from app.sources import service

router = APIRouter(prefix="/cameras", tags=["cameras"])


def _check_modules(names: list[str]) -> None:
    known = available_modules()
    unknown = [m for m in names if m not in known]
    if unknown:
        raise HTTPException(422, f"unknown module(s) {unknown}; available: {sorted(known)}")


def _get_camera(db: Session, tenant: Tenant, camera_id: uuid.UUID) -> Camera:
    cam = db.get(Camera, camera_id)
    if cam is None or cam.organization_id != tenant.org.id:
        raise HTTPException(404, "camera not found")
    return cam


@router.post("", response_model=CameraOut, status_code=201, summary="Add a camera")
def create_camera(body: CameraCreate, db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> Camera:
    _check_modules(body.modules)
    cam = Camera(organization_id=tenant.org.id, site_id=tenant.site.id, name=body.name.strip(),
                 description=body.description, source_type=body.source_type,
                 rtsp_url_secret=body.rtsp_url_secret, sample_fps=body.sample_fps,
                 zones=[z.model_dump() for z in body.zones], modules=body.modules,
                 module_config=body.module_config)
    db.add(cam)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"a camera named {body.name!r} already exists") from None
    service.audit(db, tenant.org.id, "camera.create", "camera", cam.id, after=service.camera_snapshot(cam))
    return cam


@router.get("", response_model=list[CameraOut], summary="List cameras")
def list_cameras(db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> list[Camera]:
    return list(db.execute(select(Camera).where(Camera.organization_id == tenant.org.id)
                           .order_by(Camera.name)).scalars())


@router.get("/{camera_id}", response_model=CameraOut, summary="Get one camera")
def get_camera(camera_id: uuid.UUID, db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> Camera:
    return _get_camera(db, tenant, camera_id)


@router.patch("/{camera_id}", response_model=CameraOut, summary="Change camera settings")
def update_camera(camera_id: uuid.UUID, body: CameraUpdate, db: Session = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant)) -> Camera:
    cam = _get_camera(db, tenant, camera_id)
    before = service.camera_snapshot(cam)
    data = body.model_dump(exclude_unset=True)
    if "modules" in data:
        _check_modules(data["modules"])
    for k, v in data.items():
        setattr(cam, k, v)
    db.flush()
    service.audit(db, tenant.org.id, "camera.update", "camera", cam.id, before, service.camera_snapshot(cam))
    return cam


@router.put("/{camera_id}/zones", response_model=CameraOut, summary="Replace the camera's zones")
def put_zones(camera_id: uuid.UUID, body: ZonesUpdate, db: Session = Depends(get_db),
              tenant: Tenant = Depends(get_tenant)) -> Camera:
    cam = _get_camera(db, tenant, camera_id)
    before = {"zones": cam.zones}
    cam.zones = [z.model_dump() for z in body.zones]
    db.flush()
    service.audit(db, tenant.org.id, "camera.zones", "camera", cam.id, before, {"zones": cam.zones})
    return cam


def _added(video, jobs) -> VideoAdded:  # type: ignore[no-untyped-def]
    return VideoAdded(video=VideoOut.model_validate(video), jobs=[JobOut.model_validate(j) for j in jobs])


@router.post("/{camera_id}/videos", response_model=VideoAdded, status_code=201,
             summary="Upload a recording and queue it for processing",
             responses={409: {"description": "same file already added; body has existing_video_id"}})
def upload_video(camera_id: uuid.UUID, file: UploadFile = File(...),
                 started_at: datetime | None = Form(default=None, description="recording start; else read from the file name"),
                 db: Session = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                 settings: Settings = Depends(get_settings_dep)):  # type: ignore[no-untyped-def]
    cam = _get_camera(db, tenant, camera_id)
    name = Path(file.filename or "upload.mp4").name
    try:
        path, sha, size = save_stream(file.file, settings.videos_dir, name, settings.upload_max_mb * 1024 * 1024)
    except TooLargeError as e:
        raise HTTPException(413, str(e)) from None
    return _add(db, settings, cam, path, sha, size, name, started_at)


@router.post("/{camera_id}/videos/register", response_model=VideoAdded, status_code=201,
             summary="Add a recording that is already on the server (inside SV_IMPORT_DIR)")
def register_video(camera_id: uuid.UUID, body: RegisterVideo, db: Session = Depends(get_db),
                   tenant: Tenant = Depends(get_tenant), settings: Settings = Depends(get_settings_dep)):  # type: ignore[no-untyped-def]
    cam = _get_camera(db, tenant, camera_id)
    base = settings.import_dir.resolve()
    target = (base / body.path).resolve()
    if base != target and base not in target.parents:
        raise HTTPException(400, f"path must be inside the import folder {base}")
    try:
        path, sha, size = register_existing(target, settings.videos_dir, body.copy_into_storage)
    except FileNotFoundError:
        raise HTTPException(404, f"file not found: {body.path}") from None
    return _add(db, settings, cam, path, sha, size, target.name, body.started_at)


def _add(db, settings, cam, path, sha, size, name, started_at):  # type: ignore[no-untyped-def]
    try:
        video, jobs = service.add_video(db, settings, cam, path, sha, size, name, started_at)
    except service.Conflict as e:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT,
                            content={"detail": str(e), "existing_video_id": str(e.existing_id)})
    except ProbeError as e:
        raise HTTPException(422, str(e)) from None
    return _added(video, jobs)
