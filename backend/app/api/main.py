"""FastAPI application.  Run: uvicorn app.api.main:app --host 0.0.0.0 --port 8000
Interactive API docs: http://localhost:8000/docs
"""
from __future__ import annotations

import logging

from fastapi import Depends, FastAPI
from sqlalchemy import text

from app import __version__
from app.api.deps import require_api_key
from app.api.routers import cameras, events, jobs
from app.api.schemas import ModuleInfo
from app.core.config import Settings, get_settings
from app.core.db import session_factory
from app.core.logging import setup_logging
from app.modules.registry import available_modules
from app.sources.service import ensure_default_tenant

log = logging.getLogger("api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    if not settings.api_key:
        raise RuntimeError("SV_API_KEY is not set; refusing to start an unprotected API")

    app = FastAPI(title="SmartVision API", version=__version__,
                  description="CCTV video analytics: cameras, recordings, processing jobs and events.")
    app.state.settings = settings
    app.state.Session = session_factory(settings.database_url)
    settings.videos_dir.mkdir(parents=True, exist_ok=True)
    settings.evidence_dir.mkdir(parents=True, exist_ok=True)
    settings.import_dir.mkdir(parents=True, exist_ok=True)

    with app.state.Session() as s:
        org, site = ensure_default_tenant(s, settings)
        s.commit()
        app.state.org_id, app.state.site_id = org.id, site.id

    @app.get("/health", tags=["system"], summary="Liveness and database check (no API key needed)")
    def health() -> dict[str, str]:
        with app.state.Session() as s:
            s.execute(text("SELECT 1"))
        return {"status": "ok", "version": __version__}

    protected = [Depends(require_api_key)]

    @app.get("/modules", tags=["system"], response_model=list[ModuleInfo], dependencies=protected,
             summary="Analytics modules this server can run")
    def modules() -> list[ModuleInfo]:
        return [ModuleInfo(name=n, version=c.version, default_config=c.default_config)
                for n, c in sorted(available_modules().items())]

    for r in (cameras.router, jobs.router, events.router):
        app.include_router(r, dependencies=protected)
    log.info("API ready (org %s, site %s)", settings.default_org_name, settings.default_site_name)
    return app


def __getattr__(name: str):  # lazy `app` so importing this module in tests doesn't need env vars
    if name == "app":
        return create_app()
    raise AttributeError(name)
