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
_FUNC = re.compile(r"(?:^|\s)FUNC:\s*(.+?)(?=\s+[A-Z][A-Z0-9_]*:|$)")
_CALL_STATES = {
    "DSETUPDEC": "setup",
    "D-SETUP": "setup",
    "DCONNECTDEC": "connected",
    "D-CONNECT": "connected",
    "DTXGRANTDEC": "active",
    "D-TX GRANTED": "active",
    "D-TX CEASED": "active",
    "D-RELEASE": "released",
}
_GRANT_FUNCTIONS = {"D-TX GRANTED", "D-TX CEASED"}
_DESCRIPTIONS = {
    "DSETUPDEC": "Decoded call setup signalling",
    "D-SETUP": "TETRA call setup",
    "DCONNECTDEC": "Decoded call connection signalling",
    "D-CONNECT": "TETRA call connected",
    "DTXGRANTDEC": "Transmit grant signalling",
    "D-TX GRANTED": "TETRA transmit granted",
    "D-TX CEASED": "TETRA transmit ceased",
    "D-RELEASE": "TETRA call released",
    "SDSDEC": "Short Data Service signalling",
    "NETINFO": "Network information",
    "NETINFO1": "Network information",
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
        """Return Telive CID, or a safe per-receiver usage key when CID is absent."""
        value = self.fields.get("CID")
        if value and value.isdigit() and int(value) > 0:
            return str(int(value))

        if self.function not in _CALL_STATES:
            return None
        receiver = self.fields.get("RX")
        usage = self.fields.get("IDX")
        if (
            receiver and receiver.isdigit()
            and usage and usage.isdigit()
            and int(usage) > 0
        ):
            return f"RX{int(receiver)}-IDX{int(usage)}"
        # Telive may emit D-RELEASE with IDX:000 and no CID. That event
        # cannot safely be tied to one of several calls on the same SSI.
        return None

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
    func_match = _FUNC.search(body)
    function = func_match.group(1).strip() if func_match else fields.get("FUNC", "")
    if not function:
        return None
    fields["FUNC"] = function
    try:
        received = datetime.strptime(
            match.group("date") + " " + match.group("time"),
            "%Y%m%d %H:%M:%S",
        ).isoformat(timespec="seconds")
    except ValueError:
        return None
    return TeliveEvent(received_at=received, function=function, fields=fields, raw=body)


def _network_code_decimal(value: str | None) -> str | None:
    if not value:
        return None
    try:
        # Telive writes network MCC/MNC values as hexadecimal.
        return str(int(value, 16))
    except ValueError:
        return None


def _mcc_decimal(fields: dict[str, str]) -> str | None:
    return _network_code_decimal(fields.get("MCC"))


def _latest_network_context(
    connection: sqlite3.Connection,
) -> tuple[str | None, str | None]:
    row = connection.execute(
        """
        SELECT data FROM decoded_frames
        WHERE frame_type IN ('NETINFO', 'NETINFO1')
        ORDER BY id DESC LIMIT 1
        """
    ).fetchone()
    if row is None:
        return None, None
    try:
        fields = json.loads(row[0] or "{}")
    except (TypeError, json.JSONDecodeError):
        return None, None
    return (
        _network_code_decimal(fields.get("MCC")),
        _network_code_decimal(fields.get("MNC")),
    )


def _latest_downlink_frequency(connection: sqlite3.Connection) -> int | None:
    row = connection.execute(
        """
        SELECT data FROM decoded_frames
        WHERE frame_type IN ('NETINFO', 'NETINFO1', 'FREQINFO1', 'FREQINFO2')
          AND data LIKE '%"DLF"%'
        ORDER BY id DESC LIMIT 1
        """
    ).fetchone()
    if row is None:
        return None
    try:
        fields = json.loads(row[0] or "{}")
        value = fields.get("DLF")
        return int(value) if value is not None and str(value).isdigit() else None
    except (TypeError, ValueError, json.JSONDecodeError):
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
            "TXGRANT", "TN", "MCC", "MNC", "LA", "DLF", "ULF",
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


def _normalise_numeric_id(value: str | None) -> str | None:
    if value is None or not value.isdigit():
        return None
    number = int(value, 10)
    return str(number) if number > 0 else None


def _call_key(event: TeliveEvent) -> str | None:
    """Prefer Telive's receiver-local usage index for consistent correlation."""
    receiver = _normalise_numeric_id(event.fields.get("RX"))
    usage = _normalise_numeric_id(event.fields.get("IDX"))
    if receiver is not None and usage is not None:
        return f"RX{receiver}-IDX{usage}"
    return event.call_id


def _match_group(
    connection: sqlite3.Connection,
    candidates: list[str],
    mcc: str | None,
    mnc: str | None,
) -> tuple[str, str | None, str | None] | None:
    for candidate in candidates:
        if mcc is not None and mnc is not None:
            row = connection.execute(
                """
                SELECT gssi, mcc, mnc FROM groups
                WHERE gssi=? AND mcc=? AND mnc=? LIMIT 1
                """,
                (candidate, mcc, mnc),
            ).fetchone()
        else:
            rows = connection.execute(
                "SELECT gssi, mcc, mnc FROM groups WHERE gssi=? LIMIT 2",
                (candidate,),
            ).fetchall()
            row = rows[0] if len(rows) == 1 else None
        if row is not None:
            return row[0], row[1], row[2]
    return None


def _update_call(connection: sqlite3.Connection, event: TeliveEvent) -> None:
    state = _CALL_STATES.get(event.function)
    call_id = _call_key(event)
    if state is None:
        return

    # D-SETUP/D-CONNECT are carried on the control channel (TN:1); the
    # allocated traffic timeslot is reported on D-TX GRANTED/CEASED and
    # D-RELEASE. Attach those events to the newest matching active call so
    # the TS1-TS4 cards show the real slot instead of collapsing onto TS1.
    if event.function in _GRANT_FUNCTIONS:
        timeslot = _normalise_numeric_id(event.fields.get("TN"))
        grant_ssi = _normalise_numeric_id(
            event.fields.get("SSI") or event.fields.get("SSI2")
        )
        receiver_id = _normalise_numeric_id(event.fields.get("RX"))
        if (
            timeslot in {"1", "2", "3", "4"}
            and grant_ssi
            and receiver_id
        ):
            connection.execute(
                """
                UPDATE calls SET timeslot=?
                WHERE id = (
                    SELECT id FROM calls
                    WHERE receiver_id=? AND state IN ('setup', 'connected', 'active')
                      AND (gssi=? OR raw_ssi_1=? OR raw_ssi_2=?)
                      AND julianday(started_at) <= julianday(?)
                    ORDER BY started_at DESC, id DESC
                    LIMIT 1
                )
                """,
                (
                    int(timeslot), receiver_id,
                    grant_ssi, grant_ssi, grant_ssi,
                    event.received_at,
                ),
            )
        return

    active = None
    if call_id is not None:
        active = connection.execute(
            """
            SELECT id, state, raw_ssi_1, raw_ssi_2, call_type
            FROM calls
            WHERE source_call_id=? AND state IN ('setup', 'connected', 'active')
            ORDER BY started_at DESC LIMIT 1
            """,
            (call_id,),
        ).fetchone()

    if state == "released":
        # D-RELEASE commonly has IDX:000 and a TN different from D-SETUP.
        # Telive repeats identical release lines; lifecycle deduplication below
        # prevents one repeated line from closing several older calls.
        if active is None:
            receiver_id = _normalise_numeric_id(event.fields.get("RX"))
            release_ssi = _normalise_numeric_id(
                event.fields.get("SSI") or event.fields.get("SSI2")
            )
            mcc = _network_code_decimal(event.fields.get("MCC"))
            mnc = _network_code_decimal(event.fields.get("MNC"))
            if mcc is None or mnc is None:
                latest_mcc, latest_mnc = _latest_network_context(connection)
                mcc = mcc or latest_mcc
                mnc = mnc or latest_mnc
            if receiver_id and release_ssi:
                matches = connection.execute(
                    """
                    SELECT id FROM calls
                    WHERE receiver_id=? AND state IN ('setup', 'connected', 'active')
                      AND (gssi=? OR raw_ssi_1=? OR raw_ssi_2=?)
                      AND (? IS NULL OR mcc=?)
                      AND (? IS NULL OR mnc=?)
                      AND julianday(started_at) <= julianday(?)
                      AND julianday(started_at) >= julianday(?, '-120 seconds')
                    ORDER BY started_at DESC, id DESC
                    LIMIT 1
                    """,
                    (
                        receiver_id, release_ssi, release_ssi, release_ssi,
                        mcc, mcc, mnc, mnc,
                        event.received_at, event.received_at,
                    ),
                ).fetchall()
                if matches:
                    active = matches[0]
        if active is not None:
            release_timeslot = _normalise_numeric_id(event.fields.get("TN"))
            if release_timeslot not in {"1", "2", "3", "4"}:
                release_timeslot = None
            connection.execute(
                """
                UPDATE calls SET state='released', ended_at=?, encrypted=?,
                    timeslot=COALESCE(?, timeslot)
                WHERE id=?
                """,
                (
                    event.received_at, int(event.encrypted),
                    int(release_timeslot) if release_timeslot else None,
                    active["id"],
                ),
            )
        return

    if call_id is None:
        return

    # The upstream Telive output emits SSI values in separate D-SETUP and
    # D-CONNECT records. Preserve observation order but do not label either
    # value as caller/callee without a decoded role field.
    identities: list[str] = []
    if active is not None:
        for existing in (active["raw_ssi_1"], active["raw_ssi_2"]):
            normalized = _normalise_numeric_id(existing)
            if normalized and normalized not in identities:
                identities.append(normalized)
    for field_name in ("SSI", "SSI2"):
        normalized = _normalise_numeric_id(event.fields.get(field_name))
        if normalized and normalized not in identities:
            identities.append(normalized)
    identities = identities[:2]
    raw_ssi_1 = identities[0] if identities else None
    raw_ssi_2 = identities[1] if len(identities) > 1 else None

    mcc = _network_code_decimal(event.fields.get("MCC"))
    mnc = _network_code_decimal(event.fields.get("MNC"))
    if mcc is None or mnc is None:
        latest_mcc, latest_mnc = _latest_network_context(connection)
        mcc = mcc or latest_mcc
        mnc = mnc or latest_mnc

    group = _match_group(connection, identities, mcc, mnc)
    gssi = group[0] if group else None
    if group:
        mcc, mnc = group[1], group[2]

    call_type = "group" if gssi else (
        active["call_type"] if active is not None else "signalling"
    )
    receiver_id = _normalise_numeric_id(event.fields.get("RX"))
    usage_id = _normalise_numeric_id(event.fields.get("IDX"))
    address_type = _normalise_numeric_id(event.fields.get("IDT"))
    timeslot = _normalise_numeric_id(event.fields.get("TN"))
    if timeslot is not None and int(timeslot) not in (1, 2, 3, 4):
        timeslot = None
    event_dlf = event.fields.get("DLF")
    main_carrier = (
        int(event_dlf) if event_dlf and event_dlf.isdigit()
        else _latest_downlink_frequency(connection)
    )
    priority = _normalise_numeric_id(
        event.fields.get("PRIO") or event.fields.get("PRIORITY")
    ) or "0"

    if active is not None:
        connection.execute(
            """
            UPDATE calls SET
                state=CASE
                    WHEN state IN ('connected', 'active') AND ?='setup' THEN state
                    ELSE ?
                END,
                encrypted=?,
                receiver_id=COALESCE(?, receiver_id),
                usage_id=COALESCE(?, usage_id),
                address_type=COALESCE(?, address_type),
                timeslot=COALESCE(timeslot, ?),
                raw_ssi_1=COALESCE(?, raw_ssi_1),
                raw_ssi_2=COALESCE(?, raw_ssi_2),
                gssi=COALESCE(?, gssi),
                mcc=COALESCE(?, mcc),
                mnc=COALESCE(?, mnc),
                main_carrier=COALESCE(?, main_carrier),
                call_type=CASE WHEN ?='group' THEN 'group' ELSE call_type END,
                priority=MAX(priority, ?)
            WHERE id=?
            """,
            (
                state, state, int(event.encrypted), receiver_id, usage_id,
                address_type, timeslot, raw_ssi_1, raw_ssi_2, gssi, mcc, mnc,
                main_carrier, call_type, int(priority), active["id"],
            ),
        )
    else:
        connection.execute(
            """
            INSERT INTO calls(
                source_call_id, call_type, started_at, encrypted, state,
                receiver_id, usage_id, address_type, raw_ssi_1, raw_ssi_2,
                gssi, mcc, mnc, timeslot, main_carrier, priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_call_id, started_at) DO UPDATE SET
                call_type=CASE
                    WHEN excluded.call_type='group' THEN 'group'
                    ELSE calls.call_type
                END,
                encrypted=excluded.encrypted,
                state=excluded.state,
                receiver_id=COALESCE(excluded.receiver_id, calls.receiver_id),
                usage_id=COALESCE(excluded.usage_id, calls.usage_id),
                address_type=COALESCE(excluded.address_type, calls.address_type),
                raw_ssi_1=COALESCE(excluded.raw_ssi_1, calls.raw_ssi_1),
                raw_ssi_2=COALESCE(excluded.raw_ssi_2, calls.raw_ssi_2),
                gssi=COALESCE(excluded.gssi, calls.gssi),
                mcc=COALESCE(excluded.mcc, calls.mcc),
                mnc=COALESCE(excluded.mnc, calls.mnc),
                timeslot=COALESCE(excluded.timeslot, calls.timeslot),
                main_carrier=COALESCE(excluded.main_carrier, calls.main_carrier),
                priority=MAX(calls.priority, excluded.priority)
            """,
            (
                call_id, call_type, event.received_at, int(event.encrypted), state,
                receiver_id, usage_id, address_type, raw_ssi_1, raw_ssi_2,
                gssi, mcc, mnc, timeslot, main_carrier, int(priority),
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
        CREATE TABLE IF NOT EXISTS telive_call_backfill_state (
            log_path TEXT PRIMARY KEY,
            completed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS telive_lifecycle_events (
            event_key TEXT PRIMARY KEY,
            processed_at TEXT NOT NULL
        );
        """
    )


def _backfill_calls_from_frames(
    connection: sqlite3.Connection,
    log_path: str,
) -> int:
    """Rebuild missing call rows once from frames already collected by older code."""
    completed = connection.execute(
        "SELECT 1 FROM telive_call_backfill_state WHERE log_path=?",
        (log_path,),
    ).fetchone()
    if completed is not None:
        return 0

    existing_calls = connection.execute(
        "SELECT COUNT(*) FROM calls"
    ).fetchone()[0]
    rebuilt = 0
    if existing_calls == 0:
        rows = connection.execute(
            """
            SELECT received_at, frame_type, data, message
            FROM decoded_frames ORDER BY id
            """
        ).fetchall()
        network_mcc: str | None = None
        network_mnc: str | None = None
        downlink_frequency: str | None = None
        for row in rows:
            frame_type = row["frame_type"] or ""
            try:
                fields = json.loads(row["data"] or "{}")
            except (TypeError, json.JSONDecodeError):
                fields = {}

            if frame_type in {"NETINFO", "NETINFO1"}:
                network_mcc = fields.get("MCC") or network_mcc
                network_mnc = fields.get("MNC") or network_mnc
            if fields.get("DLF") and str(fields["DLF"]).isdigit():
                downlink_frequency = str(fields["DLF"])

            if frame_type not in _CALL_STATES:
                continue
            event_fields = dict(fields)
            if network_mcc:
                event_fields.setdefault("MCC", network_mcc)
            if network_mnc:
                event_fields.setdefault("MNC", network_mnc)
            if downlink_frequency:
                event_fields.setdefault("DLF", downlink_frequency)
            event = TeliveEvent(
                received_at=row["received_at"],
                function=frame_type,
                fields={str(key): str(value) for key, value in event_fields.items()},
                raw=row["message"] or "",
            )
            _update_call(connection, event)
            rebuilt += 1

    connection.execute(
        """
        INSERT INTO telive_call_backfill_state(log_path, completed_at)
        VALUES (?, ?)
        """,
        (log_path, datetime.now().isoformat(timespec="seconds")),
    )
    return rebuilt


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
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout=10000")
            _ensure_collector_tables(connection)
            _backfill_calls_from_frames(connection, log_path)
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
                            if event.function in _CALL_STATES:
                                lifecycle_key = hashlib.sha256(
                                    (event.received_at + "\\0" + event.function + "\\0" +
                                     json.dumps(event.fields, sort_keys=True)).encode("utf-8")
                                ).hexdigest()
                                lifecycle_cursor = connection.execute(
                                    "INSERT OR IGNORE INTO telive_lifecycle_events(event_key, processed_at) VALUES (?, ?)",
                                    (lifecycle_key, event.received_at),
                                )
                                if lifecycle_cursor.rowcount == 1:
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
