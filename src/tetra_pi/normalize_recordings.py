"""One-off utility to normalize all archived TETRA recordings."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from .raw_recording import RawRecordingService


def main(argv: list[str] | None = None) -> int:
    data_dir = Path(os.environ.get("TETRA_PI_DATA_DIR", "/var/lib/tetra-pi"))
    database = Path(
        os.environ.get("TETRA_PI_DASHBOARD_DB", str(data_dir / "dashboard.sqlite3"))
    )
    parser = argparse.ArgumentParser(
        description="Normalize stored TETRA recordings from archived raw sources when available."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List source availability without changing any recordings.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )
    service = RawRecordingService(database=database, data_dir=data_dir)
    counts = service.normalize_existing(dry_run=args.dry_run)
    label = "akan diproses" if args.dry_run else "selesai"
    print(
        f"Rakaman {label}: raw={counts['raw']}, mp3-fallback={counts['mp3']}, "
        f"tiada={counts['missing']}, gagal={counts['failed']}"
    )
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
