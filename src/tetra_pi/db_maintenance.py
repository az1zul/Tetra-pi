"""Compact the dashboard database while preserving calls and user settings."""

from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile

from .dashboard_db import initialize_database
from .telive_events import _ensure_collector_tables

_KEEP_TABLES = (
    "groups",
    "radio_users",
    "recording_groups",
    "mcc_reference",
    "status_code_reference",
    "unknown_sds_protocol_reference",
    "calls",
    "recordings",
    "telive_collector_state",
    "telive_network_context",
    "telive_recent_releases",
)


def compact_database(database: str | Path) -> dict[str, object]:
    """Rebuild the DB from an allow-list; raw frames and dedupe history are omitted."""
    path = Path(database).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)

    original_stat = path.stat()
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".compact", dir=path.parent
    )
    os.close(fd)
    temporary = Path(temporary_name)
    backup = path.with_name(f".{path.name}.precompact-{os.getpid()}")
    counts: dict[str, int] = {}

    try:
        initialize_database(temporary)
        with closing(sqlite3.connect(temporary)) as target:
            target.execute("PRAGMA foreign_keys=ON")
            _ensure_collector_tables(target)
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
                tables = {
                    row[0]
                    for row in source.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                for table in _KEEP_TABLES:
                    if table not in tables:
                        continue
                    if table == "telive_network_context":
                        target.execute("DELETE FROM telive_network_context")
                    columns = [
                        row[1]
                        for row in source.execute(f'PRAGMA table_info("{table}")')
                    ]
                    if not columns:
                        continue
                    quoted = ", ".join(f'"{column}"' for column in columns)
                    rows = source.execute(
                        f'SELECT {quoted} FROM "{table}"'
                    ).fetchall()
                    if rows:
                        target.executemany(
                            f'INSERT INTO "{table}" ({quoted}) VALUES '
                            f'({", ".join("?" for _ in columns)})',
                            rows,
                        )
                    counts[table] = len(rows)
            target.commit()
            check = target.execute("PRAGMA quick_check").fetchone()[0]
            if check != "ok":
                raise sqlite3.DatabaseError(f"compact DB check failed: {check}")

        os.chmod(temporary, stat.S_IMODE(original_stat.st_mode))
        os.replace(path, backup)
        try:
            os.replace(temporary, path)
        except OSError:
            os.replace(backup, path)
            raise

        result = {
            "database": str(path),
            "old_bytes": original_stat.st_size,
            "new_bytes": path.stat().st_size,
            "retained_rows": counts,
            "removed_tables": [
                "decoded_frames",
                "telive_processed_events",
                "telive_lifecycle_events",
                "telive_call_backfill_state",
                "receiver_log_state",
                "receiver_monitor_state",
                "receiver_processed_lines",
            ],
        }
        backup.unlink()
        return result
    finally:
        temporary.unlink(missing_ok=True)
        if backup.exists() and not path.exists():
            os.replace(backup, path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compact Tetra-pi call database")
    parser.add_argument(
        "--database",
        default=os.environ.get(
            "TETRA_PI_DASHBOARD_DB", "/var/lib/tetra-pi/dashboard.sqlite3"
        ),
    )
    args = parser.parse_args()
    print(json.dumps(compact_database(args.database), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
