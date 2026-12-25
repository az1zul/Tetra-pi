import unittest
from datetime import datetime

from tetra_pi.timeslot_status import build_timeslot_snapshot


class TimeslotOverviewTests(unittest.TestCase):
    def test_returns_four_slots_and_resolves_group_radio_alias(self):
        rows = [
            {
                "timeslot": 3,
                "state": "connected",
                "started_at": "2026-12-25T19:14:00",
                "source_call_id": "RX1-IDX19",
                "gssi": "90631",
                "gssi_label": "AFRS",
                "raw_ssi_1": "90631",
                "raw_ssi_1_label": "AFRS",
                "raw_ssi_2": "1313017",
                "raw_ssi_2_label": "Watch-1",
                "encrypted": 0,
                "call_type": "group",
            }
        ]

        slots = build_timeslot_snapshot(rows)
        self.assertEqual([slot["timeslot"] for slot in slots], [1, 2, 3, 4])
        self.assertEqual([slot["state"] for slot in slots], ["idle", "idle", "active", "idle"])
        active = slots[2]
        self.assertEqual(active["radio_id"], "1313017")
        self.assertEqual(active["radio_label"], "Watch-1")
        self.assertEqual(active["gssi"], "90631")
        self.assertEqual(active["gssi_label"], "AFRS")
        self.assertFalse(active["encrypted"])

    def test_latest_active_call_wins_for_same_slot(self):
        rows = [
            {
                "timeslot": 1, "state": "connected",
                "started_at": "2026-12-25T19:10:00",
                "source_call_id": "old", "gssi": "90631",
                "raw_ssi_1": "90631", "raw_ssi_2": "1313001",
            },
            {
                "timeslot": 1, "state": "active",
                "started_at": "2026-12-25T19:12:00",
                "source_call_id": "new", "gssi": "90621",
                "raw_ssi_1": "90621", "raw_ssi_2": "1312004",
                "encrypted": 1,
            },
        ]

        slot = build_timeslot_snapshot(rows)[0]
        self.assertEqual(slot["call_id"], "new")
        self.assertEqual(slot["gssi"], "90621")
        self.assertEqual(slot["radio_id"], "1312004")
        self.assertTrue(slot["encrypted"])

    def test_aach_resource_state_is_separate_from_stale_call_identity(self):
        rows = [{
            "timeslot": 2, "state": "connected",
            "started_at": "2026-12-25T19:00:00",
            "last_event_at": "2026-12-25T19:00:00",
            "source_call_id": "RX1-IDX22", "gssi": "90631",
            "raw_ssi_1": "90631", "raw_ssi_2": "1313011",
        }]
        resources = [{
            "receiver_id": "1", "timeslot": 2, "dl_usage": 5, "ul_usage": 1,
            "received_at": "2026-12-25T21:00:00",
        }]
        slots = build_timeslot_snapshot(
            rows, resources,
            now=datetime.fromisoformat("2026-12-25T21:00:05"),
            call_freshness_seconds=180,
        )
        self.assertEqual(slots[1]["state"], "stale")
        self.assertEqual(slots[1]["resource_state"], "traffic")
        self.assertEqual(slots[1]["call_state"], "stale")
        self.assertEqual(slots[1]["gssi"], "90631")

    def test_non_group_call_keeps_peer_as_endpoint_not_guessed_role(self):
        rows = [{
            "timeslot": 2, "state": "setup",
            "started_at": "2026-12-25T19:15:00",
            "source_call_id": "RX1-IDX22", "call_type": "signalling",
            "raw_ssi_1": "1311002", "raw_ssi_1_label": "Aero-1",
            "raw_ssi_2": "1313011", "raw_ssi_2_label": "Rescue 1",
        }]

        slot = build_timeslot_snapshot(rows)[1]
        self.assertEqual(slot["state"], "setup")
        self.assertEqual(slot["radio_id"], "1311002")
        self.assertEqual(slot["radio_label"], "Aero-1")
        self.assertEqual(slot["peer_id"], "1313011")
        self.assertEqual(slot["peer_label"], "Rescue 1")
        self.assertIsNone(slot["gssi"])

    def test_ignores_invalid_slots_and_non_active_calls(self):
        rows = [
            {"timeslot": 0, "state": "active", "started_at": "2026-12-25T19:15:00"},
            {"timeslot": 5, "state": "active", "started_at": "2026-12-25T19:16:00"},
            {"timeslot": 4, "state": "released", "started_at": "2026-12-25T19:17:00"},
        ]

        slots = build_timeslot_snapshot(rows)
        self.assertEqual([slot["state"] for slot in slots], ["idle"] * 4)


if __name__ == "__main__":
    unittest.main()
