from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from pydantic import ValidationError

from app.api.schemas import CameraCreate, Zone, ZonesUpdate
from app.evidence.store import resolve_evidence
from app.frames.sampler import SampledFrame, sample_frames
from app.frames.zones import kind_from_name, whole_frame_mask, zone_mask
from app.ingestion.probe import probe_video, start_time_from_filename
from app.ingestion.storage import TooLargeError, save_stream
from app.modules.activity import ActivityModule
from app.modules.registry import available_modules, get_module

IST = ZoneInfo("Asia/Kolkata")

BAY1 = {"name": "bay 1", "kind": "bay", "points": [[0, 0], [0.5, 0], [0.5, 0.7], [0, 0.7]]}
BAY2 = {"name": "bay 2", "kind": "bay", "points": [[0.5, 0], [1, 0], [1, 0.7], [0.5, 0.7]]}
CLOCK = {"name": "ignore clock", "kind": "ignore", "points": [[0.7, 0.9], [1, 0.9], [1, 1], [0.7, 1]]}


# --- start time from file name ---------------------------------------------------------
@pytest.mark.parametrize("name, expected", [
    ("20260814_205923_tp01363.mp4", datetime(2026, 8, 14, 20, 59, 23)),   # the real shop DVR export
    ("ch01_20261206100000.mp4", datetime(2026, 12, 6, 10, 0, 0)),
    ("2026-12-06_10-00-00.mkv", datetime(2026, 12, 6, 10, 0, 0)),
    ("cam 2026-12-06T10.00.00.avi", datetime(2026, 12, 6, 10, 0, 0)),
])
def test_start_time_from_filename(name, expected):
    assert start_time_from_filename(name, "Asia/Kolkata") == expected.replace(tzinfo=IST)


@pytest.mark.parametrize("name", ["clip.mp4", "ch01_99999999999999.mp4", "123.mp4"])
def test_start_time_missing_or_invalid(name):
    assert start_time_from_filename(name, "Asia/Kolkata") is None


# --- zones -------------------------------------------------------------------------------
def test_kind_from_name():
    assert kind_from_name("Bay 1") == "bay"
    assert kind_from_name("billing counter") == "counter"
    assert kind_from_name("godown door") == "door"
    assert kind_from_name("ignore road") == "ignore"
    assert kind_from_name("waiting area") == "other"


def test_masks_cut_out_ignore_zones():
    m = zone_mask((100, 200), {"name": "all", "kind": "other", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]}, [CLOCK])
    assert m[5, 5] and not m[95, 190]
    w = whole_frame_mask((100, 200), [CLOCK])
    assert w[5, 5] and not w[95, 190]


def test_zone_validation():
    z = Zone(name=" Bay 1 ", points=[[0, 0], [0.5, 0], [0.5, 0.5]])
    assert z.name == "Bay 1" and z.kind == "bay"
    with pytest.raises(ValidationError):
        Zone(name="x", points=[[0, 0], [1.5, 0], [0, 1]])
    with pytest.raises(ValidationError):
        Zone(name="x", points=[[0, 0], [1, 0]])
    with pytest.raises(ValidationError):
        Zone(name="x", kind="garden", points=[[0, 0], [1, 0], [0, 1]])
    with pytest.raises(ValidationError):
        ZonesUpdate(zones=[BAY1, {**BAY1, "name": "BAY 1"}])
    with pytest.raises(ValidationError):
        CameraCreate(name="c", sample_fps=0)


# --- activity module -----------------------------------------------------------------------
def _frames(spec, fps=2.0, w=320, h=180):
    """spec(t) -> list of (x, y, r) blobs drawn on a grey frame at time t."""
    t = 0.0
    while True:
        blobs = spec(t)
        if blobs is None:
            return
        img = np.full((h, w, 3), 110, np.uint8)
        for (x, y, r) in blobs:
            yy, xx = np.ogrid[:h, :w]
            img[(xx - x) ** 2 + (yy - y) ** 2 <= r * r] = (0, 0, 220)
        yield SampledFrame(int(t * 25), t, img)
        t += 1 / fps


