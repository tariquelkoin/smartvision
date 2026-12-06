"""Named areas drawn on a camera image.

Stored on the camera as points scaled to 0..1, so they still fit if the
recording resolution changes:

    {"name": "bay 1", "kind": "bay", "points": [[0.05, 0.1], [0.48, 0.1], [0.48, 0.7], [0.05, 0.7]]}

kind: bay | counter | door | storage | other | ignore.
"ignore" areas are cut out of motion analysis (road traffic, on-screen clock, a TV).
"""
from __future__ import annotations

from typing import Any

import cv2
import numpy as np

ZONE_KINDS = ("bay", "counter", "door", "storage", "other", "ignore")

COLOURS = {  # BGR, for evidence images
    "bay": (0, 200, 255), "counter": (255, 200, 0), "door": (0, 220, 0),
    "storage": (200, 120, 0), "other": (200, 0, 200), "ignore": (128, 128, 128),
}


def kind_from_name(name: str) -> str:
    n = name.lower()
    if "ignore" in n:
        return "ignore"
    for word, kind in (("bay", "bay"), ("counter", "counter"), ("billing", "counter"), ("cash", "counter"),
                       ("door", "door"), ("gate", "door"), ("godown", "storage"), ("store", "storage")):
        if word in n:
            return kind
    return "other"


def to_pixels(points: list[list[float]], w: int, h: int) -> np.ndarray:
    return np.array([[int(round(x * w)), int(round(y * h))] for x, y in points], np.int32)


def to_relative(points_px: list[tuple[int, int]], w: int, h: int) -> list[list[float]]:
    return [[round(x / w, 4), round(y / h, 4)] for x, y in points_px]


def zone_mask(shape_hw: tuple[int, int], zone: dict[str, Any], ignore: list[dict[str, Any]] | None = None) -> np.ndarray:
    """Boolean mask of one zone, with ignore zones cut out."""
    h, w = shape_hw
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [to_pixels(zone["points"], w, h)], 255)
    for z in ignore or []:
        cv2.fillPoly(m, [to_pixels(z["points"], w, h)], 0)
    return m > 0


def whole_frame_mask(shape_hw: tuple[int, int], ignore: list[dict[str, Any]]) -> np.ndarray:
    h, w = shape_hw
    m = np.full((h, w), 255, np.uint8)
    for z in ignore:
        cv2.fillPoly(m, [to_pixels(z["points"], w, h)], 0)
    return m > 0


def draw_zones(img: np.ndarray, zones: list[dict[str, Any]], highlight: str | None = None,
               include_ignore: bool = True) -> np.ndarray:
    out = img.copy()
    h, w = img.shape[:2]
    thick = max(2, w // 400)
    font = max(0.5, w / 1400)
    for z in zones:
        if z["kind"] == "ignore" and not include_ignore:
            continue
        pts = to_pixels(z["points"], w, h)
        col = COLOURS.get(z["kind"], COLOURS["other"])
        cv2.polylines(out, [pts], True, col, thick * (2 if z["name"] == highlight else 1))
        x, y = int(pts[:, 0].min()) + 6, int(pts[:, 1].min()) + int(28 * font)
        label = z["name"].upper()
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font, 2)
        cv2.rectangle(out, (x - 4, y - th - 6), (x + tw + 4, y + 6), (0, 0, 0), -1)
        cv2.putText(out, label, (x, y), cv2.FONT_HERSHEY_SIMPLEX, font, col, 2, cv2.LINE_AA)
    return out
