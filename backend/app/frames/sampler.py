"""Read a video at a chosen sampling rate (e.g. 2 frames per second)."""
from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass

import cv2
import numpy as np

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SampledFrame:
    index: int          # frame number in the file
    offset_s: float     # seconds from the start of the file
    image: np.ndarray   # BGR


class VideoOpenError(RuntimeError):
    pass


def sample_frames(path: str, sample_fps: float, start_s: float = 0.0) -> Iterator[SampledFrame]:
    """Yield frames at roughly `sample_fps`, decoding only what is needed."""
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise VideoOpenError(f"cannot open video: {path}")
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        step = max(1, round(fps / max(sample_fps, 0.01)))
        index = 0
        if start_s > 0:
            cap.set(cv2.CAP_PROP_POS_MSEC, start_s * 1000)
            index = int(round(start_s * fps))
        while True:
            ok, img = cap.read()
            if not ok:
                break
            yield SampledFrame(index, index / fps, img)
            skipped = 0
            for _ in range(step - 1):
                if not cap.grab():
                    break
                skipped += 1
            index += 1 + skipped
            if skipped < step - 1:
                break
    finally:
        cap.release()