def _run(module, frames):
    out = []
    last = 0.0
    for f in frames:
        out += module.on_frame(f)
        last = f.offset_s
    return out + module.on_end(last)


def test_activity_finds_burst_in_the_right_zone():
    # blob moving in bay 1 from t=5 to t=15, nothing else; video ends at 40 s
    def spec(t):
        if t > 40:
            return None
        return [(40 + int(t * 7) % 80, 60, 15)] if 5 <= t < 15 else []
    evs = _run(ActivityModule([BAY1, BAY2]), _frames(spec))
    assert [e.zone for e in evs] == ["bay 1"]
    e = evs[0]
    assert 4.5 <= e.start_offset_s <= 5.5 and 14.0 <= e.end_offset_s <= 15.5
    assert e.payload["peak_motion"] > 0.02 and e.evidence_image is not None
    assert e.payload["cut_by_video_end"] is False
    # evidence must show the subject (red blob), not the empty zone after it left
    red = (e.evidence_image[:, :, 2] > 200) & (e.evidence_image[:, :, 0] < 50)
    assert red.sum() > 300


def test_activity_quiet_gap_splits_and_short_bursts_drop():
    def spec(t):
        if t > 60:
            return None
        if 5 <= t < 10 or 30 <= t < 35:       # two bursts 20 s apart -> two events
            return [(40 + int(t * 9) % 80, 60, 15)]
        if 50 <= t < 50.6:                      # 0.5 s blip -> dropped (min_duration 2 s)
            return [(100, 60, 15)]
        return []
    evs = _run(ActivityModule([BAY1]), _frames(spec))
    assert len(evs) == 2
    assert evs[0].start_offset_s < 6 and evs[1].start_offset_s >= 29.5


def test_activity_ignores_ignore_zone_and_falls_back_to_whole_frame():
    # motion only inside the "ignore clock" corner
    def spec(t):
        return None if t > 20 else [(300, 172, 6 + int(t * 3) % 4)]
    assert _run(ActivityModule([CLOCK]), _frames(spec)) == []
    # no zones at all -> whole frame is watched
    evs = _run(ActivityModule([]), _frames(lambda t: None if t > 20 else
                                           ([(60 + int(t * 9) % 80, 80, 40)] if t < 10 else [])))
    assert len(evs) == 1 and evs[0].zone == "frame"


def test_activity_open_at_video_end_is_kept():
    evs = _run(ActivityModule([BAY1]), _frames(lambda t: None if t > 8 else [(40 + int(t * 9) % 80, 60, 15)]))
    assert len(evs) == 1 and evs[0].payload["cut_by_video_end"] is True


def test_registry():
    assert "activity" in available_modules()
    assert get_module("activity") is ActivityModule
    with pytest.raises(KeyError):
        get_module("nope")


# --- video io ---------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def tiny_video(tmp_path_factory) -> Path:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    from make_test_video import make
    p = tmp_path_factory.mktemp("v") / "t_20261206_100000.mp4"
    make(str(p), seconds=12)
    return p


def test_probe_and_sampler(tiny_video):
    info = probe_video(tiny_video)
    assert info.width == 640 and info.height == 360 and abs(info.fps - 10) < 0.1
    assert 11.5 <= info.duration_s <= 12.5
    offsets = [f.offset_s for f in sample_frames(str(tiny_video), sample_fps=2)]
    assert len(offsets) == 24 and offsets[:3] == [0.0, 0.5, 1.0]


def test_save_stream_hashes_and_limits(tmp_path):
    p, sha, size = save_stream(io.BytesIO(b"abc" * 1000), tmp_path, "x.MP4", 10_000)
    assert size == 3000 and p.name == f"{sha}.mp4" and p.read_bytes() == b"abc" * 1000
    with pytest.raises(TooLargeError):
        save_stream(io.BytesIO(b"x" * 20), tmp_path, "y.mp4", 10)
    assert not list(tmp_path.glob("*.part"))


def test_evidence_path_traversal_refused(tmp_path):
    assert resolve_evidence(tmp_path, "job/1.jpg") == (tmp_path / "job/1.jpg").resolve()
    with pytest.raises(ValueError):
        resolve_evidence(tmp_path, "../../etc/passwd")
