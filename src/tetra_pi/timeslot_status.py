"""Pure helpers for building the dashboard's four-slot TETRA summary."""

from __future__ import annotations

from datetime import datetime
from typing import Any


_DL_USAGE = {
    0: "unallocated",
    1: "assigned-control",
    2: "common-control",
    3: "reserved",
}


def _resource_state(value: Any) -> str:
    try:
        usage = int(value)
    except (TypeError, ValueError):
        return "unknown"
    return _DL_USAGE.get(usage, "traffic" if usage > 3 else "unknown")


def _is_fresh(timestamp: Any, now: datetime, seconds: float) -> bool:
    if not timestamp:
        return False
    try:
        observed = datetime.fromisoformat(str(timestamp))
    except ValueError:
        return False
    if observed.tzinfo is not None and now.tzinfo is None:
        now = now.astimezone(observed.tzinfo)
    elif observed.tzinfo is None and now.tzinfo is not None:
        observed = observed.replace(tzinfo=now.tzinfo)
    age = (now - observed).total_seconds()
    return 0 <= age <= seconds


def build_timeslot_snapshot(
    call_rows: list[dict[str, Any]],
    resource_rows: list[dict[str, Any]] | None = None,
    *,
    now: datetime | None = None,
    freshness_seconds: float = 10.0,
    call_freshness_seconds: float | None = None,
) -> list[dict[str, Any]]:
    """Build a four-slot view without inferring caller/callee direction."""
    current_time = now or datetime.now()
    slots = {
        number: {
            "timeslot": number,
            "state": "idle",
            "call_state": "idle",
            "resource_state": "unknown",
            "dl_usage": None,
            "ul_usage": None,
            "resource_updated_at": None,
            "last_event_at": None,
            "end_reason": None,
            "radio_id": None,
            "radio_label": None,
            "peer_id": None,
            "peer_label": None,
            "gssi": None,
            "gssi_label": None,
            "call_type": None,
            "encrypted": False,
            "started_at": None,
            "call_id": None,
        }
        for number in range(1, 5)
    }
    # AACH is resource state only; it never proves call identity.
    for resource in resource_rows or []:
        try:
            number = int(resource.get("timeslot"))
        except (TypeError, ValueError):
            continue
        if number not in slots:
            continue
        slot = slots[number]
        updated_at = resource.get("received_at") or resource.get("updated_at")
        fresh = _is_fresh(updated_at, current_time, freshness_seconds)
        slot["resource_updated_at"] = updated_at
        slot["dl_usage"] = resource.get("dl_usage")
        slot["ul_usage"] = resource.get("ul_usage")
        slot["resource_state"] = (
            _resource_state(resource.get("dl_usage")) if fresh else "unknown"
        )

    active_states = {"setup", "connected", "active"}
    ordered = sorted(
        call_rows,
        key=lambda item: str(item.get("started_at") or ""),
        reverse=True,
    )
    for call in ordered:
        try:
            slot_number = int(call.get("timeslot"))
        except (TypeError, ValueError):
            continue
        if slot_number not in slots or slots[slot_number]["state"] != "idle":
            continue
        if str(call.get("state") or "").lower() not in active_states:
            continue

        slot = slots[slot_number]
        slot["state"] = (
            "setup" if str(call.get("state")).lower() == "setup" else "active"
        )
        last_event_at = call.get("last_event_at") or call.get("started_at")
        if (
            call_freshness_seconds is not None
            and not _is_fresh(last_event_at,current_time,call_freshness_seconds)
        ):
            slot["state"] = "stale"
            slot["end_reason"] = call.get("end_reason") or "release-unconfirmed"
        slot["call_state"] = slot["state"]
        slot["last_event_at"] = last_event_at
        slot["gssi"] = call.get("gssi")
        slot["gssi_label"] = call.get("gssi_label")
        slot["call_type"] = call.get("call_type")
        slot["encrypted"] = bool(call.get("encrypted"))
        slot["started_at"] = call.get("started_at")
        slot["call_id"] = call.get("source_call_id")

        identities = [
            (call.get("raw_ssi_1"), call.get("raw_ssi_1_label")),
            (call.get("raw_ssi_2"), call.get("raw_ssi_2_label")),
        ]
        if slot["gssi"]:
            # The non-GSSI identity is the radio associated with this group
            # call; do not infer direction when the group cannot be identified.
            radio = next(
                (
                    item for item in identities
                    if item[0] and str(item[0]) != str(slot["gssi"])
                ),
                None,
            )
            if radio:
                slot["radio_id"], slot["radio_label"] = radio
        else:
            # For non-group/private signalling retain endpoint order and label
            # the second identity as peer rather than guessing call direction.
            first = next((item for item in identities if item[0]), None)
            if first:
                slot["radio_id"], slot["radio_label"] = first
            remaining = [
                item for item in identities
                if item[0] and (first is None or item[0] != first[0])
            ]
            if remaining:
                slot["peer_id"], slot["peer_label"] = remaining[0]

    return [slots[number] for number in range(1, 5)]
