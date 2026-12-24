"""Incremental Telive signalling-log parser for the Tetra-pi dashboard.

The collector stores raw decoded signalling events and conservative call lifecycle
states. It intentionally does not guess which SSI field is a GSSI/ISSI role.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any

_LINE_PREFIX = re.compile(r"^(?P<date>\d{8}) (?P<time>\d{2}:\d{2}:\d{2}) (?P<body>.*)$")
_FIELD = re.compile(r"(?:^|\s)([A-Z][A-Z0-9_]*):\s*([^\s]+)")
_CALL_STATES = {
    "DSETUPDEC": "setup",
    "D-SETUP": "setup",
    "DCONNECTDEC": "connected",
    "D-CONNECT": "connected",
    "DTXGRANTDEC": "active",
    "D-RELEASE": "released",
}
_DESCRIPTIONS = {
    "DSETUPDEC": "Decoded call setup signalling",
    "D-SETUP": "TETRA call setup",
    "DCONNECTDEC": "Decoded call connection signalling",
    "D-CONNECT": "TETRA call connected",
    "DTXGRANTDEC": "Transmit grant signalling",
    "D-RELEASE": "TETRA call released",
    "SDSDEC": "Short Data Service signalling",
    "NETINFO": "Network information",
    "FREQINFO1": "Frequency information",
    "FREQINFO2": "Frequency information",
    "ENCINFO1": "Encryption information",
}


@dataclass(frozen=True)
class TeliveEvent:
    received_at: str
    function: str
    fields: dict[str, str]
    raw: str

    @property
    def call_id(self) -> str | None:
        value = self.fields.get("CID")
        return value if value and value.isdigit() else None

    @property
    def encrypted(self) -> bool:
        value = self.fields.get("ENCR", "0").strip().casefold()
        if value in {"", "0", "false", "no", "clear", "none", "unknown"}:
            return False
        try:
            numeric = int(value, 16) if value.startswith("0x") else int(value, 10)
        except ValueError:
            return value in {"true", "yes", "crypt", "encrypted"}
        return numeric != 0


def parse_telive_log_line(line: str) -> TeliveEvent | None:
    """Parse one Telive YYYYMMDD timestamp + FUNC/field line."""
    match = _LINE_PREFIX.match(line.strip())
    if not match:
        return None
    body = match.group("body")
    fields = {key: value for key, value in _FIELD.findall(body)}
    function = fields.get("FUNC", "")
    if not function:
        return None
    try:
        received = datetime.strptime(
            match.group("date") + " " + match.group("time"),
            "%Y%m%d %H:%M:%S",
        ).isoformat(timespec="seconds")
    except ValueError:
        return None
    return TeliveEvent(received_at=received, function=function, fields=fields, raw=body)


def _mcc_decimal(fields: dict[str, str]) -> str | None:
    value = fields.get("MCC")
    if not value:
        return None
    try:
        # Telive formats MCC/MNC values as hexadecimal in FREQINFO messages.
        return str(int(value, 16))
    except ValueError:
        return None


def _country_for_mcc(connection: sqlite3.Connection, mcc: str | None) -> str | None:
    if not mcc:
        return None
    rows = connection.execute(
        "SELECT label FROM mcc_reference WHERE mcc=? ORDER BY row_id", (mcc,)
    ).fetchall()
    if not rows:
        return None
    return " / ".join(row[0] for row in rows)


def _insert_frame(connection: sqlite3.Connection, event: TeliveEvent, event_key: str) -> None:
    mcc = _mcc_decimal(event.fields)
    useful = {
        key: event.fields[key]
        for key in (
            "IDT", "SSI", "SSI2", "IDX", "ENCR", "RX", "CID",
            "TXGRANT", "MCC", "MNC", "LA", "DLF", "ULF",
        )
        if key in event.fields
    }
    description = _DESCRIPTIONS.get(event.function, "TETRA decoded signalling")
    summary = "; ".join(f"{key}={value}" for key, value in useful.items())
    connection.execute(
        """
        INSERT INTO decoded_frames(
            received_at, frame_number, frame_type, description, message,
            encrypted, status, data, country
        )
        VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event.received_at,
            event.function,
            description,
            summary or event.raw,
            int(event.encrypted),
            event.fields.get("TXGRANT"),
            json.dumps(useful, ensure_ascii=False, sort_keys=True),
            _country_for_mcc(connection, mcc),
        ),
    )


