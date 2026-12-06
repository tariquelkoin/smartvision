"""Integration tests run against a real, throw-away PostgreSQL database.

    export SV_TEST_DATABASE_URL=postgresql+psycopg://sv:sv@localhost:5432/smartvision_test
    pytest tests/integration

The database is wiped and migrated from scratch at the start of the session.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.api.main import create_app
from app.core.config import Settings
from app.core.db import session_factory

BACKEND = Path(__file__).resolve().parents[2]
URL = os.environ.get("SV_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SV_TEST_DATABASE_URL not set")
API_KEY = "test-key"


@pytest.fixture(scope="session")
def migrated_db() -> str:
    if not URL:
        pytest.skip("SV_TEST_DATABASE_URL not set")
    eng = create_engine(URL)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    eng.dispose()
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.set_main_option("sqlalchemy.url", URL)
    command.upgrade(cfg, "head")
    return URL


@pytest.fixture(scope="session")
def settings(migrated_db, tmp_path_factory) -> Settings:
    return Settings(database_url=migrated_db, api_key=API_KEY,
                    storage_dir=tmp_path_factory.mktemp("storage"), job_max_attempts=2)


@pytest.fixture(scope="session")
def client(settings) -> TestClient:
    return TestClient(create_app(settings), headers={"X-API-Key": API_KEY})


@pytest.fixture(scope="session")
def Session_(settings):
    return session_factory(settings.database_url)


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory) -> Path:
    sys.path.insert(0, str(BACKEND / "tools"))
    from make_test_video import make
    p = tmp_path_factory.mktemp("videos") / "bay_20261206_100000.mp4"
    make(str(p), seconds=90)
    return p
