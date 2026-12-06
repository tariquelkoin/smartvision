# Progress

| Milestone | Status | Gate |
|---|---|---|
| M0 Feasibility study (camera, procedure, 30 recorded sessions) | **Not started**: needs work in the shop | notes readable in ≥ 95% of sampled frames |
| M1 Platform core | **Done** (7 Dec 2026) | ✅ video in, job runs, events stored; tests green |
| M2 Session detection + check-in | Next | every test session found, start/end within 30 s |
| M3 Detector (tyres first, then notes) | Planned | precision / recall targets per class |
| M4 Tracking + line counting | Planned | exact counts in ≥ 95% of test sessions |
| M5 Review UI + dashboard + exports | Planned | a day reviewed in < 5 minutes |
| M6 Live RTSP + multi-camera | Planned | 7 days live without restarts |
| M7 More modules + sites | Planned | second site from the same build |

## M1 — what was built

- PostgreSQL schema and Alembic migration `0001` (organisations, sites, cameras, video files,
  processing jobs, processing errors, events, audit log).
- Video ingestion: upload or register from an import folder; sha256 dedupe; ffprobe metadata;
  start time from DVR file names (incl. `20260814_205923_tp01363.mp4`).
- Job queue on PostgreSQL with `SKIP LOCKED`, heartbeats, retries, stale-job recovery.
- Module interface + registry; first module `activity` (per-zone motion periods with evidence).
- REST API (18 endpoints) with OpenAPI docs at `/docs`, API-key protection, audit log.
- Zone editor now saves through the API.
- Docker: Dockerfile + compose (PostgreSQL, API, n workers).

## M1 — verification

- 18 unit + 9 integration tests passing (PostgreSQL 16).
- End-to-end over HTTP with real processes (migrate → API → worker). The synthetic video's
  known timeline came back exactly: bay 1 10:00:10–10:00:40, counter 10:00:50–10:01:10.
  The on-screen clock in an `ignore` zone produced no events.
- Bug found and fixed during verification: evidence showed an empty bay (the frame with the
  most motion was the car leaving). Evidence is now the frame most different from the scene
  before the activity, and a test checks that the subject is visible.
- Not verified here: building the Docker images (no Docker Hub access in the dev environment).

## Decisions taken in M1

- Python 3.10+; SQLAlchemy 2 (sync) + psycopg 3; FastAPI sync endpoints.
- Single organisation/site bootstrapped from env vars; `organization_id` on every table for later multi-tenancy.
- Raw recordings are stored by hash (`videos/<sha256>.mp4`); evidence under `evidence/<job id>/`.

## Open questions for Tarique (from the plan)

- Counting method today (by hand or machine)? Overhead camera OK? Badge/tablet check-in?
- Can AdBuddy Prints export daily bills for reconciliation?
- Detector licence: Ultralytics Enterprise or an Apache-2.0 detector?
