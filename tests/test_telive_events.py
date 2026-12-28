import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

from tetra_pi.dashboard_db import initialize_database, upsert_group
from tetra_pi.db_maintenance import compact_database
from tetra_pi.telive_events import TeliveLogCollector


class CallOnlyCollectorTests(unittest.TestCase):
    def test_collector_stores_calls_and_network_context_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "dashboard.sqlite3"
            log = root / "telive.log"
            initialize_database(database)
            upsert_group(
                database, gssi="90611", mcc="502", mnc="321", label="Test group"
            )
            log.write_text(
                "20261227 00:18:10 FUNC: NETINFO1 RX:1 MCC:01f6 MNC:0141 DLF:428118750 ULF:418118750 CRYPT:2\n"
                "20261227 00:18:16 FUNC: DSETUPDEC RX:1 IDX:35 CID:42 SSI:00090611 TN:2\n"
                "20261227 00:18:29 FUNC: D-RELEASE RX:1 IDX:000 SSI:00090611 TN:2\n",
                encoding="utf-8",
            )

            collector = TeliveLogCollector(database, log)
            self.assertEqual(collector.poll_once(), 2)
            self.assertEqual(collector.poll_once(), 0)

            with closing(sqlite3.connect(database)) as connection:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                self.assertNotIn("decoded_frames", tables)
                self.assertNotIn("telive_processed_events", tables)
                row = connection.execute(
                    "SELECT gssi, mcc, mnc, timeslot, state FROM calls"
                ).fetchone()
                self.assertEqual(row, ("90611", "502", "321", 2, "released"))
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM calls").fetchone()[0], 1
                )
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM recording_groups").fetchone()[0],
                    0,
                )
                context = connection.execute(
                    """
                    SELECT mcc, mnc, downlink_frequency, uplink_frequency, encryption_option
                    FROM telive_network_context WHERE context_id=1
                    """
                ).fetchone()
                self.assertEqual(context, ("502", "321", 428118750, 418118750, 2))

    def test_dsetup_auto_adds_unknown_group_and_updates_last_seen(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "dashboard.sqlite3"
            log = root / "telive.log"
            initialize_database(database, mcc_text="502;Malaysia\n")
            log.write_text(
                "20261228 20:00:00 FUNC:NETINFO1 RX:1 MCC:01f6 MNC:0141 DLF:428118750\n"
                "20261228 20:00:10 FUNC:D-CONNECT SSI:01313017 IDX:011 IDT:6 ENCR:0 TN:1 RX:1\n"
                "20261228 20:00:10 FUNC:D-SETUP SSI:00090699 IDX:011 IDT:6 ENCR:0 TN:1 RX:1\n"
                "20261228 20:00:15 FUNC:D-SETUP SSI:00090699 IDX:011 IDT:6 ENCR:0 TN:1 RX:1\n"
                "20261228 20:00:20 FUNC:D-RELEASE SSI:00090699 IDX:000 TN:1 RX:1\n",
                encoding="utf-8",
            )

            collector = TeliveLogCollector(database, log)
            self.assertEqual(collector.poll_once(), 4)

            with closing(sqlite3.connect(database)) as connection:
                group = connection.execute(
                    """
                    SELECT gssi, mcc, mnc, label, priority, lockout_skip,
                           first_seen, last_seen
                    FROM groups WHERE gssi='90699'
                    """
                ).fetchone()
                self.assertEqual(
                    group,
                    (
                        "90699", "502", "321", "", 0, 0,
                        "2026-12-28T20:00:10", "2026-12-28T20:00:15",
                    ),
                )
                call = connection.execute(
                    """
                    SELECT call_type, gssi, raw_ssi_1, raw_ssi_2, state
                    FROM calls WHERE source_call_id='RX1-IDX11'
                    """
                ).fetchone()
                self.assertEqual(
                    call, ("group", "90699", "1313017", "90699", "released")
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT gssi FROM recording_groups"
                    ).fetchall(),
                    [("90699",)],
                )

    def test_dconnect_issi_is_not_auto_added_as_a_group(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "dashboard.sqlite3"
            log = root / "telive.log"
            initialize_database(database, mcc_text="502;Malaysia\n")
            log.write_text(
                "20261228 20:00:00 FUNC:NETINFO1 RX:1 MCC:01f6 MNC:0141 DLF:428118750\n"
                "20261228 20:00:10 FUNC:D-CONNECT SSI:01313017 IDX:011 IDT:6 ENCR:0 TN:1 RX:1\n",
                encoding="utf-8",
            )
            self.assertEqual(TeliveLogCollector(database, log).poll_once(), 1)
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM groups").fetchone()[0], 0
                )

    def test_compaction_keeps_calls_and_removes_raw_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "dashboard.sqlite3"
            initialize_database(database)
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute(
                    "INSERT INTO calls(source_call_id, call_type, started_at, state) "
                    "VALUES ('call-1', 'group', '2026-12-27T00:18:16', 'released')"
                )
                connection.execute(
                    "CREATE TABLE decoded_frames(id INTEGER PRIMARY KEY, message TEXT)"
                )
                connection.execute(
                    "INSERT INTO decoded_frames(message) VALUES ('raw signalling')"
                )

            result = compact_database(database)
            self.assertIn("decoded_frames", result["removed_tables"])
            with closing(sqlite3.connect(database)) as connection:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                self.assertNotIn("decoded_frames", tables)
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM calls").fetchone()[0], 1
                )


if __name__ == "__main__":
    unittest.main()
