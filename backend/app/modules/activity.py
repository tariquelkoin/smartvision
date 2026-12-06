"""Activity module: when, and in which zone, something happened.

For each zone (or the whole frame, if no zones are drawn) it measures how much
of the zone changed since the previous sampled frame. A burst of change becomes
one "activity" event with a start, an end and a peak frame as evidence.

Example result for a bay camera:
    bay 1   10:42:05 - 10:44:30   peak 31% of the zone changed
    counter 11:06:40 - 11:07:10   peak 12%

It has no AI model, so it is fast and deterministic. It is the base timeline
that later modules (stock movement, cash counting) refine.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from app.frames.sampler import SampledFrame
from app.frames.zones import whole_frame_mask, zone_mask

from .base import AnalyticsModule, EventDraft
from .registry import register

SMALL = (320, 180)


@dataclass
class _ZoneState:
    name: str
    kind: str
    mask: np.ndarray
    active: bool = False
    start_s: float = 0.0
    last_motion_s: float = 0.0
    peak: float = 0.0
    peak_s: float = 0.0
    total: float = 0.0
    samples: int = 0
    background: np.ndarray | None = None    # the zone just before activity started
    best_presence: float = -1.0              # how different from the background (evidence choice)
    evidence: np.ndarray | None = None


@register
class ActivityModule(AnalyticsModule):
    name = "activity"
    version = "1.0.0"
    default_config = {
        "start_threshold": 0.02,   # fraction of zone pixels that must change to start / continue activity
        "pixel_delta": 25,         # per-channel difference that counts as "changed"
        "quiet_s": 10.0,           # activity ends after this long without change
        "min_duration_s": 2.0,     # shorter bursts are dropped as noise
    }

    def __init__(self, zones: list[dict[str, Any]], config: dict[str, Any] | None = None):
        super().__init__(zones, config)
        self._prev: np.ndarray | None = None
        self._states: list[_ZoneState] | None = None

    def _build_states(self) -> list[_ZoneState]:
        hw = (SMALL[1], SMALL[0])
        ignore = [z for z in self.zones if z["kind"] == "ignore"]
        active = [z for z in self.zones if z["kind"] != "ignore"]
        if not active:
            return [_ZoneState("frame", "frame", whole_frame_mask(hw, ignore))]
        states = [_ZoneState(z["name"], z["kind"], zone_mask(hw, z, ignore)) for z in active]
        return [s for s in states if s.mask.any()]

    def on_frame(self, frame: SampledFrame) -> list[EventDraft]:
        small = cv2.GaussianBlur(cv2.resize(frame.image, SMALL), (5, 5), 0)
        if self._states is None:
            self._states = self._build_states()
        if self._prev is None:
            self._prev = small
            return []
        delta = self.config["pixel_delta"]
        changed = cv2.absdiff(small, self._prev).max(axis=2) > delta
        before = self._prev
        self._prev = small

        out: list[EventDraft] = []
        t = frame.offset_s
        for st in self._states:
            motion = float(changed[st.mask].mean())
            moving = motion >= self.config["start_threshold"]
            if st.active:
                if moving:
                    st.last_motion_s = t
                    st.total += motion
                    st.samples += 1
                    if motion > st.peak:
                        st.peak, st.peak_s = motion, t
                    self._consider_evidence(st, small, frame, delta)
                elif t - st.last_motion_s >= self.config["quiet_s"]:
                    ev = self._close(st)
                    if ev:
                        out.append(ev)
            elif moving:
                st.active, st.start_s, st.last_motion_s = True, t, t
                st.peak, st.peak_s = motion, t
                st.total, st.samples = motion, 1
                st.background, st.best_presence, st.evidence = before, -1.0, None
                self._consider_evidence(st, small, frame, delta)
        return out

    @staticmethod
    def _consider_evidence(st: _ZoneState, small: np.ndarray, frame: SampledFrame, delta: int) -> None:
        """Evidence = the frame that looks most different from the empty scene before the
        activity, i.e. where the subject (car, person) is most visible. The frame with the
        most motion is often the moment something leaves, which shows an empty zone."""
        presence = float((cv2.absdiff(small, st.background).max(axis=2) > delta)[st.mask].mean())
        if presence > st.best_presence:
            st.best_presence, st.evidence = presence, frame.image

    def on_end(self, last_offset_s: float) -> list[EventDraft]:
        """Close open activity. It counts as 'cut by the video end' only if there was
        motion in the last second; it may continue in the next recording file."""
        out = []
        for st in self._states or []:
            if st.active:
                ev = self._close(st, still_running=(last_offset_s - st.last_motion_s) <= 1.0)
                if ev:
                    out.append(ev)
        return out

    def _close(self, st: _ZoneState, still_running: bool = False) -> EventDraft | None:
        st.active = False
        duration = st.last_motion_s - st.start_s
        if duration < self.config["min_duration_s"] and not still_running:
            return None
        return EventDraft(
            event_type="activity",
            start_offset_s=st.start_s,
            end_offset_s=st.last_motion_s,
            zone=st.name,
            payload={
                "zone_kind": st.kind,
                "peak_motion": round(st.peak, 4),
                "mean_motion": round(st.total / max(st.samples, 1), 4),
                "moving_samples": st.samples,
                "peak_offset_s": round(st.peak_s, 2),
                "presence": round(max(st.best_presence, 0.0), 4),
                "cut_by_video_end": still_running,
            },
            evidence_image=st.evidence,
        )