def _update_call(connection: sqlite3.Connection, event: TeliveEvent) -> None:
    state = _CALL_STATES.get(event.function)
    call_id = event.call_id
    if state is None or call_id is None:
        return

    active = connection.execute(
        """
        SELECT id FROM calls
        WHERE source_call_id=? AND state IN ('setup', 'connected', 'active')
        ORDER BY started_at DESC LIMIT 1
        """,
        (call_id,),
    ).fetchone()

    if state == "released":
        if active is not None:
            connection.execute(
                """
                UPDATE calls SET state='released', ended_at=?, encrypted=?
                WHERE id=?
                """,
                (event.received_at, int(event.encrypted), active[0]),
            )
        return

    if active is not None:
        connection.execute(
            """
            UPDATE calls SET
                state=?,
                encrypted=?,
                receiver_id=COALESCE(?, receiver_id),
                usage_id=COALESCE(?, usage_id),
                address_type=COALESCE(?, address_type),
                raw_ssi_1=COALESCE(?, raw_ssi_1),
                raw_ssi_2=COALESCE(?, raw_ssi_2)
            WHERE id=?
            """,
            (
                state, int(event.encrypted),
                event.fields.get("RX"), event.fields.get("IDX"),
                event.fields.get("IDT"), event.fields.get("SSI"),
                event.fields.get("SSI2"), active[0],
            ),
        )
    else:
        connection.execute(
            """
            INSERT INTO calls(
                source_call_id, call_type, started_at, encrypted, state,
                receiver_id, usage_id, address_type, raw_ssi_1, raw_ssi_2
            )
            VALUES (?, 'signalling', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                call_id, event.received_at, int(event.encrypted), state,
                event.fields.get("RX"), event.fields.get("IDX"),
                event.fields.get("IDT"), event.fields.get("SSI"),
                event.fields.get("SSI2"),
            ),
        )


def _ensure_collector_tables(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS telive_collector_state (
            log_path TEXT PRIMARY KEY,
            inode INTEGER NOT NULL,
            byte_offset INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS telive_processed_events (
            event_key TEXT PRIMARY KEY,
            processed_at TEXT NOT NULL
        );
        """
    )


class TeliveLogCollector:
    """Poll Telive's append-only log and persist unique decoded events."""

    def __init__(
        self,
        database: str | Path,
        log_file: str | Path,
        *,
        poll_interval: float = 0.5,
    ) -> None:
        self.database = Path(database)
        self.log_file = Path(log_file)
        self.poll_interval = max(0.1, poll_interval)
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(
            target=self.run, name="telive-log-collector", daemon=True
        )
        self.thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=timeout)

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.poll_once()
            except (OSError, sqlite3.Error):
                # Dashboard remains available when a log is temporarily absent
                # or locked. The next poll retries from the durable offset.
                pass
            self.stop_event.wait(self.poll_interval)

    def poll_once(self) -> int:
        if not self.log_file.is_file():
            return 0

        stat = self.log_file.stat()
        inode = int(stat.st_ino)
        log_path = str(self.log_file.resolve())
        self.database.parent.mkdir(parents=True, exist_ok=True)
        processed = 0

        with sqlite3.connect(self.database, timeout=10) as connection:
            connection.execute("PRAGMA busy_timeout=10000")
            _ensure_collector_tables(connection)
            state = connection.execute(
                "SELECT inode, byte_offset FROM telive_collector_state WHERE log_path=?",
                (log_path,),
            ).fetchone()
            offset = int(state[1]) if state and int(state[0]) == inode else 0
            if offset > stat.st_size:
                offset = 0

            with self.log_file.open("rb") as handle:
                handle.seek(offset)
                while True:
                    line_start = handle.tell()
                    raw_line = handle.readline()
                    if not raw_line:
                        break
                    if not raw_line.endswith(b"\n"):
                        handle.seek(line_start)
                        break
                    next_offset = handle.tell()
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    event = parse_telive_log_line(line)
                    if event is not None:
                        event_key = hashlib.sha256(
                            (log_path + "\0" + str(inode) + "\0" + str(line_start) +
                             "\0" + line).encode("utf-8", errors="replace")
                        ).hexdigest()
                        cursor = connection.execute(
                            """
                            INSERT OR IGNORE INTO telive_processed_events(event_key, processed_at)
                            VALUES (?, ?)
                            """,
                            (event_key, event.received_at),
                        )
                        if cursor.rowcount == 1:
                            _insert_frame(connection, event, event_key)
                            _update_call(connection, event)
                            processed += 1
                    offset = next_offset

            with connection:
                connection.execute(
                    """
                    INSERT INTO telive_collector_state(log_path, inode, byte_offset, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(log_path) DO UPDATE SET
                        inode=excluded.inode,
                        byte_offset=excluded.byte_offset,
                        updated_at=excluded.updated_at
                    """,
                    (log_path, inode, offset, datetime.now().isoformat(timespec="seconds")),
                )

        return processed
