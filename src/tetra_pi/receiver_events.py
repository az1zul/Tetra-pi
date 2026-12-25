"""Receiver log parser for conservative TETRA sync and CRC monitoring."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import sqlite3
import threading
import time


_SYNC_PATTERNS = (
    re.compile(r"\bTMB-SAP\s+SYNC\b", re.IGNORECASE),
    re.compile(r"\bBSCH\b.*\bSYNC\b", re.IGNORECASE),
)
_LOST_PATTERNS = (
    re.compile(r"\b(?:NO\s+SYNC|SYNC\s+LOST|LOST\s+SYNC|UNSYNC)\b", re.IGNORECASE),
)
_CRC_OK = re.compile(r"\bCRC\s+COMP\b.*\bOK\b", re.IGNORECASE)
_CRC_ERROR = re.compile(r"\bCRC\s+COMP\b.*\b(?:ERROR|FAIL|BAD)\b", re.IGNORECASE)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def classify_receiver_line(line: str) -> str | None:
    """Return 'sync', 'lost', 'crc_ok', 'crc_error', or None."""
    if any(pattern.search(line) for pattern in _LOST_PATTERNS):
        return "lost"
    if any(pattern.search(line) for pattern in _SYNC_PATTERNS):
        return "sync"
    if _CRC_OK.search(line):
        return "crc_ok"
    if _CRC_ERROR.search(line):
        return "crc_error"
    return None


def _ensure_receiver_tables(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS receiver_log_state (
            log_path TEXT PRIMARY KEY,
            inode INTEGER NOT NULL,
            byte_offset INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS receiver_monitor_state (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            lock_state TEXT NOT NULL DEFAULT 'NO DATA',
            last_sync_at TEXT,
            last_sync_message TEXT,
            last_lost_at TEXT,
            last_lost_message TEXT,
            crc_ok_count INTEGER NOT NULL DEFAULT 0,
            crc_error_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        INSERT OR IGNORE INTO receiver_monitor_state(singleton, updated_at)
        VALUES (1, '1970-01-01T00:00:00+00:00');
        CREATE TABLE IF NOT EXISTS receiver_processed_lines (
            line_key TEXT PRIMARY KEY,
            processed_at TEXT NOT NULL
        );
        """
    )


class ReceiverLogCollector:
    """Tail receiver.log incrementally and maintain recent sync/CRC telemetry."""

    def __init__(
        self,
        database: str | Path,
        log_file: str | Path,
        *,
        poll_interval: float = 0.5,
        sync_timeout_seconds: float = 15.0,
    ) -> None:
        self.database = Path(database)
        self.log_file = Path(log_file)
        self.poll_interval = max(0.1, poll_interval)
        self.sync_timeout_seconds = max(2.0, sync_timeout_seconds)
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(
            target=self.run, name="receiver-log-collector", daemon=True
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
                # A temporary missing file or database lock is retried at next poll.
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
            _ensure_receiver_tables(connection)
            state = connection.execute(
                "SELECT inode, byte_offset FROM receiver_log_state WHERE log_path=?",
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
                    classification = classify_receiver_line(line)
                    if classification:
                        line_key = hashlib.sha256(
                            (log_path + "\0" + str(inode) + "\0" + str(line_start) +
                             "\0" + line).encode("utf-8", errors="replace")
                        ).hexdigest()
                        cursor = connection.execute(
                            """
                            INSERT OR IGNORE INTO receiver_processed_lines(line_key, processed_at)
                            VALUES (?, ?)
                            """,
                            (line_key, _utc_now()),
                        )
                        if cursor.rowcount == 1:
                            self._apply_line(connection, classification, line)
                            processed += 1
                    offset = next_offset

            with connection:
                connection.execute(
                    """
                    INSERT INTO receiver_log_state(log_path, inode, byte_offset, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(log_path) DO UPDATE SET
                        inode=excluded.inode,
                        byte_offset=excluded.byte_offset,
                        updated_at=excluded.updated_at
                    """,
                    (log_path, inode, offset, _utc_now()),
                )
        return processed

    @staticmethod
    def _apply_line(
        connection: sqlite3.Connection, classification: str, line: str
    ) -> None:
        now = _utc_now()
        if classification == "sync":
            connection.execute(
                """
                UPDATE receiver_monitor_state
                SET lock_state='LOCKED',
                    last_sync_at=?,
                    last_sync_message=?,
                    updated_at=?
                WHERE singleton=1
                """,
                (now, line[-1000:], now),
            )
        elif classification == "lost":
            connection.execute(
                """
                UPDATE receiver_monitor_state
                SET lock_state='NO LOCK',
                    last_lost_at=?,
                    last_lost_message=?,
                    updated_at=?
                WHERE singleton=1
                """,
                (now, line[-1000:], now),
            )
        elif classification == "crc_ok":
            connection.execute(
                """
                UPDATE receiver_monitor_state
                SET crc_ok_count=crc_ok_count+1, updated_at=?
                WHERE singleton=1
                """,
                (now,),
            )
        elif classification == "crc_error":
            connection.execute(
                """
                UPDATE receiver_monitor_state
                SET crc_error_count=crc_error_count+1, updated_at=?
                WHERE singleton=1
                """,
                (now,),
            )


def get_receiver_status(
    database: str | Path,
    *,
    now: datetime | None = None,
    sync_timeout_seconds: float = 15.0,
    log_file: str | Path | None = None,
) -> dict[str, object]:
    """Return LOCKED only for a recent verified sync event; never infer from RSSI."""
    now = now or datetime.now(timezone.utc)
    source_log = Path(log_file).expanduser() if log_file is not None else None
    source_log_available = source_log.is_file() if source_log is not None else None
    with sqlite3.connect(database, timeout=10) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_receiver_tables(connection)
        row = connection.execute(
            "SELECT * FROM receiver_monitor_state WHERE singleton=1"
        ).fetchone()

    if row is None or not row["last_sync_at"]:
        lock_state = "NO DATA"
        sync_age = None
    else:
        try:
            last_sync = datetime.fromisoformat(row["last_sync_at"])
            if last_sync.tzinfo is None:
                last_sync = last_sync.replace(tzinfo=timezone.utc)
            sync_age = max(0.0, (now - last_sync).total_seconds())
        except ValueError:
            sync_age = None
        if row["lock_state"] == "NO LOCK":
            lock_state = "NO LOCK"
        elif sync_age is not None and sync_age <= sync_timeout_seconds:
            lock_state = "LOCKED"
        else:
            lock_state = "STALE"

    return {
        "lock_status": lock_state,
        "last_sync_at": row["last_sync_at"] if row else None,
        "last_sync_message": row["last_sync_message"] if row else None,
        "last_lost_at": row["last_lost_at"] if row else None,
        "last_lost_message": row["last_lost_message"] if row else None,
        "sync_age_seconds": round(sync_age, 1) if sync_age is not None else None,
        "crc_ok_count": int(row["crc_ok_count"]) if row else 0,
        "crc_error_count": int(row["crc_error_count"]) if row else 0,
        "source_log_path": str(source_log) if source_log is not None else None,
        "source_log_available": source_log_available,
    }
