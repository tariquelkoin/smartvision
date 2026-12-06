"""Worker process: python -m app.workers.main [--once]"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import time

from app.core.config import get_settings
from app.core.db import session_factory
from app.core.logging import setup_logging

from .runner import claim_job, ping_db, run_job

log = logging.getLogger("worker")


def main() -> None:
    p = argparse.ArgumentParser(description="SmartVision worker")
    p.add_argument("--once", action="store_true", help="process queued jobs until the queue is empty, then exit")
    args = p.parse_args()

    settings = get_settings()
    setup_logging(settings.log_level)
    Session_ = session_factory()
    ping_db(Session_)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    stop = False

    def _stop(*_: object) -> None:
        nonlocal stop
        stop = True
        log.info("stopping after the current job")

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("worker %s started (storage %s)", worker_id, settings.storage_dir)

    while not stop:
        job_id = claim_job(Session_, worker_id, settings.job_stale_minutes)
        if job_id is None:
            if args.once:
                break
            time.sleep(settings.worker_poll_seconds)
            continue
        log.info("claimed job %s", job_id)
        run_job(Session_, job_id, settings)
    log.info("worker %s stopped", worker_id)


if __name__ == "__main__":
    main()
