"""SQLite data store for the Tetra-pi monitoring dashboard."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from .ttt_compat import (
    GSSIRecord,
    SSIRecord,
    export_gssi,
    export_rec_gssi,
    export_ssi,
    parse_gssi,
    parse_mcc,
    parse_rec_gssi,
    parse_ssi,
)

_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS groups (
    gssi TEXT NOT NULL,
    mcc TEXT NOT NULL,
    mnc TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 0 CHECK(priority BETWEEN 0 AND 9),
    lockout_skip INTEGER NOT NULL DEFAULT 0 CHECK(lockout_skip IN (0, 1)),
    last_seen TEXT,
    PRIMARY KEY (gssi, mcc, mnc)
);

CREATE TABLE IF NOT EXISTS radio_users (
    issi TEXT NOT NULL,
    gssi TEXT NOT NULL,
    mcc TEXT NOT NULL,
    mnc TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    last_seen TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (issi, gssi, mcc, mnc)
);

CREATE INDEX IF NOT EXISTS idx_radio_users_issi ON radio_users(issi);
CREATE INDEX IF NOT EXISTS idx_radio_users_group ON radio_users(gssi, mcc, mnc);

CREATE TABLE IF NOT EXISTS recording_groups (
    gssi TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS mcc_reference (
    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    mcc TEXT NOT NULL,
    label TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_mcc_reference_code ON mcc_reference(mcc);

CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_call_id TEXT,
    call_type TEXT NOT NULL DEFAULT 'unknown',
    receiver_id TEXT,
    usage_id TEXT,
    address_type TEXT,
    raw_ssi_1 TEXT,
    raw_ssi_2 TEXT,
    carrier INTEGER,
    timeslot INTEGER,
    gssi TEXT,
    from_issi TEXT,
    to_issi TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    priority INTEGER NOT NULL DEFAULT 0,
    encrypted INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'active',
    recording_path TEXT,
    UNIQUE(source_call_id, started_at)
);

CREATE INDEX IF NOT EXISTS idx_calls_started_at ON calls(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_calls_gssi ON calls(gssi);

CREATE TABLE IF NOT EXISTS decoded_frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at TEXT NOT NULL,
    frame_number TEXT,
    frame_type TEXT,
    description TEXT,
    message TEXT,
    encrypted INTEGER NOT NULL DEFAULT 0,
    status TEXT,
    data TEXT,
    country TEXT
);

CREATE INDEX IF NOT EXISTS idx_frames_received_at ON decoded_frames(received_at DESC);

CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id INTEGER,
    gssi TEXT,
    file_path TEXT NOT NULL UNIQUE,
    format TEXT NOT NULL DEFAULT 'mp3',
    started_at TEXT,
    duration_seconds REAL,
    size_bytes INTEGER,
    state TEXT NOT NULL DEFAULT 'complete',
    FOREIGN KEY(call_id) REFERENCES calls(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_recordings_gssi ON recordings(gssi);
CREATE INDEX IF NOT EXISTS idx_recordings_started_at ON recordings(started_at DESC);
"""


def _connect(database: str | Path) -> sqlite3.Connection:
    path = Path(database).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection


def initialize_database(
    database: str | Path,
    *,
    mcc_text: str | None = None,
) -> None:
    """Create tables and optionally seed the MCC reference list once."""
    with closing(_connect(database)) as connection:
        connection.executescript(_SCHEMA)
        call_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(calls)").fetchall()
        }
        for column, column_type in (
            ("receiver_id", "TEXT"),
            ("usage_id", "TEXT"),
            ("address_type", "TEXT"),
            ("raw_ssi_1", "TEXT"),
            ("raw_ssi_2", "TEXT"),
        ):
            if column not in call_columns:
                connection.execute(f"ALTER TABLE calls ADD COLUMN {column} {column_type}")
        if mcc_text is not None:
            existing = connection.execute(
                "SELECT COUNT(*) FROM mcc_reference"
            ).fetchone()[0]
            if not existing:
                records = parse_mcc(mcc_text)
                with connection:
                    connection.executemany(
                        "INSERT INTO mcc_reference(mcc, label) VALUES (?, ?)",
                        [(record.mcc, record.label) for record in records],
                    )


