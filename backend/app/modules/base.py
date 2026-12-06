"""The plug-in interface every analytics module implements.

The worker reads the video once and hands every sampled frame to the module.
The module returns EventDrafts; the worker turns them into database rows
with real timestamps and evidence images.

Milestone 3 adds `on_tracks()` for modules that need detected and tracked
objects (stock movement, cash counting). Frame-level modules keep working.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar

import numpy as np

from app.frames.sampler import SampledFrame


@dataclass
class EventDraft:
    event_type: str
    start_offset_s: float
    end_offset_s: float | None = None
    zone: str | None = None
    confidence: float | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    evidence_image: np.ndarray | None = None   # saved by the worker, with zones drawn on it
    verification: str = "auto"


class AnalyticsModule(ABC):
    name: ClassVar[str]
    version: ClassVar[str]
    default_config: ClassVar[dict[str, Any]] = {}

    def __init__(self, zones: list[dict[str, Any]], config: dict[str, Any] | None = None):
        self.zones = zones
        self.config = {**self.default_config, **(config or {})}

    @abstractmethod
    def on_frame(self, frame: SampledFrame) -> list[EventDraft]:
        """Called for every sampled frame, in time order."""

    def on_end(self, last_offset_s: float) -> list[EventDraft]:
        """Called once after the last frame: close anything still open."""
        return []
