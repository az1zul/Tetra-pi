"""Pure helpers for building the dashboard's four-slot TETRA summary."""

from __future__ import annotations

from typing import Any


def build_timeslot_snapshot(call_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build a four-slot view without inferring caller/callee direction."""
    slots = {
        number: {
            "timeslot": number,
            "state": "idle",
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
            "mcc": None,
            "mnc": None,
        }
        for number in range(1, 5)
    }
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
        slot["gssi"] = call.get("gssi")
        slot["gssi_label"] = call.get("gssi_label")
        slot["call_type"] = call.get("call_type")
        slot["encrypted"] = bool(call.get("encrypted"))
        slot["started_at"] = call.get("started_at")
        slot["call_id"] = call.get("source_call_id")
        slot["mcc"] = call.get("mcc")
        slot["mnc"] = call.get("mnc")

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
