"""Synthetic shop video for tests and demos (no real camera needed).

    python tools/make_test_video.py out_20261206_100000.mp4 [--seconds 90]

Layout (640x360): bay 1 left half, bay 2 right half of the top 70%, counter
strip at the bottom, on-screen clock in the bottom-right corner.

Timeline:
  10 s - 40 s  red "car" drives into bay 1, a "mechanic" moves around it
  50 s - 70 s  customer moves at the counter
  the clock changes every second the whole time (put an "ignore clock" zone on it)
"""
from __future__ import annotations

import argparse

import cv2
import numpy as np

W, H, FPS = 640, 360, 10


def make(path: str, seconds: int = 90) -> None:
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    rng = np.random.default_rng(0)
    base = np.full((H, W, 3), 110, np.uint8)
    cv2.line(base, (W // 2, 0), (W // 2, int(H * 0.7)), (200, 200, 200), 2)
    cv2.rectangle(base, (0, int(H * 0.7)), (W, H), (90, 90, 90), -1)
    for i in range(seconds * FPS):
        s = i / FPS
        f = cv2.add(base, rng.integers(0, 6, base.shape, dtype=np.uint8))
        if 10 <= s < 40:
            x = int(min(60, -200 + (s - 10) * 130))          # drives in over ~2 s, then parks
            cv2.rectangle(f, (x, 60), (x + 200, 200), (0, 0, 220), -1)
            mx = 270 + int(40 * np.sin(s * 2))
            cv2.circle(f, (mx, 120 + int(30 * np.cos(s * 3))), 14, (0, 230, 230), -1)
        if 50 <= s < 70:
            cx = 200 + int(150 * np.sin(s))
            cv2.circle(f, (cx, 300), 26, (220, 0, 0), -1)
        cv2.putText(f, f"10:{int(s // 60):02d}:{int(s % 60):02d}", (W - 120, H - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        vw.write(f)
    vw.release()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("--seconds", type=int, default=90)
    a = p.parse_args()
    make(a.out, a.seconds)
    print("wrote", a.out)
