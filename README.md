# SmartVision

CCTV video analytics for Sunny Tyre Centre: recordings in, timed events out,
stored in PostgreSQL with evidence images, served by a REST API.

**Status: Milestone 1 (platform core) complete.** See [docs/PROGRESS.md](docs/PROGRESS.md).
The full plan is in the *SmartVision – Architecture & Development Plan* doc;
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has the summary.

```
upload / register video ─► processing job (queued) ─► worker ─► module (activity) ─► events + evidence ─► API
```

## Run it on Ubuntu (without Docker)

```bash
# 1. system packages (one time)
sudo apt install -y python3-venv postgresql ffmpeg

# 2. database (one time)
sudo -u postgres psql -c "CREATE USER sv WITH PASSWORD 'sv' CREATEDB;"
sudo -u postgres createdb -O sv smartvision

# 3. Python environment
cd smartvision/backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-local.txt

# 4. settings (or put them in backend/.env)
export SV_DATABASE_URL=postgresql+psycopg://sv:sv@localhost:5432/smartvision
export SV_API_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(24))"); echo "API key: $SV_API_KEY"
export SV_STORAGE_DIR=$HOME/smartvision-data

# 5. create the tables, then start the API and a worker (two terminals, same env vars)
alembic upgrade head
uvicorn app.api.main:create_app --factory --port 8000
python -m app.workers.main
```

Open **http://localhost:8000/docs** for the interactive API documentation.

## Run it with Docker

```bash
cp deploy/.env.example deploy/.env      # then change the passwords / key
docker compose --env-file deploy/.env -f deploy/docker-compose.yml up -d --build
```

This starts PostgreSQL, the API (it runs migrations first) and one worker. Put DVR exports in
`deploy/import/` to add them without uploading. Use `SV_WORKERS=3` for more workers.

## First steps with your own recording

Set `H="X-API-Key: $SV_API_KEY"` first.

```bash
# 1. add a camera
curl -s -H "$H" -H 'Content-Type: application/json' localhost:8000/cameras \
     -d '{"name": "bay_cam", "sample_fps": 2}'

# 2. draw its zones on a frame (opens a window; s = save)
python tools/zone_editor.py ~/Videos/20260814_205923_tp01363.mp4 --camera bay_cam --at 00:30

# 3. upload a recording; the start time is read from the file name
curl -s -H "$H" -F "file=@$HOME/Videos/20260814_205923_tp01363.mp4" \
     localhost:8000/cameras/<camera id>/videos

# 4. watch the job, then read the events
curl -s -H "$H" localhost:8000/jobs
curl -s -H "$H" "localhost:8000/events?zone=bay%201&from=2026-08-14T20:00:00%2B05:30"
curl -s -H "$H" localhost:8000/events/1/evidence -o event1.jpg
```

Large files: copy them into `$SV_STORAGE_DIR/import/` and call
`POST /cameras/{id}/videos/register` with `{"path": "file.mp4"}` instead of uploading.

No camera handy? `python tools/make_test_video.py demo_20261206_100000.mp4` makes a
90-second synthetic shop video. A car in bay 1 at 10:00:10–10:00:40 and a customer at the
counter at 10:00:50–10:01:10 should come back as two events.

## API summary

| Method | Path | What it does |
|---|---|---|
| GET | `/health` | liveness + database check (no key needed) |
| GET | `/modules` | analytics modules and their default settings |
| POST / GET | `/cameras` | add / list cameras |
| GET / PATCH | `/cameras/{id}` | read / change sampling rate, modules, module settings |
| PUT | `/cameras/{id}/zones` | replace the camera's zones |
| POST | `/cameras/{id}/videos` | upload a recording; queues one job per enabled module |
| POST | `/cameras/{id}/videos/register` | add a file already in the import folder |
| GET | `/videos`, `/videos/{id}` | recordings |
| GET | `/jobs`, `/jobs/{id}` | job status, progress, settings used, errors |
| POST | `/jobs/{id}/retry` | run a job again (its old events are replaced) |
| GET | `/events` | search by camera, module, type, zone, verification, `from`/`to` time |
| GET | `/events/{id}/evidence` | evidence JPEG with zones drawn |
| PATCH | `/events/{id}/verification` | confirm / reject an event (audited) |

All endpoints except `/health` need the `X-API-Key` header. Times come back in shop time (+05:30).

## The activity module (first analytics module)

For every zone it reports when something moved, from when to when, and a picture.
Example result:

```
bay 1    10:00:10 → 10:00:40   evidence: car + mechanic
counter  10:00:50 → 10:01:10   evidence: customer
```

Settings per camera (`PATCH /cameras/{id}` → `module_config.activity`):

| setting | default | meaning |
|---|---|---|
| `start_threshold` | 0.02 | share of the zone's pixels that must change (2%) |
| `quiet_s` | 10 | activity ends after this many seconds without change |
| `min_duration_s` | 2 | shorter bursts are dropped |
| `pixel_delta` | 25 | how big a colour change counts as "changed" |

## Tests

```bash
cd backend
pytest tests/unit                                   # no database needed
sudo -u postgres createdb -O sv smartvision_test
SV_TEST_DATABASE_URL=postgresql+psycopg://sv:sv@localhost:5432/smartvision_test pytest
```

27 tests: unit tests for file-name times, zones, the activity module, video reading and storage;
integration tests on real PostgreSQL for the whole upload → worker → events flow, duplicate
uploads, retries, failures, the `SKIP LOCKED` queue with 6 parallel workers, stale-job recovery,
the review audit trail and the zone editor.

## Known limitations (Milestone 1)

- **One organisation and site**, protected by a single API key. Users and logins arrive in M5.
- **Recorded files only.** Live RTSP processing is M6.
- **Activity only, no object recognition.** "Something moved in bay 1" is reported, not "a car
  arrived". Detection and tracking (tyres, people, notes) start in M3.
- On a **whole-frame** camera (no zones), small objects may stay under the 2% threshold.
  Draw zones, or lower `start_threshold`.
- The **Docker images were not built in the development environment** (no Docker Hub access).
  The compose file validates, and the same commands were run as plain processes.
  Run `docker compose up --build` once on your machine to confirm.
