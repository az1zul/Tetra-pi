"""Safe retention for archived Tetra-pi logs.

Only rotated files matching a fixed allow-list are eligible. Active *.log files,
symlinks, and files outside the Tetra-pi data directory are never removed.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time

DEFAULT_DATA_DIR = Path(os.environ.get("TETRA_PI_DATA_DIR", "/var/lib/tetra-pi"))
RETENTION_CHOICES = (1, 2, 3, 7, 30)
LOG_PREFIXES = (
    "receiver.log",
    "telive.log",
    "telive-console.log",
    "audio.log",
    "dashboard.log",
)
ARCHIVE_SUFFIX = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


@dataclass(frozen=True)
class ArchiveCandidate:
    name: str
    path: str
    modified_at: float
    size_bytes: int


def list_archived_logs(
    days: int,
    *,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    now: float | None = None,
) -> list[ArchiveCandidate]:
    """List allow-listed rotated logs older than the selected number of days."""
    if days not in RETENTION_CHOICES:
        raise ValueError(f"days mesti salah satu daripada {RETENTION_CHOICES}.")
    root = Path(data_dir).resolve()
    cutoff = (time.time() if now is None else now) - days * 86400
    results: list[ArchiveCandidate] = []

    if not root.is_dir():
        return results

    for prefix in LOG_PREFIXES:
        for candidate in root.glob(prefix + ".*"):
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                resolved = candidate.resolve(strict=True)
                if resolved.parent != root:
                    continue
                suffix = candidate.name[len(prefix) + 1:]
                if not ARCHIVE_SUFFIX.fullmatch(suffix):
                    continue
                stat = candidate.stat(follow_symlinks=False)
                if stat.st_mtime < cutoff:
                    results.append(
                        ArchiveCandidate(
                            name=candidate.name,
                            path=str(candidate),
                            modified_at=stat.st_mtime,
                            size_bytes=stat.st_size,
                        )
                    )
            except OSError:
                continue

    return sorted(results, key=lambda item: (item.modified_at, item.name))


def purge_archived_logs(
    days: int,
    *,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    now: float | None = None,
) -> dict[str, object]:
    """Delete only files returned by the safe archive selector."""
    candidates = list_archived_logs(days, data_dir=data_dir, now=now)
    deleted: list[str] = []
    errors: list[dict[str, str]] = []
    bytes_deleted = 0

    for item in candidates:
        path = Path(item.path)
        try:
            stat = path.lstat()
            if path.is_symlink() or not path.is_file():
                continue
            path.unlink()
            deleted.append(item.name)
            bytes_deleted += stat.st_size
        except OSError as exc:
            errors.append({"name": item.name, "error": str(exc)})

    return {
        "days": days,
        "deleted_count": len(deleted),
        "bytes_deleted": bytes_deleted,
        "deleted": deleted,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tetra-pi archived log retention")
    parser.add_argument("--days", type=int, choices=RETENTION_CHOICES, default=3)
    parser.add_argument("--execute", action="store_true", help="delete eligible archived logs")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    args = parser.parse_args(argv)

    if args.execute:
        result = purge_archived_logs(args.days, data_dir=args.data_dir)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result["errors"] else 0

    candidates = list_archived_logs(args.days, data_dir=args.data_dir)
    print(json.dumps({
        "days": args.days,
        "candidate_count": len(candidates),
        "bytes": sum(item.size_bytes for item in candidates),
        "files": [item.name for item in candidates],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
