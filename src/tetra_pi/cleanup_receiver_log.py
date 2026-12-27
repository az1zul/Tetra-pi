"""Remove receiver-log files only after their writer has closed them."""

from __future__ import annotations

import logging
import os
from pathlib import Path


def _is_open(path: Path) -> bool:
    identity = path.stat()
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        descriptors = process / "fd"
        try:
            entries = tuple(descriptors.iterdir())
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        for descriptor in entries:
            try:
                opened = descriptor.stat()
            except (FileNotFoundError, PermissionError, ProcessLookupError):
                continue
            if opened.st_dev == identity.st_dev and opened.st_ino == identity.st_ino:
                return True
    return False


def cleanup_receiver_logs(data_dir: str | Path = "/var/lib/tetra-pi") -> list[str]:
    root = Path(data_dir).resolve()
    removed: list[str] = []
    if not root.is_dir():
        return removed
    for path in root.glob("receiver.log*"):
        try:
            if path.is_symlink() or not path.is_file() or path.resolve().parent != root:
                continue
            if _is_open(path):
                logging.info("Keeping active receiver log: %s", path)
                continue
            path.unlink()
            removed.append(path.name)
        except OSError as exc:
            logging.warning("Could not remove %s: %s", path, exc)
    return removed


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data_dir = os.environ.get("TETRA_PI_DATA_DIR", "/var/lib/tetra-pi")
    removed = cleanup_receiver_logs(data_dir)
    logging.info("Removed receiver logs: %s", ", ".join(removed) if removed else "none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
