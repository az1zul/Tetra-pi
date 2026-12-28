"""Hourly, event-only receiver synchronization log.

The raw ``tetra-rx`` console is noisy and grows without bound. This module keeps
only the timestamps and kinds of synchronization events so the dashboard can
report lock state without retaining decoder output or decoded frames.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Callable, TextIO

from .receiver_events import classify_receiver_line

SYNC_TIMEOUT_SECONDS = 15.0
SYNC_EVENT_KINDS = frozenset({"sync", "lost"})
_TAIL_READ_BYTES = 64 * 1024


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _hour_bucket(value: datetime) -> datetime:
    return _as_utc(value).replace(minute=0, second=0, microsecond=0)


@dataclass(frozen=True)
class ReceiverSyncEvent:
    occurred_at: datetime
    kind: str
    path: Path


def classify_sync_event(line: str) -> str | None:
    """Return only the event kinds retained by ``receiver-sync.log``."""
    classification = classify_receiver_line(line)
    return classification if classification in SYNC_EVENT_KINDS else None


def _read_tail_events(path: Path) -> list[ReceiverSyncEvent]:
    """Read valid events from the bounded tail of one log file."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            offset = max(0, size - _TAIL_READ_BYTES)
            handle.seek(offset)
            data = handle.read()
    except OSError:
        return []

    lines = data.splitlines()
    if offset and lines:
        # The first line may have started before the bounded tail window.
        lines = lines[1:]

    events: list[ReceiverSyncEvent] = []
    for raw_line in lines:
        try:
            line = raw_line.decode("utf-8")
        except UnicodeDecodeError:
            continue
        timestamp, separator, kind = line.partition("\t")
        if not separator or kind not in SYNC_EVENT_KINDS:
            continue
        try:
            occurred_at = _as_utc(datetime.fromisoformat(timestamp))
        except ValueError:
            continue
        events.append(ReceiverSyncEvent(occurred_at, kind, path))
    return events


def _latest_events(
    path: Path,
) -> tuple[dict[str, ReceiverSyncEvent], bool, ReceiverSyncEvent | None]:
    """Return the latest event of each kind from the active file and archive."""
    latest: dict[str, ReceiverSyncEvent] = {}
    available = False
    newest: ReceiverSyncEvent | None = None
    archive = path.with_name(path.name + ".1")
    for candidate in (path, archive):
        if not candidate.is_file():
            continue
        available = True
        for event in reversed(_read_tail_events(candidate)):
            if newest is None:
                newest = event
            latest.setdefault(event.kind, event)
        if len(latest) == len(SYNC_EVENT_KINDS):
            break
    return latest, available, newest


class ReceiverSyncLog:
    """Write filtered sync events and keep one previous hourly archive.

    Rotation is event-driven: the first event in a new UTC hour moves the active
    file to ``receiver-sync.log.1`` and replaces any older archive. If no event
    arrives, the old file remains visible so the dashboard naturally reports it
    as stale instead of losing its last observation.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        now: Callable[[], datetime] = _utc_now,
        heartbeat_interval_seconds: float = 1.0,
    ) -> None:
        self.path = Path(path)
        self.archive_path = self.path.with_name(self.path.name + ".1")
        self._now = now
        self._handle: TextIO | None = None
        self._current_hour: datetime | None = None
        self._heartbeat_interval = max(0.0, float(heartbeat_interval_seconds))
        self._last_written_kind: str | None = None
        self._last_written_at: datetime | None = None

    def _open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a", encoding="utf-8", newline="\n")

    def _rotate(self) -> None:
        self.close()
        if self.path.exists():
            os.replace(self.path, self.archive_path)
        self._open()

    def record_line(self, line: str, *, at: datetime | None = None) -> bool:
        """Write a recognized transition or at most one same-kind heartbeat per second."""
        kind = classify_sync_event(line)
        if kind is None:
            return False
        occurred_at = _as_utc(self._now() if at is None else at)
        if self._last_written_at is not None and self._last_written_kind == kind:
            elapsed = (occurred_at - self._last_written_at).total_seconds()
            if 0 <= elapsed < self._heartbeat_interval:
                return False
        self.write_event(kind, at=occurred_at)
        return True

    def write_event(self, kind: str, *, at: datetime | None = None) -> None:
        if kind not in SYNC_EVENT_KINDS:
            raise ValueError(f"Unsupported receiver sync event: {kind!r}")
        occurred_at = _as_utc(self._now() if at is None else at)
        bucket = _hour_bucket(occurred_at)

        if self._handle is None:
            self._open()
            active_events = _read_tail_events(self.path)
            if active_events:
                self._current_hour = _hour_bucket(active_events[-1].occurred_at)
            else:
                self._current_hour = bucket

        if self._current_hour is None:
            self._current_hour = bucket
        elif bucket > self._current_hour:
            self._rotate()
            self._current_hour = bucket

        assert self._handle is not None
        timestamp = occurred_at.isoformat(timespec="milliseconds")
        self._handle.write(f"{timestamp}\t{kind}\n")
        self._handle.flush()
        self._last_written_kind = kind
        self._last_written_at = occurred_at

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


def get_receiver_sync_status(
    log_file: str | Path = "/var/lib/tetra-pi/receiver-sync.log",
    *,
    now: datetime | None = None,
    sync_timeout_seconds: float = SYNC_TIMEOUT_SECONDS,
) -> dict[str, object]:
    """Derive lock state solely from recent, filtered receiver sync events."""
    path = Path(log_file)
    latest, available, latest_event = _latest_events(path)
    current_time = _as_utc(now or _utc_now())
    sync_event = latest.get("sync")
    lost_event = latest.get("lost")

    sync_age = (
        max(0.0, (current_time - sync_event.occurred_at).total_seconds())
        if sync_event is not None else None
    )
    event_age = (
        max(0.0, (current_time - latest_event.occurred_at).total_seconds())
        if latest_event is not None else None
    )

    if latest_event is None:
        lock_status = "UNKNOWN"
    elif latest_event.kind == "lost":
        lock_status = "NO LOCK"
    elif sync_age is not None and sync_age <= sync_timeout_seconds:
        lock_status = "LOCKED"
    else:
        lock_status = "STALE"

    return {
        "lock_status": lock_status,
        "last_event": latest_event.kind if latest_event is not None else None,
        "last_event_at": (
            latest_event.occurred_at.isoformat() if latest_event is not None else None
        ),
        "last_sync_at": sync_event.occurred_at.isoformat() if sync_event is not None else None,
        "last_lost_at": lost_event.occurred_at.isoformat() if lost_event is not None else None,
        "sync_age_seconds": round(sync_age, 3) if sync_age is not None else None,
        "event_age_seconds": round(event_age, 3) if event_age is not None else None,
        "sync_timeout_seconds": float(sync_timeout_seconds),
        "source_log_available": available,
        "source_log_path": str(path),
        "observed_log_path": str(latest_event.path) if latest_event is not None else None,
    }
