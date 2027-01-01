"""SQLite data store for the Tetra-pi monitoring dashboard."""

from __future__ import annotations

from contextlib import closing
from datetime import date, datetime
from pathlib import Path
import sqlite3
from typing import Any

from .ttt_compat import (
    GSSIRecord,
    MCCRecord,
    SSIRecord,
    StatusCodeRecord,
    UnknownProtocolRecord,
    export_gssi,
    export_mcc,
    export_rec_gssi,
    export_ssi,
    export_status_codes,
    export_unknown_protocols,
    parse_gssi,
    parse_mcc,
    parse_rec_gssi,
    parse_ssi,
    parse_status_codes,
    parse_unknown_protocols,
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
    first_seen TEXT,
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

CREATE TABLE IF NOT EXISTS status_code_reference (
    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    mcc TEXT NOT NULL,
    mnc TEXT NOT NULL,
    status_code TEXT NOT NULL,
    message TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_status_code_lookup
    ON status_code_reference(mcc, mnc, status_code);

CREATE TABLE IF NOT EXISTS unknown_sds_protocol_reference (
    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    mcc TEXT NOT NULL,
    mnc TEXT NOT NULL,
    protocol_id TEXT NOT NULL,
    binary_parameters TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_unknown_sds_lookup
    ON unknown_sds_protocol_reference(mcc, mnc, protocol_id);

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
    mcc TEXT,
    mnc TEXT,
    main_carrier INTEGER,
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

CREATE TABLE IF NOT EXISTS telive_network_context (
    context_id INTEGER PRIMARY KEY CHECK(context_id=1),
    mcc TEXT,
    mnc TEXT,
    downlink_frequency INTEGER,
    uplink_frequency INTEGER,
    encryption_option INTEGER
);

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
    starred INTEGER NOT NULL DEFAULT 0 CHECK(starred IN (0, 1)),
    comment TEXT NOT NULL DEFAULT '',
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


def _radio_last_seen_rank(value: object) -> tuple[int, float, str]:
    raw = str(value or "").strip()
    if not raw:
        return (0, 0.0, "")
    for pattern in ("%d/%m/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M:%S"):
        try:
            return (2, datetime.strptime(raw, pattern).timestamp(), raw)
        except ValueError:
            pass
    try:
        return (2, datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp(), raw)
    except ValueError:
        return (1, 0.0, raw)


def _synchronize_radio_user_aliases(connection: sqlite3.Connection) -> None:
    rows = connection.execute(
        "SELECT rowid, issi, label, last_seen FROM radio_users ORDER BY rowid"
    ).fetchall()
    canonical: dict[str, tuple[tuple[tuple[int, float, str], int], str]] = {}
    for row in rows:
        label = str(row["label"] or "")
        if not label.strip():
            continue
        issi = str(row["issi"])
        rank = (_radio_last_seen_rank(row["last_seen"]), int(row["rowid"]))
        current = canonical.get(issi)
        if current is None or rank >= current[0]:
            canonical[issi] = (rank, label)
    connection.executemany(
        "UPDATE radio_users SET label=? WHERE issi=?",
        [(label, issi) for issi, (_, label) in canonical.items()],
    )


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
            ("mcc", "TEXT"),
            ("mnc", "TEXT"),
            ("main_carrier", "INTEGER"),
        ):
            if column not in call_columns:
                connection.execute(f"ALTER TABLE calls ADD COLUMN {column} {column_type}")
        group_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(groups)").fetchall()
        }
        with connection:
            for column, column_type in (
                ("last_seen", "TEXT"),
                ("first_seen", "TEXT"),
            ):
                if column not in group_columns:
                    connection.execute(f"ALTER TABLE groups ADD COLUMN {column} {column_type}")
            connection.execute(
                "INSERT OR IGNORE INTO telive_network_context(context_id) VALUES (1)"
            )
            context_columns = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(telive_network_context)"
                ).fetchall()
            }
            for column, column_type in (
                ("downlink_frequency", "INTEGER"),
                ("uplink_frequency", "INTEGER"),
                ("encryption_option", "INTEGER"),
            ):
                if column not in context_columns:
                    connection.execute(
                        f"ALTER TABLE telive_network_context ADD COLUMN {column} {column_type}"
                    )
            recording_columns = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(recordings)"
                ).fetchall()
            }
            for column, column_type in (
                ("starred", "INTEGER NOT NULL DEFAULT 0"),
                ("comment", "TEXT NOT NULL DEFAULT ''"),
            ):
                if column not in recording_columns:
                    connection.execute(
                        f"ALTER TABLE recordings ADD COLUMN {column} {column_type}"
                    )
            # Existing installations have historical calls but never populated
            # groups.last_seen. Recover the newest known observation once.
            connection.execute(
                """
                UPDATE groups AS g
                SET last_seen = (
                    SELECT MAX(c.started_at) FROM calls AS c
                    WHERE c.gssi = g.gssi
                      AND (c.mcc IS NULL OR c.mcc = g.mcc)
                      AND (c.mnc IS NULL OR c.mnc = g.mnc)
                )
                WHERE g.last_seen IS NULL
                """
            )
            _synchronize_radio_user_aliases(connection)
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
                   g.lockout_skip, g.last_seen, g.first_seen,
                   CASE WHEN r.gssi IS NULL THEN 0 ELSE 1 END AS rec
            FROM groups AS g
            LEFT JOIN recording_groups AS r ON r.gssi = g.gssi
            ORDER BY CAST(g.gssi AS INTEGER), CAST(g.mcc AS INTEGER), CAST(g.mnc AS INTEGER)
            """
        ).fetchall()
        today = date.today().isoformat()
        groups = []
        for row in rows:
            group = dict(row)
            group["is_new"] = bool(
                group["first_seen"] and str(group["first_seen"])[:10] == today
            )
            groups.append(group)
        return groups


def get_radio_context(database: str | Path) -> dict[str, Any]:
    """Return latest Telive network context and the newest call encryption state."""
    with closing(_connect(database)) as connection:
        context = connection.execute(
            """
            SELECT mcc, mnc, downlink_frequency, uplink_frequency, encryption_option
            FROM telive_network_context WHERE context_id=1
            """
        ).fetchone()
        latest = connection.execute(
            """
            SELECT started_at, ended_at, state, gssi, encrypted
            FROM calls ORDER BY started_at DESC, id DESC LIMIT 1
            """
        ).fetchone()
    network = dict(context) if context is not None else {}
    option = network.get("encryption_option")
    network["air_encryption"] = (
        "ENCRYPTED" if option == 2 else "CLEAR" if option == 1 else "UNKNOWN"
    )
    latest_call = dict(latest) if latest is not None else None
    if latest_call is not None:
        latest_call["encrypted"] = bool(latest_call["encrypted"])
    return {"network": network, "latest_call": latest_call}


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


def set_groups_recording(
    database: str | Path, *, gssis: list[str], enabled: bool
) -> int:
    """Atomically select or clear REC for a batch of visible GSSIs."""
    unique = sorted({gssi for gssi in gssis if gssi.isdigit()})
    with closing(_connect(database)) as connection, connection:
        if enabled:
            connection.executemany(
                "INSERT OR IGNORE INTO recording_groups(gssi) VALUES (?)",
                [(gssi,) for gssi in unique],
            )
        else:
            connection.executemany(
                "DELETE FROM recording_groups WHERE gssi=?",
                [(gssi,) for gssi in unique],
            )
    return len(unique)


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
        connection.execute(
            "UPDATE radio_users SET label=? WHERE issi=?",
            (label, issi),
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


def validate_ttt_import(
    *,
    gssi_text: str | None = None,
    ssi_text: str | None = None,
    rec_gssi_text: str | None = None,
    mcc_text: str | None = None,
    status_codes_text: str | None = None,
    unknown_protocols_text: str | None = None,
) -> dict[str, int]:
    """Parse every selected TTT file without writing to the database."""
    groups = parse_gssi(gssi_text) if gssi_text is not None else None
    users = parse_ssi(ssi_text) if ssi_text is not None else None
    rec_gssis = parse_rec_gssi(rec_gssi_text) if rec_gssi_text is not None else None
    mcc_records = parse_mcc(mcc_text) if mcc_text is not None else None
    if mcc_records is not None and not mcc_records:
        raise ValueError("TETRA_mcc.txt mesti mengandungi sekurang-kurangnya satu rekod.")
    status_codes = parse_status_codes(status_codes_text) if status_codes_text is not None else None
    unknown_protocols = (
        parse_unknown_protocols(unknown_protocols_text)
        if unknown_protocols_text is not None else None
    )
    if all(value is None for value in (
        groups, users, rec_gssis, mcc_records, status_codes, unknown_protocols
    )):
        raise ValueError("Pilih sekurang-kurangnya satu fail TTT.")
    return {
        "groups": len(groups) if groups is not None else 0,
        "users": len(users) if users is not None else 0,
        "recording_groups": len(rec_gssis) if rec_gssis is not None else 0,
        "mcc": len(mcc_records) if mcc_records is not None else 0,
        "status_codes": len(status_codes) if status_codes is not None else 0,
        "unknown_protocols": len(unknown_protocols) if unknown_protocols is not None else 0,
    }


def import_ttt_records(
    database: str | Path,
    *,
    gssi_text: str | None = None,
    ssi_text: str | None = None,
    rec_gssi_text: str | None = None,
    mcc_text: str | None = None,
    status_codes_text: str | None = None,
    unknown_protocols_text: str | None = None,
) -> dict[str, int]:
    """Validate all selected text first, then apply the complete import atomically."""
    counts = validate_ttt_import(
        gssi_text=gssi_text,
        ssi_text=ssi_text,
        rec_gssi_text=rec_gssi_text,
        mcc_text=mcc_text,
        status_codes_text=status_codes_text,
        unknown_protocols_text=unknown_protocols_text,
    )
    groups = parse_gssi(gssi_text) if gssi_text is not None else None
    users = parse_ssi(ssi_text) if ssi_text is not None else None
    rec_gssis = parse_rec_gssi(rec_gssi_text) if rec_gssi_text is not None else None
    user_aliases: dict[str, str] = {}
    for record in users or []:
        if record.label.strip():
            user_aliases[record.issi] = record.label
        else:
            user_aliases.setdefault(record.issi, "")
    mcc_records = parse_mcc(mcc_text) if mcc_text is not None else None
    status_codes = parse_status_codes(status_codes_text) if status_codes_text is not None else None
    unknown_protocols = (
        parse_unknown_protocols(unknown_protocols_text)
        if unknown_protocols_text is not None else None
    )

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
                    (r.issi, r.gssi, r.mcc, r.mnc, user_aliases[r.issi], r.last_seen)
                    for r in users
                ],
            )
            connection.executemany(
                "UPDATE radio_users SET label=? WHERE issi=?",
                [(label, issi) for issi, label in user_aliases.items()],
            )
        if rec_gssis is not None:
            connection.execute("DELETE FROM recording_groups")
            connection.executemany(
                "INSERT INTO recording_groups(gssi) VALUES (?)",
                [(gssi,) for gssi in rec_gssis],
            )
        if mcc_records is not None:
            connection.execute("DELETE FROM mcc_reference")
            connection.executemany(
                "INSERT INTO mcc_reference(mcc, label) VALUES (?, ?)",
                [(record.mcc, record.label) for record in mcc_records],
            )
        if status_codes is not None:
            connection.execute("DELETE FROM status_code_reference")
            connection.executemany(
                """
                INSERT INTO status_code_reference(mcc, mnc, status_code, message)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (record.mcc, record.mnc, record.status_code, record.message)
                    for record in status_codes
                ],
            )
        if unknown_protocols is not None:
            connection.execute("DELETE FROM unknown_sds_protocol_reference")
            connection.executemany(
                """
                INSERT INTO unknown_sds_protocol_reference(mcc, mnc, protocol_id, binary_parameters)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (record.mcc, record.mnc, record.protocol_id, record.binary_parameters)
                    for record in unknown_protocols
                ],
            )

    return counts


def export_ttt_records(database: str | Path) -> dict[str, str]:
    """Build all managed TTT-compatible text files from SQLite."""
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
        mcc_rows = connection.execute(
            "SELECT mcc, label FROM mcc_reference ORDER BY row_id"
        ).fetchall()
        status_rows = connection.execute(
            """
            SELECT mcc, mnc, status_code, message
            FROM status_code_reference ORDER BY row_id
            """
        ).fetchall()
        unknown_rows = connection.execute(
            """
            SELECT mcc, mnc, protocol_id, binary_parameters
            FROM unknown_sds_protocol_reference ORDER BY row_id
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
    mcc_records = [MCCRecord(row["mcc"], row["label"]) for row in mcc_rows]
    status_codes = [
        StatusCodeRecord(row["mcc"], row["mnc"], row["status_code"], row["message"])
        for row in status_rows
    ]
    unknown_protocols = [
        UnknownProtocolRecord(
            row["mcc"], row["mnc"], row["protocol_id"], row["binary_parameters"]
        )
        for row in unknown_rows
    ]
    return {
        "TETRA_GSSI.txt": export_gssi(groups),
        "TETRA_SSI.txt": export_ssi(users),
        "TETRA_rec_gssi.txt": export_rec_gssi(list_recording_gssis(database)),
        "TETRA_mcc.txt": export_mcc(mcc_records),
        "TETRA_status_codes.txt": export_status_codes(status_codes),
        "TETRA_sds_unknown_protocol.txt": export_unknown_protocols(unknown_protocols),
    }
