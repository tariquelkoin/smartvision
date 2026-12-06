"""Put video files into storage and fingerprint them (sha256) so the same
file is never processed twice."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from typing import BinaryIO

CHUNK = 4 * 1024 * 1024


class TooLargeError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def save_stream(stream: BinaryIO, videos_dir: Path, original_name: str, max_bytes: int) -> tuple[Path, str, int]:
    """Copy an upload into storage while hashing it. Returns (final path, sha256, size)."""
    videos_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    size = 0
    fd, tmp = tempfile.mkstemp(dir=videos_dir, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := stream.read(CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise TooLargeError(f"upload larger than {max_bytes // (1024 * 1024)} MB")
                h.update(chunk)
                out.write(chunk)
        digest = h.hexdigest()
        final = videos_dir / f"{digest}{Path(original_name).suffix.lower() or '.mp4'}"
        if final.exists():
            os.remove(tmp)
        else:
            os.replace(tmp, final)
        return final, digest, size
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def register_existing(path: Path, videos_dir: Path, copy: bool) -> tuple[Path, str, int]:
    """Use a file already on the server (e.g. a DVR export). Copies it into storage if asked."""
    if not path.is_file():
        raise FileNotFoundError(str(path))
    digest = sha256_file(path)
    size = path.stat().st_size
    if not copy:
        return path.resolve(), digest, size
    videos_dir.mkdir(parents=True, exist_ok=True)
    final = videos_dir / f"{digest}{path.suffix.lower() or '.mp4'}"
    if not final.exists():
        shutil.copy2(path, final)
    return final, digest, size
