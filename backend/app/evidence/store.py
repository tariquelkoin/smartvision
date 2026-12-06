"""Evidence images for events, saved as JPEG under storage_dir/evidence/<job id>/."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.frames.zones import draw_zones

MAX_WIDTH = 1280


def save_evidence(evidence_dir: Path, job_id: str, name: str, image: np.ndarray,
                  zones: list[dict[str, Any]], highlight: str | None) -> str:
    """Returns the path relative to evidence_dir (what is stored in the database)."""
    img = draw_zones(image, zones, highlight=highlight) if zones else image
    h, w = img.shape[:2]
    if w > MAX_WIDTH:
        img = cv2.resize(img, (MAX_WIDTH, int(h * MAX_WIDTH / w)))
    rel = Path(job_id) / f"{name}.jpg"
    full = evidence_dir / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(full), img, [cv2.IMWRITE_JPEG_QUALITY, 85]):
        raise OSError(f"could not write evidence image {full}")
    return rel.as_posix()


def resolve_evidence(evidence_dir: Path, rel: str) -> Path:
    """Safe path join: refuses anything that escapes the evidence folder."""
    base = evidence_dir.resolve()
    full = (base / rel).resolve()
    if base not in full.parents:
        raise ValueError("invalid evidence path")
    return full