def list_groups(database: str | Path) -> list[dict[str, Any]]:
    with closing(_connect(database)) as connection:
        rows = connection.execute(
            """
            SELECT g.gssi, g.mcc, g.mnc, g.label, g.priority,
                   g.lockout_skip, g.last_seen,
                   CASE WHEN r.gssi IS NULL THEN 0 ELSE 1 END AS rec
            FROM groups AS g
            LEFT JOIN recording_groups AS r ON r.gssi = g.gssi
            ORDER BY CAST(g.gssi AS INTEGER), CAST(g.mcc AS INTEGER), CAST(g.mnc AS INTEGER)
            """
        ).fetchall()
        return [dict(row) for row in rows]


def upsert_group(
    database: str | Path,
    *,
    gssi: str,
    mcc: str,
    mnc: str,
    label: str = "",
    priority: int = 0,
    lockout_skip: bool = False,
) -> None:
    with closing(_connect(database)) as connection, connection:
        connection.execute(
            """
            INSERT INTO groups(gssi, mcc, mnc, label, priority, lockout_skip)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(gssi, mcc, mnc) DO UPDATE SET
                label=excluded.label,
                priority=excluded.priority,
                lockout_skip=excluded.lockout_skip
            """,
            (gssi, mcc, mnc, label, priority, int(lockout_skip)),
        )


def delete_group(
    database: str | Path, *, gssi: str, mcc: str, mnc: str
) -> None:
    with closing(_connect(database)) as connection, connection:
        connection.execute(
            "DELETE FROM groups WHERE gssi=? AND mcc=? AND mnc=?",
            (gssi, mcc, mnc),
        )
        remaining = connection.execute(
            "SELECT 1 FROM groups WHERE gssi=? LIMIT 1", (gssi,)
        ).fetchone()
        if remaining is None:
            connection.execute("DELETE FROM recording_groups WHERE gssi=?", (gssi,))


def set_group_recording(
    database: str | Path, *, gssi: str, enabled: bool
) -> None:
    """Set the REC selection by GSSI, matching TTT's one-GSSI-per-line file."""
    with closing(_connect(database)) as connection, connection:
        if enabled:
            connection.execute(
                "INSERT OR IGNORE INTO recording_groups(gssi) VALUES (?)", (gssi,)
            )
        else:
            connection.execute(
                "DELETE FROM recording_groups WHERE gssi=?", (gssi,)
            )


def list_radio_users(database: str | Path) -> list[dict[str, Any]]:
    with closing(_connect(database)) as connection:
        rows = connection.execute(
            """
            SELECT issi, gssi, mcc, mnc, label, last_seen
            FROM radio_users
            ORDER BY CAST(issi AS INTEGER), CAST(gssi AS INTEGER)
            """
        ).fetchall()
        return [dict(row) for row in rows]


def upsert_radio_user(
    database: str | Path,
    *,
    issi: str,
    gssi: str,
    mcc: str,
    mnc: str,
    label: str = "",
    last_seen: str = "",
) -> None:
    with closing(_connect(database)) as connection, connection:
        connection.execute(
            """
            INSERT INTO radio_users(issi, gssi, mcc, mnc, label, last_seen)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(issi, gssi, mcc, mnc) DO UPDATE SET
                label=excluded.label,
                last_seen=excluded.last_seen
            """,
            (issi, gssi, mcc, mnc, label, last_seen),
        )


def delete_radio_user(
    database: str | Path,
    *,
    issi: str,
    gssi: str,
    mcc: str,
    mnc: str,
) -> None:
    with closing(_connect(database)) as connection, connection:
        connection.execute(
            """
            DELETE FROM radio_users
            WHERE issi=? AND gssi=? AND mcc=? AND mnc=?
            """,
            (issi, gssi, mcc, mnc),
        )


