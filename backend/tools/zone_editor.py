"""Click-and-draw zone editor that reads and saves a camera's zones through the API.

    export SV_API_URL=http://localhost:8000  SV_API_KEY=...
    python tools/zone_editor.py recordings/20260814_205923_tp01363.mp4 --camera bay_cam --at 00:30

Needs a desktop (it opens a window) and opencv-python (not -headless).

Mouse / keys (shown on screen too):
  left click        add a corner point
  right click/Enter finish the shape, then type its name and press Enter
  Backspace         undo last point (or last letter while typing a name)
  d                 delete the last zone
  [  ]              go back / forward 10 seconds in the video
  {  }              go back / forward 1 minute
  s                 save to the camera (through the API) and close
  q / Esc           close without saving
"""
from __future__ import annotations

import cv2
import numpy as np

import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.frames.zones import draw_zones, kind_from_name, to_relative  # noqa: E402

WINDOW = "Draw zones - see help at top"
HELP = ("click: add point | right-click/Enter: finish | Backspace: undo | d: delete zone | "
        "[ ] -/+10s  { } -/+1min | s: save | q: quit")


def parse_at(text: str | None) -> float:
    """'750', '12:30' or '00:12:30' -> seconds."""
    if not text:
        return 0.0
    parts = [float(p) for p in text.split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


class FrameSource:
    def __init__(self, path: str, at_sec: float = 0.0):
        self.path = path
        img = cv2.imread(path)
        if img is not None:
            self.cap, self.fps, self.duration = None, 0, 0
            self.sec = 0.0
            self.image = img
            return
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise FileNotFoundError(f"Not an image or video: {path}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 25.0
        n = self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        self.duration = n / self.fps if n else 0
        self.sec = 0.0
        self.image = None
        self.seek(at_sec)

    @property
    def is_video(self):
        return self.cap is not None

    def seek(self, sec: float):
        if not self.is_video:
            return
        sec = max(0.0, min(sec, max(0.0, self.duration - 1)))
        self.cap.set(cv2.CAP_PROP_POS_MSEC, sec * 1000)
        ok, img = self.cap.read()
        if ok:
            self.image, self.sec = img, sec


class ZoneEditor:
    """Holds the editing state. Kept separate from the window so it can be tested."""

    def __init__(self, image: np.ndarray, zones: list[dict] | None = None):
        self.image = image
        self.zones = [dict(z) for z in (zones or [])]
        self.points: list[tuple[int, int]] = []     # points of the shape being drawn (image pixels)
        self.naming = False
        self.name = ""
        self.message = ""
        self.done = None        # None while editing, "save" or "quit" when finished

    @property
    def size(self):
        h, w = self.image.shape[:2]
        return w, h

    # --- input -------------------------------------------------------
    def click(self, x: int, y: int):
        if not self.naming:
            self.points.append((x, y))

    def finish_shape(self):
        if len(self.points) < 3:
            self.message = "Need at least 3 points for a zone"
            return
        self.naming, self.name = True, ""
        self.message = "Type a name (e.g. bay 1, counter, ignore road) and press Enter"

    def key(self, k: int):
        if k < 0:
            return
        if self.naming:
            if k in (13, 10):                       # Enter
                name = self.name.strip()
                if not name:
                    self.message = "Name can't be empty"
                    return
                if any(z["name"].lower() == name.lower() for z in self.zones):
                    self.message = f'"{name}" already exists, pick another name'
                    return
                w, h = self.size
                self.zones.append({"name": name, "kind": kind_from_name(name),
                                   "points": to_relative(self.points, w, h)})
                self.message = f'Added "{name}" ({self.zones[-1]["kind"]})'
                self.points, self.naming, self.name = [], False, ""
            elif k == 27:                           # Esc cancels naming
                self.naming, self.name = False, ""
                self.message = "Naming cancelled, shape still open"
            elif k in (8, 127):                     # Backspace
                self.name = self.name[:-1]
            elif 32 <= k < 127:
                self.name += chr(k)
            return

        ch = chr(k) if 0 <= k < 256 else ""
        if k in (13, 10):
            self.finish_shape()
        elif k in (8, 127) or ch == "u":
            if self.points:
                self.points.pop()
        elif ch == "d":
            if self.zones:
                self.message = f'Deleted "{self.zones.pop()["name"]}"'
        elif ch == "s":
            if self.points:
                self.message = "Finish or undo the open shape before saving"
            else:
                self.done = "save"
        elif ch == "q" or k == 27:
            self.done = "quit"

    # --- drawing -----------------------------------------------------
    def render(self, extra_status: str = "") -> np.ndarray:
        out = draw_zones(self.image, self.zones)
        w, h = self.size
        thick = max(2, w // 500)
        if self.points:
            pts = np.array(self.points, np.int32)
            cv2.polylines(out, [pts], self.naming, (0, 255, 0), thick)
            for p in self.points:
                cv2.circle(out, p, thick * 3, (0, 255, 0), -1)
        bar_h = max(28, h // 25)
        font = bar_h / 45
        cv2.rectangle(out, (0, 0), (w, bar_h), (0, 0, 0), -1)
        hf = font * 0.8
        while hf > 0.25 and cv2.getTextSize(HELP, cv2.FONT_HERSHEY_SIMPLEX, hf, 1)[0][0] > w - 16:
            hf -= 0.02
        cv2.putText(out, HELP, (8, int(bar_h * 0.7)), cv2.FONT_HERSHEY_SIMPLEX, hf,
                    (255, 255, 255), 1, cv2.LINE_AA)
        status = f'Name: {self.name}_' if self.naming else self.message
        if extra_status:
            status = f"{extra_status}   {status}"
        cv2.rectangle(out, (0, h - bar_h), (w, h), (0, 0, 0), -1)
        cv2.putText(out, status, (8, h - int(bar_h * 0.3)), cv2.FONT_HERSHEY_SIMPLEX, font,
                    (0, 255, 255), 1, cv2.LINE_AA)
        return out


class Api:
    def __init__(self, url: str, key: str):
        self.c = httpx.Client(base_url=url.rstrip("/"), headers={"X-API-Key": key}, timeout=30)

    def camera_by_name(self, name: str) -> dict:
        cams = self.c.get("/cameras").raise_for_status().json()
        for cam in cams:
            if cam["name"] == name:
                return cam
        raise SystemExit(f"camera {name!r} not found. Known: {', '.join(c['name'] for c in cams) or 'none'}")

    def save_zones(self, camera_id: str, zones: list[dict]) -> dict:
        r = self.c.put(f"/cameras/{camera_id}/zones", json={"zones": zones})
        if r.status_code >= 400:
            raise SystemExit(f"API refused the zones ({r.status_code}): {r.text}")
        return r.json()


def run_editor(source_path: str, camera: str, api: Api, at: str | None = None) -> bool:
    cam = api.camera_by_name(camera)
    src = FrameSource(source_path, parse_at(at))
    ed = ZoneEditor(src.image, cam.get("zones", []))
    w, h = ed.size
    scale = min(1.0, 1400 / w, 850 / h)

    def on_mouse(event, x, y, flags, param):  # noqa: ANN001
        ix, iy = int(x / scale), int(y / scale)
        if event == cv2.EVENT_LBUTTONDOWN:
            ed.click(ix, iy)
        elif event == cv2.EVENT_RBUTTONDOWN:
            ed.finish_shape()

    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(WINDOW, on_mouse)
    while ed.done is None:
        extra = f"[{camera}] video {int(src.sec // 60):02d}:{int(src.sec % 60):02d}" if src.is_video else f"[{camera}]"
        frame = ed.render(extra)
        if scale < 1.0:
            frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
        cv2.imshow(WINDOW, frame)
        k = cv2.waitKey(30)
        if k == -1:
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                ed.done = "quit"
            continue
        k &= 0xFF
        ch = chr(k)
        if not ed.naming and src.is_video and ch in "[]{}":
            src.seek(src.sec + {"[": -10, "]": 10, "{": -60, "}": 60}[ch])
            ed.image = src.image
            continue
        ed.key(k)
    cv2.destroyAllWindows()
    if ed.done != "save":
        print("Closed without saving.")
        return False
    saved = api.save_zones(cam["id"], ed.zones)
    print(f"Saved {len(saved['zones'])} zones for {camera}:")
    for z in saved["zones"]:
        print(f"  - {z['name']} ({z['kind']})")
    ref = f"zones_{camera}.jpg"
    cv2.imwrite(ref, draw_zones(src.image, saved["zones"]))
    print(f"Reference picture: {ref}")
    return True


def main() -> None:
    import argparse
    p = argparse.ArgumentParser(description="Draw zones for a camera and save them through the API")
    p.add_argument("source", help="video file or image from that camera")
    p.add_argument("--camera", required=True, help="camera name as created in the API")
    p.add_argument("--at", help="time in the video to show, e.g. 12:30")
    p.add_argument("--api", default=os.environ.get("SV_API_URL", "http://localhost:8000"))
    p.add_argument("--key", default=os.environ.get("SV_API_KEY", ""))
    a = p.parse_args()
    if not a.key:
        raise SystemExit("set SV_API_KEY or pass --key")
    run_editor(a.source, a.camera, Api(a.api, a.key), a.at)


if __name__ == "__main__":
    main()
