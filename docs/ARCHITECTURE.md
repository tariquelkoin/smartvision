# Architecture (summary)

Full plan: *SmartVision – Architecture & Development Plan* (Claude doc).

## Shape

A **modular monolith**: one Python codebase, two process types, one PostgreSQL database.

| Process | Entry point | Job |
|---|---|---|
| API | `uvicorn app.api.main:create_app --factory` | cameras, uploads, jobs, events, review |
| Worker (1..n) | `python -m app.workers.main` | claims jobs, reads video, runs modules, stores events |

PostgreSQL is also the job queue. `SELECT … FOR UPDATE SKIP LOCKED` gives each job to
exactly one worker. A job whose worker died (no heartbeat for `SV_JOB_STALE_MINUTES`) is
re-queued. Failed attempts are recorded in `processing_errors`; after `max_attempts` the job
is `failed` and can be retried from the API.

## Code map (backend/app)

| Package | Responsibility |
|---|---|
| `core` | settings from env vars, logging, database engine |
| `persistence` | SQLAlchemy models (migrations in `backend/migrations`) |
| `sources` | tenant bootstrap, adding videos, queuing jobs, audit log |
| `ingestion` | ffprobe metadata, start time from DVR file names, storage + sha256 dedupe |
| `frames` | frame sampling, zones (masks, drawing) |
| `modules` | analytics plug-ins: `base.AnalyticsModule`, `registry`, `activity` |
| `evidence` | evidence images, safe path resolution |
| `workers` | queue claim, job execution, worker loop |
| `api` | FastAPI app, Pydantic schemas, routers |

## Adding an analytics module

1. Create `app/modules/<name>.py` with a class that extends `AnalyticsModule`.
   Set `name`, `version` and `default_config`, implement `on_frame()` (and `on_end()`),
   and decorate the class with `@register`.
2. Import it in `registry._load_builtin()`.
3. Enable it on a camera: `PATCH /cameras/{id}` with `{"modules": ["activity", "<name>"]}`.

The worker, storage, API and review flow need no changes. Each job records `model_version`
and a `config_snapshot`, so every event can be traced back to the exact settings that produced it.

## Data rules

- Times are stored as `timestamptz`. DVR file names are read as shop-local time (`Asia/Kolkata`),
  and API responses are in shop time.
- Per-frame data is never stored. Events and evidence images are.
- The same file can't be added twice to the same camera (`UNIQUE (camera_id, sha256)`).
- Re-running a job replaces its events and evidence, so nothing is duplicated.
- Every change made through the API (cameras, zones, videos, retries, verification) is written to `audit_logs`.
