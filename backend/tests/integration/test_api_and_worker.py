"""End-to-end: camera -> upload -> queued job -> worker -> events -> review.

This is the Milestone 1 gate: video in, job runs, events stored.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from app.persistence.models import AuditLog, Event, ProcessingJob
from app.workers.runner import claim_job, run_job

pytestmark = pytest.mark.usefixtures("migrated_db")

ZONES = [
    {"name": "bay 1", "points": [[0, 0], [0.5, 0], [0.5, 0.7], [0, 0.7]]},
    {"name": "bay 2", "points": [[0.5, 0], [1, 0], [1, 0.7], [0.5, 0.7]]},
    {"name": "counter", "points": [[0, 0.7], [1, 0.7], [1, 1], [0, 1]]},
    {"name": "ignore clock", "points": [[0.78, 0.88], [1, 0.88], [1, 1], [0.78, 1]]},
]


def run_all(Session_, settings) -> list[str]:
    results = []
    while (jid := claim_job(Session_, "test-worker", settings.job_stale_minutes)) is not None:
        results.append(run_job(Session_, jid, settings))
    return results


def upload(client, camera_id, path: Path, name: str | None = None):
    with open(path, "rb") as f:
        return client.post(f"/cameras/{camera_id}/videos", files={"file": (name or path.name, f, "video/mp4")})


# ---------------------------------------------------------------------------------------------
def test_health_and_auth(client):
    assert client.get("/health").json()["status"] == "ok"
    r = client.get("/cameras", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401
    assert [m["name"] for m in client.get("/modules").json()] == ["activity"]


def test_camera_crud_and_validation(client):
    r = client.post("/cameras", json={"name": "bay_cam", "sample_fps": 2, "zones": ZONES})
    assert r.status_code == 201, r.text
    cam = r.json()
    assert [z["kind"] for z in cam["zones"]] == ["bay", "bay", "counter", "ignore"]
    assert client.post("/cameras", json={"name": "bay_cam"}).status_code == 409
    assert client.post("/cameras", json={"name": "x", "modules": ["teleport"]}).status_code == 422
    bad = client.put(f"/cameras/{cam['id']}/zones", json={"zones": [{"name": "a", "points": [[0, 0], [2, 0], [0, 1]]}]})
    assert bad.status_code == 422
    r = client.patch(f"/cameras/{cam['id']}", json={"description": "service area, ceiling"})
    assert r.json()["description"] == "service area, ceiling"


def test_m1_gate_video_in_job_runs_events_stored(client, Session_, settings, sample_video):
    cam = next(c for c in client.get("/cameras").json() if c["name"] == "bay_cam")

    r = upload(client, cam["id"], sample_video)
    assert r.status_code == 201, r.text
    body = r.json()
    video, (job,) = body["video"], body["jobs"]
    assert video["started_at"].startswith("2026-12-06T10:00:00+05:30")
    assert video["started_at_source"] == "filename" and video["width"] == 640
    assert job["status"] == "queued" and job["module"] == "activity"

    # same file again -> 409 with the existing id, no second job
    r = upload(client, cam["id"], sample_video)
    assert r.status_code == 409 and r.json()["existing_video_id"] == video["id"]

    assert run_all(Session_, settings) == ["done"]
    detail = client.get(f"/jobs/{job['id']}").json()
    assert detail["status"] == "done" and detail["progress"] == 1.0
    assert detail["model_version"] == "activity@1.0.0"
    assert detail["config_snapshot"]["sample_fps"] == 2.0 and detail["event_count"] >= 2

    events = client.get("/events", params={"camera_id": cam["id"]}).json()
    zones_seen = {e["zone"] for e in events["items"]}
    assert "bay 1" in zones_seen and "counter" in zones_seen
    assert "ignore clock" not in zones_seen and "bay 2" not in zones_seen   # clock ticks are ignored

    bay1 = next(e for e in events["items"] if e["zone"] == "bay 1")
    assert bay1["started_at"].endswith("+05:30")                         # shop time in responses
    start = datetime.fromisoformat(bay1["started_at"])
    expected = datetime(2026, 12, 6, 4, 30, 10, tzinfo=timezone.utc)      # 10:00:10 IST
    assert abs((start - expected).total_seconds()) <= 1.0
    assert bay1["has_evidence"]
    img = client.get(f"/events/{bay1['id']}/evidence")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg" and img.content[:2] == b"\xff\xd8"

    # filters: by zone, and by time window (counter activity is 50-70 s in)
    only_counter = client.get("/events", params={"zone": "counter"}).json()
    assert only_counter["total"] >= 1 and all(e["zone"] == "counter" for e in only_counter["items"])
    window = client.get("/events", params={"from": "2026-12-06T10:00:45+05:30",
                                           "to": "2026-12-06T10:01:15+05:30"}).json()
    assert {e["zone"] for e in window["items"]} == {"counter"}


def test_review_and_audit(client, Session_):
    ev = client.get("/events", params={"zone": "bay 1"}).json()["items"][0]
    r = client.patch(f"/events/{ev['id']}/verification", json={"verification": "confirmed", "note": "car seen"})
    assert r.json()["verification"] == "confirmed"
    assert client.get("/events", params={"verification": "confirmed"}).json()["total"] == 1
    with Session_() as s:
        actions = set(s.execute(select(AuditLog.action)).scalars())
    assert {"camera.create", "camera.update", "video.add", "event.verify"} <= actions


def test_retry_replaces_events_instead_of_duplicating(client, Session_, settings):
    job = client.get("/jobs", params={"status": "done"}).json()[0]
    before = client.get(f"/jobs/{job['id']}").json()["event_count"]
    assert client.post(f"/jobs/{job['id']}/retry").json()["status"] == "queued"
    assert run_all(Session_, settings) == ["done"]
    assert client.get(f"/jobs/{job['id']}").json()["event_count"] == before


def test_failure_is_recorded_retried_then_failed(client, Session_, settings, sample_video, tmp_path):
    cam = client.post("/cameras", json={"name": "broken_cam"}).json()
    copy = tmp_path / "broken_20261206_120000.mp4"
    copy.write_bytes(sample_video.read_bytes() + b"x")     # different hash
    job = upload(client, cam["id"], copy).json()["jobs"][0]
    # the stored file disappears before the worker gets to it
    with Session_() as s:
        from app.persistence.models import VideoFile
        v = s.get(VideoFile, job["video_file_id"])
        Path(v.storage_path).unlink()
    assert run_all(Session_, settings) == ["queued", "failed"]        # max_attempts = 2 in tests
    d = client.get(f"/jobs/{job['id']}").json()
    assert d["status"] == "failed" and d["attempts"] == 2 and len(d["errors"]) == 2
    assert "cannot open video" in d["last_error"]


def test_skip_locked_hands_each_job_to_one_worker(client, Session_, settings, sample_video, tmp_path):
    cam = client.post("/cameras", json={"name": "queue_cam"}).json()
    for i in range(3):
        p = tmp_path / f"q{i}_20261206_13000{i}.mp4"
        p.write_bytes(sample_video.read_bytes() + bytes([i]))
        assert upload(client, cam["id"], p).status_code == 201
    claimed: list = []
    lock = threading.Lock()

    def worker(n: int) -> None:
        jid = claim_job(Session_, f"w{n}", settings.job_stale_minutes)
        with lock:
            claimed.append(jid)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    got = [j for j in claimed if j is not None]
    assert len(got) == 3 and len(set(got)) == 3                       # no job claimed twice
    # leave the queue clean for other tests
    for jid in got:
        run_job(Session_, jid, settings)


def test_stale_running_job_is_requeued(client, Session_, settings):
    with Session_() as s:
        job = s.execute(select(ProcessingJob).where(ProcessingJob.status == "done").limit(1)).scalar_one()
        s.execute(update(ProcessingJob).where(ProcessingJob.id == job.id).values(
            status="running", attempts=1, heartbeat_at=datetime.now(timezone.utc) - timedelta(hours=2)))
        s.commit()
        jid = job.id
    assert claim_job(Session_, "rescuer", settings.job_stale_minutes) == jid
    assert run_job(Session_, jid, settings) == "done"
    with Session_() as s:
        assert s.execute(select(func.count()).select_from(Event).where(Event.job_id == jid)).scalar_one() > 0


def test_zone_editor_saves_through_api(client, sample_video, monkeypatch, tmp_path):
    """Drive the editor window with simulated clicks and keys; zones must land on the camera."""
    import sys

    import cv2
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import zone_editor as ze

    client.post("/cameras", json={"name": "editor_cam"})
    api = ze.Api("http://unused", "unused")
    api.c = client                                   # same interface as httpx.Client
    cb = {}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cv2, "namedWindow", lambda *a: None)
    monkeypatch.setattr(cv2, "destroyAllWindows", lambda: None)
    monkeypatch.setattr(cv2, "imshow", lambda *a: None)
    monkeypatch.setattr(cv2, "getWindowProperty", lambda *a: 1)
    monkeypatch.setattr(cv2, "setMouseCallback", lambda w, f: cb.setdefault("f", f))
    script = ([("key", ord("]"))] +
              [("mouse", cv2.EVENT_LBUTTONDOWN, x, y) for x, y in ((10, 10), (310, 10), (310, 240), (10, 240))] +
              [("mouse", cv2.EVENT_RBUTTONDOWN, 0, 0)] + [("key", ord(c)) for c in "bay 1"] +
              [("key", 13), ("key", ord("s"))])
    it = iter(script)

    def fake_wait(ms):
        step = next(it, ("key", ord("q")))
        if step[0] == "mouse":
            cb["f"](step[1], step[2], step[3], 0, None)
            return -1
        return step[1]
    monkeypatch.setattr(cv2, "waitKey", fake_wait)

    assert ze.run_editor(str(sample_video), "editor_cam", api, "00:20") is True
    cam = next(c for c in client.get("/cameras").json() if c["name"] == "editor_cam")
    assert [(z["name"], z["kind"]) for z in cam["zones"]] == [("bay 1", "bay")]
    assert cam["zones"][0]["points"][0] == [round(10 / 640, 4), round(10 / 360, 4)]
    assert (tmp_path / "zones_editor_cam.jpg").exists()