def list_recording_gssis(database: str | Path) -> list[str]:
    with closing(_connect(database)) as connection:
        rows = connection.execute(
            "SELECT gssi FROM recording_groups ORDER BY CAST(gssi AS INTEGER)"
        ).fetchall()
        return [row["gssi"] for row in rows]


def list_mcc_names(database: str | Path, mcc: str | None = None) -> list[dict[str, str]]:
    with closing(_connect(database)) as connection:
        if mcc is None:
            rows = connection.execute(
                "SELECT mcc, label FROM mcc_reference ORDER BY CAST(mcc AS INTEGER), row_id"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT mcc, label FROM mcc_reference WHERE mcc=? ORDER BY row_id",
                (mcc,),
            ).fetchall()
        return [{"mcc": row["mcc"], "label": row["label"]} for row in rows]


def import_ttt_records(
    database: str | Path,
    *,
    gssi_text: str | None = None,
    ssi_text: str | None = None,
    rec_gssi_text: str | None = None,
) -> dict[str, int]:
    """Validate all provided text first, then merge it in one DB transaction."""
    groups = parse_gssi(gssi_text) if gssi_text is not None else None
    users = parse_ssi(ssi_text) if ssi_text is not None else None
    rec_gssis = parse_rec_gssi(rec_gssi_text) if rec_gssi_text is not None else None

    with closing(_connect(database)) as connection, connection:
        if groups is not None:
            connection.executemany(
                """
                INSERT INTO groups(gssi, mcc, mnc, label, priority, lockout_skip)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(gssi, mcc, mnc) DO UPDATE SET
                    label=excluded.label,
                    priority=excluded.priority,
                    lockout_skip=excluded.lockout_skip
                """,
                [
                    (r.gssi, r.mcc, r.mnc, r.label, r.priority, int(r.lockout_skip))
                    for r in groups
                ],
            )
        if users is not None:
            connection.executemany(
                """
                INSERT INTO radio_users(issi, gssi, mcc, mnc, label, last_seen)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(issi, gssi, mcc, mnc) DO UPDATE SET
                    label=excluded.label,
                    last_seen=excluded.last_seen
                """,
                [
                    (r.issi, r.gssi, r.mcc, r.mnc, r.label, r.last_seen)
                    for r in users
                ],
            )
        if rec_gssis is not None:
            connection.execute("DELETE FROM recording_groups")
            connection.executemany(
                "INSERT INTO recording_groups(gssi) VALUES (?)",
                [(gssi,) for gssi in rec_gssis],
            )

    return {
        "groups": len(groups or []),
        "users": len(users or []),
        "recording_groups": len(rec_gssis or []),
    }


def export_ttt_records(database: str | Path) -> dict[str, str]:
    """Build TTT-compatible file contents from the database without writing files."""
    with closing(_connect(database)) as connection:
        group_rows = connection.execute(
            """
            SELECT gssi, mcc, mnc, label, priority, lockout_skip
            FROM groups
            """
        ).fetchall()
        user_rows = connection.execute(
            """
            SELECT issi, gssi, mcc, mnc, label, last_seen
            FROM radio_users
            """
        ).fetchall()
    groups = [
        GSSIRecord(
            row["gssi"], row["mcc"], row["mnc"], row["label"],
            int(row["priority"]), bool(row["lockout_skip"]),
        )
        for row in group_rows
    ]
    users = [
        SSIRecord(
            row["issi"], row["gssi"], row["mcc"], row["mnc"],
            row["label"], row["last_seen"],
        )
        for row in user_rows
    ]
    return {
        "TETRA_GSSI.txt": export_gssi(groups),
        "TETRA_SSI.txt": export_ssi(users),
        "TETRA_rec_gssi.txt": export_rec_gssi(list_recording_gssis(database)),
    }
