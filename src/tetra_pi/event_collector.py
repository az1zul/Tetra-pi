"""Run call-event ingestion independently from the optional web dashboard."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import signal
import threading

from .dashboard_db import initialize_database
from .telive_events import TeliveLogCollector


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data_dir = Path(os.environ.get("TETRA_PI_DATA_DIR", "/var/lib/tetra-pi"))
    database = Path(
        os.environ.get("TETRA_PI_DASHBOARD_DB", str(data_dir / "dashboard.sqlite3"))
    )
    log_file = Path(os.environ.get("TETRA_PI_TELIVE_LOG", str(data_dir / "telive.log")))
    try:
        interval = max(0.25, float(os.environ.get("TETRA_PI_EVENT_POLL_SECONDS", "1")))
    except ValueError:
        interval = 1.0

    initialize_database(database)
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())

    collector = TeliveLogCollector(database, log_file, poll_interval=interval)
    logging.info("Call collector started; raw decoded frames are not stored.")
    while not stop.is_set():
        try:
            collector.poll_once()
        except Exception as exc:
            logging.error("Call collector poll failed: %s", exc)
        stop.wait(interval)
    logging.info("Call collector stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
