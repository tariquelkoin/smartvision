"""Read video metadata and work out when the recording started."""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import cv2

log = logging.getLogger(__name__)


@dataclass
class VideoInfo:
    duration_s: float | None
    fps: float | None
    width: int | None
    height: int | None
    codec: str | None


class ProbeError(RuntimeError):
    pass


def _fraction(text: str | None) -> float | None:
    if not text or text in ("0/0", "N/A"):
        return None
    if "/" in text:
        num, den = text.split("/")
        return float(num) / float(den) if float(den) else None
    return float(text)


def probe_video(path: str | Path) -> VideoInfo:
    """ffprobe if available (accurate), else OpenCV."""
    path = str(path)
    if shutil.which("ffprobe"):
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "stream=codec_name,width,height,avg_frame_rate,r_frame_rate:format=duration",
                 "-of", "json", path],
                capture_output=True, text=True, timeout=60, check=True)
            data = json.loads(out.stdout)
            if data.get("streams"):
                s = data["streams"][0]
                fps = _fraction(s.get("avg_frame_rate")) or _fraction(s.get("r_frame_rate"))
                dur = data.get("format", {}).get("duration")
                return VideoInfo(float(dur) if dur not in (None, "N/A") else None,
                                 round(fps, 3) if fps else None,
                                 s.get("width"), s.get("height"), s.get("codec_name"))
        except (subprocess.SubprocessError, ValueError, json.JSONDecodeError) as e:
            log.warning("ffprobe failed for %s (%s); falling back to OpenCV", path, e)
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise ProbeError(f"not a readable video: {path}")
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or None
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        return VideoInfo(n / fps if fps and n else None, fps,
                         int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or None,
                         int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or None, None)
    finally:
        cap.release()


_PATTERNS = [
    (re.compile(r"(?<!\d)(\d{14})(?!\d)"), "%Y%m%d%H%M%S"),          # 20261206100000 (Hikvision)
    (re.compile(r"(?<!\d)(\d{8}_\d{6})(?!\d)"), "%Y%m%d_%H%M%S"),    # 20260814_205923
    (re.compile(r"(\d{4}-\d{2}-\d{2}[ _T]\d{2}[-:.]\d{2}[-:.]\d{2})"), None),  # 2026-12-06_10-00-00
]


def start_time_from_filename(name: str, tz: str) -> datetime | None:
    """Recording start from names like ch01_20261206100000.mp4 or 20260814_205923_tp01363.mp4.
    DVR file names are in shop-local time, so the result is localised to `tz`."""
    stem = Path(name).stem
    for pattern, fmt in _PATTERNS:
        m = pattern.search(stem)
        if not m:
            continue
        txt = m.group(1)
        try:
            if fmt:
                dt = datetime.strptime(txt, fmt)
            else:
                date, time = re.split(r"[ _T]", txt, maxsplit=1)
                dt = datetime.strptime(f"{date} {re.sub(r'[-.]', ':', time)}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if 2000 <= dt.year <= 2100:
            return dt.replace(tzinfo=ZoneInfo(tz))
    return None
