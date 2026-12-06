from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.frames.zones import ZONE_KINDS, kind_from_name

Verification = Literal["auto", "needs_review", "confirmed", "rejected"]


class Zone(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: str | None = Field(default=None, description=f"one of {ZONE_KINDS}; guessed from the name if omitted")
    points: list[list[float]] = Field(min_length=3, max_length=64,
                                      description="polygon corners as [x, y], each 0..1 of the image size")

    @field_validator("points")
    @classmethod
    def _points_in_range(cls, v: list[list[float]]) -> list[list[float]]:
        for p in v:
            if len(p) != 2 or not all(0.0 <= c <= 1.0 for c in p):
                raise ValueError("each point must be [x, y] with values between 0 and 1")
        return [[round(p[0], 4), round(p[1], 4)] for p in v]

    @model_validator(mode="after")
    def _kind(self) -> "Zone":
        self.name = self.name.strip()
        self.kind = self.kind or kind_from_name(self.name)
        if self.kind not in ZONE_KINDS:
            raise ValueError(f"kind must be one of {ZONE_KINDS}")
        return self


def check_unique_zone_names(zones: list[Zone]) -> list[Zone]:
    names = [z.name.lower() for z in zones]
    if len(names) != len(set(names)):
        raise ValueError("zone names must be unique on a camera")
    return zones


class CameraCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = None
    source_type: Literal["file", "rtsp"] = "file"
    rtsp_url_secret: str | None = Field(default=None, description="name of the env var holding the RTSP URL")
    sample_fps: float = Field(default=2.0, gt=0, le=30)
    zones: list[Zone] = Field(default_factory=list)
    modules: list[str] = Field(default_factory=lambda: ["activity"])
    module_config: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @field_validator("zones")
    @classmethod
    def _unique(cls, v: list[Zone]) -> list[Zone]:
        return check_unique_zone_names(v)


class CameraUpdate(BaseModel):
    description: str | None = None
    sample_fps: float | None = Field(default=None, gt=0, le=30)
    modules: list[str] | None = None
    module_config: dict[str, dict[str, Any]] | None = None
    active: bool | None = None


class ZonesUpdate(BaseModel):
    zones: list[Zone]

    @field_validator("zones")
    @classmethod
    def _unique(cls, v: list[Zone]) -> list[Zone]:
        return check_unique_zone_names(v)


class CameraOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    description: str | None
    source_type: str
    sample_fps: float
    zones: list[dict[str, Any]]
    modules: list[str]
    module_config: dict[str, Any]
    active: bool
    created_at: datetime


class VideoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    camera_id: uuid.UUID
    original_name: str
    sha256: str
    size_bytes: int
    started_at: datetime
    started_at_source: str
    duration_s: float | None
    fps: float | None
    width: int | None
    height: int | None
    codec: str | None
    created_at: datetime


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    camera_id: uuid.UUID
    video_file_id: uuid.UUID | None
    module: str
    status: str
    attempts: int
    max_attempts: int
    progress: float
    model_version: str | None
    last_error: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobErrorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    occurred_at: datetime
    attempt: int
    stage: str
    message: str


class JobDetail(JobOut):
    config_snapshot: dict[str, Any]
    errors: list[JobErrorOut] = []
    event_count: int = 0


class VideoAdded(BaseModel):
    video: VideoOut
    jobs: list[JobOut]


class RegisterVideo(BaseModel):
    path: str = Field(description="file path inside SV_IMPORT_DIR on the server")
    started_at: datetime | None = Field(default=None, description="recording start; read from the file name if omitted")
    copy_into_storage: bool = False


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    job_id: uuid.UUID
    camera_id: uuid.UUID
    module: str
    event_type: str
    zone: str | None
    started_at: datetime
    ended_at: datetime | None
    video_offset_s: float | None
    confidence: float | None
    payload: dict[str, Any]
    has_evidence: bool
    verification: str


class EventPage(BaseModel):
    total: int
    items: list[EventOut]


class VerificationUpdate(BaseModel):
    verification: Verification
    note: str | None = Field(default=None, max_length=500)


class ModuleInfo(BaseModel):
    name: str
    version: str
    default_config: dict[str, Any]
