from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
import tempfile
import unittest

from tetra_pi.dashboard_db import (
    export_ttt_records,
    get_radio_context,
    import_ttt_records,
    initialize_database,
    list_groups,
    set_groups_recording,
    upsert_group,
)


class GroupDatabaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = self.root / "dashboard.sqlite3"
        initialize_database(self.database)

    def test_existing_groups_backfill_last_seen_from_calls(self):
        upsert_group(
            self.database, gssi="90611", mcc="502", mnc="321", label="ATC-OPS"
        )
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                """
                INSERT INTO calls(gssi, mcc, mnc, started_at, state)
                VALUES ('90611', '502', '321', '2026-12-28T18:37:36', 'released')
                """
            )
        initialize_database(self.database)
        group = list_groups(self.database)[0]
        self.assertEqual(group["last_seen"], "2026-12-28T18:37:36")
        self.assertIsNone(group["first_seen"])
        self.assertFalse(group["is_new"])

    def test_new_indicator_uses_first_seen_local_calendar_day(self):
        upsert_group(self.database, gssi="99999", mcc="502", mnc="321")
        today = date.today().isoformat()
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                "UPDATE groups SET first_seen=?, last_seen=? WHERE gssi='99999'",
                (today + "T00:00:01", today + "T00:00:01"),
            )
        self.assertTrue(list_groups(self.database)[0]["is_new"])

    def test_batch_recording_selects_and_clears_groups(self):
        for gssi in ("51004", "90611", "90631"):
            upsert_group(self.database, gssi=gssi, mcc="502", mnc="321")
        self.assertEqual(
            set_groups_recording(
                self.database, gssis=["51004", "90611", "51004"], enabled=True
            ),
            2,
        )
        state = {group["gssi"]: group["rec"] for group in list_groups(self.database)}
        self.assertEqual(state, {"51004": 1, "90611": 1, "90631": 0})

        self.assertEqual(
            set_groups_recording(self.database, gssis=["51004"], enabled=False),
            1,
        )
        state = {group["gssi"]: group["rec"] for group in list_groups(self.database)}
        self.assertEqual(state, {"51004": 0, "90611": 1, "90631": 0})

    def test_ttt_gssi_import_export_keeps_six_column_format(self):
        source = (
            "51004;502;321;;0;True\n"
            "90611;502;321;ATC-OPS;2;True\n"
            "90631;502;321;AFRS;8;False\n"
        )
        import_ttt_records(self.database, gssi_text=source)
        exported = export_ttt_records(self.database)["TETRA_GSSI.txt"]
        self.assertEqual(exported, source)

    def test_radio_context_returns_frequencies_and_latest_call_encryption(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                """
                UPDATE telive_network_context
                SET mcc='502', mnc='156', downlink_frequency=394400000,
                    uplink_frequency=384400000, encryption_option=2
                WHERE context_id=1
                """
            )
            connection.execute(
                """
                INSERT INTO calls(started_at, ended_at, state, gssi, encrypted)
                VALUES ('2026-12-28T21:07:45', '2026-12-28T21:07:57', 'released', '90631', 0)
                """
            )
        context = get_radio_context(self.database)
        self.assertEqual(context["network"]["downlink_frequency"], 394400000)
        self.assertEqual(context["network"]["uplink_frequency"], 384400000)
        self.assertEqual(context["network"]["air_encryption"], "ENCRYPTED")
        self.assertEqual(context["latest_call"]["encrypted"], False)
        self.assertEqual(context["latest_call"]["gssi"], "90631")


if __name__ == "__main__":
    unittest.main()
