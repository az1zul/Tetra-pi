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
_FUNCTION = re.compile(r"(?:^|\s)FUNC:(.*?)(?=\s+[A-Z][A-Z0-9_]*:|$)")
_CALL_STATES = {
    "DSETUPDEC": "setup",
    "D-SETUP": "setup",
    "DCONNECTDEC": "connected",
    "D-CONNECT": "connected",
    "DTXGRANTDEC": "active",
    "D-TX GRANTED": "active",
    "DRELEASEDEC": "released",
    "D-RELEASE": "released",
}
_CALL_REUSE_GAP_SECONDS = 180
_DESCRIPTIONS = {
    "DSETUPDEC": "Decoded call setup signalling",
    "D-SETUP": "TETRA call setup",
    "DCONNECTDEC": "Decoded call connection signalling",
    "D-CONNECT": "TETRA call connected",
    "DTXGRANTDEC": "Transmit grant signalling",
    "D-TX GRANTED": "Transmit grant signalling",
    "D-TX CEASED": "Transmission ended",
    "DRELEASEDEC": "TETRA call released",
    "D-RELEASE": "TETRA call released",
    "AACH": "Access assignment / timeslot resource state",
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
    function_match = _FUNCTION.search(body)
    function = function_match.group(1).strip() if function_match else fields.get("FUNC", "")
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
            "TXGRANT", "TXPERM", "ENCC", "T310", "CALLOWN",
            "DCAUSE", "NID", "TN", "DL_USAGE", "UL_USAGE",
            "MCC", "MNC", "LA", "DLF", "ULF",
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


def _call_key(event: TeliveEvent) -> str | None:
    """Return a receiver-local usage key; RX+IDX is not a permanent session ID."""
    receiver = _normalise_numeric_id(event.fields.get("RX"))
    usage = _normalise_numeric_id(event.fields.get("IDX"))
    if receiver is not None and usage is not None:
        return f"RX{receiver}-IDX{usage}"
    return event.call_id


def _event_timeslot(event: TeliveEvent) -> str | None:
    value = _normalise_numeric_id(event.fields.get("TN"))
    return value if value in {"1","2","3","4"} else None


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



def _find_active_usage(
    connection: sqlite3.Connection,
    *,
    receiver_id: str | None,
    usage_id: str | None,
    timeslot: str | None,
) -> sqlite3.Row | None:
    if not receiver_id or not usage_id:
        return None
    rows = connection.execute(
        """
        SELECT * FROM calls
        WHERE receiver_id=? AND usage_id=?
          AND state IN ('setup','connected','active')
          AND (? IS NULL OR timeslot=? OR timeslot IS NULL)
        ORDER BY started_at DESC LIMIT 2
        """,
        (receiver_id,usage_id,timeslot,timeslot),
    ).fetchall()
    return rows[0] if len(rows)==1 else None


def _find_active_group_on_slot(
    connection: sqlite3.Connection,
    *,
    receiver_id: str | None,
    timeslot: str | None,
    gssi: str | None,
) -> sqlite3.Row | None:
    if not receiver_id or not gssi:
        return None
    rows = connection.execute(
        """
        SELECT * FROM calls
        WHERE receiver_id=?
          AND (? IS NULL OR timeslot=? OR timeslot IS NULL)
          AND state IN ('setup','connected','active')
          AND (gssi=? OR raw_ssi_1=? OR raw_ssi_2=?)
        ORDER BY started_at DESC LIMIT 2
        """,
        (receiver_id,timeslot,timeslot,gssi,gssi,gssi),
    ).fetchall()
    return rows[0] if len(rows)==1 else None


def _mark_call_stale(
    connection: sqlite3.Connection, call: sqlite3.Row, *, reason: str
) -> None:
    connection.execute(
        """
        UPDATE calls
        SET state='stale', end_reason=?,
            ended_at=COALESCE(last_event_at,started_at)
        WHERE id=?
        """,
        (reason,call["id"]),
    )


def _update_aach(connection: sqlite3.Connection, event: TeliveEvent) -> None:
    receiver_id = _normalise_numeric_id(event.fields.get("RX"))
    timeslot = _event_timeslot(event)
    if not receiver_id or not timeslot:
        return
    try:
        dl_usage = int(event.fields["DL_USAGE"]) if "DL_USAGE" in event.fields else None
        ul_usage = int(event.fields["UL_USAGE"]) if "UL_USAGE" in event.fields else None
    except (TypeError,ValueError):
        return
    connection.execute(
        """
        INSERT INTO timeslot_resources(
            receiver_id,timeslot,dl_usage,ul_usage,received_at
        ) VALUES (?,?,?,?,?)
        ON CONFLICT(receiver_id,timeslot) DO UPDATE SET
            dl_usage=excluded.dl_usage,
            ul_usage=excluded.ul_usage,
            received_at=excluded.received_at
        """,
        (receiver_id,timeslot,dl_usage,ul_usage,event.received_at),
    )


def _update_call(connection: sqlite3.Connection, event: TeliveEvent) -> None:
    function = event.function
    if function == "AACH":
        _update_aach(connection,event)
        return

    receiver_id = _normalise_numeric_id(event.fields.get("RX"))
    usage_id = _normalise_numeric_id(event.fields.get("IDX"))
    timeslot = _event_timeslot(event)
    observed_ssi = _normalise_numeric_id(event.fields.get("SSI"))
    call_identifier = _normalise_numeric_id(event.fields.get("CID"))
    call_key = _call_key(event)

    # D-TX CEASED closes the current talkspurt only, never the logical group call.
    if function in {"D-TX CEASED","DTXCEASED"}:
        active = _find_active_usage(
            connection,receiver_id=receiver_id,usage_id=usage_id,timeslot=timeslot
        )
        if active is None:
            active = _find_active_group_on_slot(
                connection,receiver_id=receiver_id,timeslot=timeslot,gssi=observed_ssi
            )
        if active is not None:
            connection.execute(
                "UPDATE calls SET talkspurt_state='idle',last_event_at=? WHERE id=?",
                (event.received_at,active["id"]),
            )
        return

    state = _CALL_STATES.get(function)
    if state is None:
        return

    active = _find_active_usage(
        connection,receiver_id=receiver_id,usage_id=usage_id,timeslot=timeslot
    )

    if state == "released":
        if active is None and receiver_id and call_identifier:
            rows = connection.execute(
                """
                SELECT * FROM calls
                WHERE receiver_id=? AND call_identifier=?
                  AND state IN ('setup','connected','active')
                  AND (? IS NULL OR timeslot=? OR timeslot IS NULL)
                ORDER BY started_at DESC LIMIT 2
                """,
                (receiver_id,call_identifier,timeslot,timeslot),
            ).fetchall()
            active = rows[0] if len(rows)==1 else None
        if active is None:
            active = _find_active_group_on_slot(
                connection,receiver_id=receiver_id,timeslot=timeslot,gssi=observed_ssi
            )
        if active is not None:
            connection.execute(
                """
                UPDATE calls
                SET state='released',ended_at=?,last_event_at=?,encrypted=?,
                    end_reason='d-release',talkspurt_state='idle',disconnect_cause=?
                WHERE id=?
                """,
                (
                    event.received_at,event.received_at,int(event.encrypted),
                    _normalise_numeric_id(event.fields.get("DCAUSE")),active["id"],
                ),
            )
        return

    if not call_key:
        return

    # RX+IDX can be reused. A new D-SETUP after a long signalling gap or with
    # a different CID starts another call-session instance; this is not a
    # hard recording duration limit and never cuts a continuing TRA stream.
    if state == "setup" and active is not None:
        previous_time = active["last_event_at"] or active["started_at"]
        try:
            gap = (
                datetime.fromisoformat(event.received_at)
                - datetime.fromisoformat(str(previous_time))
            ).total_seconds()
        except (TypeError,ValueError):
            gap = 0
        cid_changed = bool(
            call_identifier and active["call_identifier"]
            and str(call_identifier)!=str(active["call_identifier"])
        )
        same_known_cid = bool(
            call_identifier and active["call_identifier"]
            and str(call_identifier) == str(active["call_identifier"])
        )
        if cid_changed or (gap > _CALL_REUSE_GAP_SECONDS and not same_known_cid):
            _mark_call_stale(
                connection,active,
                reason="call-identifier-reused" if cid_changed else "usage-marker-reused",
            )
            active = None

    identities: list[str] = []
    if active is not None:
        for existing in (active["raw_ssi_1"],active["raw_ssi_2"]):
            value = _normalise_numeric_id(existing)
            if value and value not in identities:
                identities.append(value)
    for field_name in ("SSI","SSI2"):
        value = _normalise_numeric_id(event.fields.get(field_name))
        if value and value not in identities:
            identities.append(value)
    identities = identities[:2]
    raw_ssi_1 = identities[0] if identities else None
    raw_ssi_2 = identities[1] if len(identities)>1 else None

    mcc = _network_code_decimal(event.fields.get("MCC"))
    mnc = _network_code_decimal(event.fields.get("MNC"))
    if mcc is None or mnc is None:
        latest_mcc,latest_mnc = _latest_network_context(connection)
        mcc = mcc or latest_mcc
        mnc = mnc or latest_mnc
    group = _match_group(connection,identities,mcc,mnc)
    gssi = group[0] if group else None
    if group:
        mcc,mnc = group[1],group[2]
    call_type = "group" if gssi else (
        active["call_type"] if active is not None else "signalling"
    )
    address_type = _normalise_numeric_id(event.fields.get("IDT"))
    event_dlf = event.fields.get("DLF")
    main_carrier = (
        int(event_dlf) if event_dlf and event_dlf.isdigit()
        else _latest_downlink_frequency(connection)
    )
    priority = _normalise_numeric_id(
        event.fields.get("PRIO") or event.fields.get("PRIORITY")
    ) or "0"
    call_timeout = _normalise_numeric_id(event.fields.get("T310"))
    call_ownership = _normalise_numeric_id(event.fields.get("CALLOWN"))

    if active is not None:
        connection.execute(
            """
            UPDATE calls SET
                state=CASE WHEN state IN ('connected','active') AND ?='setup'
                           THEN state ELSE ? END,
                encrypted=?,receiver_id=COALESCE(?,receiver_id),
                usage_id=COALESCE(?,usage_id),address_type=COALESCE(?,address_type),
                timeslot=COALESCE(?,timeslot),raw_ssi_1=COALESCE(?,raw_ssi_1),
                raw_ssi_2=COALESCE(?,raw_ssi_2),gssi=COALESCE(?,gssi),
                mcc=COALESCE(?,mcc),mnc=COALESCE(?,mnc),
                main_carrier=COALESCE(?,main_carrier),
                call_type=CASE WHEN ?='group' THEN 'group' ELSE call_type END,
                priority=MAX(priority,?),call_identifier=COALESCE(?,call_identifier),
                call_timeout=COALESCE(?,call_timeout),
                call_ownership=COALESCE(?,call_ownership),
                talkspurt_state=CASE WHEN ?='active' THEN 'active' ELSE talkspurt_state END,
                last_event_at=?
            WHERE id=?
            """,
            (
                state,state,int(event.encrypted),receiver_id,usage_id,address_type,
                timeslot,raw_ssi_1,raw_ssi_2,gssi,mcc,mnc,main_carrier,call_type,
                int(priority),call_identifier,call_timeout,call_ownership,state,
                event.received_at,active["id"],
            ),
        )
    else:
        connection.execute(
            """
            INSERT INTO calls(
                source_call_id,call_type,started_at,last_event_at,encrypted,state,
                receiver_id,usage_id,address_type,raw_ssi_1,raw_ssi_2,gssi,mcc,mnc,
                timeslot,main_carrier,priority,call_identifier,call_timeout,
                call_ownership,talkspurt_state
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(source_call_id,started_at) DO UPDATE SET
                call_type=CASE WHEN excluded.call_type='group' THEN 'group' ELSE calls.call_type END,
                encrypted=excluded.encrypted,state=excluded.state,
                last_event_at=excluded.last_event_at,
                receiver_id=COALESCE(excluded.receiver_id,calls.receiver_id),
                usage_id=COALESCE(excluded.usage_id,calls.usage_id),
                address_type=COALESCE(excluded.address_type,calls.address_type),
                raw_ssi_1=COALESCE(excluded.raw_ssi_1,calls.raw_ssi_1),
                raw_ssi_2=COALESCE(excluded.raw_ssi_2,calls.raw_ssi_2),
                gssi=COALESCE(excluded.gssi,calls.gssi),
                mcc=COALESCE(excluded.mcc,calls.mcc),
                mnc=COALESCE(excluded.mnc,calls.mnc),
                timeslot=COALESCE(excluded.timeslot,calls.timeslot),
                main_carrier=COALESCE(excluded.main_carrier,calls.main_carrier),
                priority=MAX(calls.priority,excluded.priority),
                call_identifier=COALESCE(excluded.call_identifier,calls.call_identifier),
                call_timeout=COALESCE(excluded.call_timeout,calls.call_timeout),
                call_ownership=COALESCE(excluded.call_ownership,calls.call_ownership),
                talkspurt_state=COALESCE(excluded.talkspurt_state,calls.talkspurt_state)
            """,
            (
                call_key,call_type,event.received_at,event.received_at,
                int(event.encrypted),state,receiver_id,usage_id,address_type,
                raw_ssi_1,raw_ssi_2,gssi,mcc,mnc,timeslot,main_carrier,
                int(priority),call_identifier,call_timeout,call_ownership,
                "active" if state=="active" else "unknown",
            ),
        )



def _replay_recent_calls_from_frames(
    connection: sqlite3.Connection, log_path: str, *, version: int = 2
) -> int:
    """Replay existing decoded frames once after call-session schema upgrades."""
    current = connection.execute(
        "SELECT version FROM telive_call_rebuild_state WHERE log_path=?",
        (log_path,),
    ).fetchone()
    if current is not None and int(current[0]) >= version:
        return 0
    latest_start = connection.execute("SELECT MAX(started_at) FROM calls").fetchone()[0]
    if latest_start:
        rows = connection.execute(
            """
            SELECT received_at,frame_type,data,message FROM decoded_frames
            WHERE received_at>=? ORDER BY id
            """,
            (latest_start,),
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT received_at,frame_type,data,message FROM decoded_frames ORDER BY id"
        ).fetchall()
    replayed = 0
    for row in rows:
        frame_type = str(row["frame_type"] or "")
        if frame_type not in _CALL_STATES and frame_type not in {"D-TX CEASED","AACH"}:
            continue
        try:
            fields = json.loads(row["data"] or "{}")
        except (TypeError,json.JSONDecodeError):
            fields = {}
        event = TeliveEvent(
            received_at=row["received_at"],
            function=frame_type,
            fields={str(key):str(value) for key,value in fields.items()},
            raw=row["message"] or "",
        )
        _update_call(connection,event)
        replayed += 1
    connection.execute(
        """
        INSERT INTO telive_call_rebuild_state(log_path,version,completed_at)
        VALUES (?,?,?)
        ON CONFLICT(log_path) DO UPDATE SET
            version=excluded.version,completed_at=excluded.completed_at
        """,
        (log_path,version,datetime.now().isoformat(timespec="seconds")),
    )
    return replayed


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
        CREATE TABLE IF NOT EXISTS telive_call_rebuild_state (
            log_path TEXT PRIMARY KEY,
            version INTEGER NOT NULL,
            completed_at TEXT NOT NULL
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
            _replay_recent_calls_from_frames(connection, log_path)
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
