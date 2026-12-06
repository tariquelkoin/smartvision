"""All configuration comes from environment variables (or a .env file).

Example .env:
    SV_DATABASE_URL=postgresql+psycopg://sv:sv@localhost:5432/smartvision
    SV_API_KEY=change-me
    SV_STORAGE_DIR=/var/lib/smartvision
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SV_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://sv:sv@localhost:5432/smartvision"
    api_key: str = Field(default="", description="Required in X-API-Key header. Empty = API refuses to start.")
    storage_dir: Path = Path("./data")
    log_level: str = "INFO"

    # organisation/site used until multi-tenant auth arrives (Milestone 5)
    default_org_name: str = "Sunny Tyre Centre"
    default_site_name: str = "Lucknow"
    default_timezone: str = "Asia/Kolkata"

    # worker
    worker_poll_seconds: float = 2.0
    job_max_attempts: int = 3
    job_stale_minutes: int = 30          # a running job with no heartbeat for this long is re-queued
    upload_max_mb: int = 4096

    @property
    def videos_dir(self) -> Path:
        return self.storage_dir / "videos"

    @property
    def evidence_dir(self) -> Path:
        return self.storage_dir / "evidence"

    @property
    def import_dir(self) -> Path:
        """Recordings copied here (e.g. from the DVR) can be added without uploading them."""
        return self.storage_dir / "import"


@lru_cache
def get_settings() -> Settings:
    return Settings()
