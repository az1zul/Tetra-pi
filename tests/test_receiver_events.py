from datetime import datetime, timedelta, timezone
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tetra_pi.dashboard_db import initialize_database
from tetra_pi.receiver_events import (
    ReceiverLogCollector,
    classify_receiver_line,
    get_receiver_status,
)


class ReceiverLineTests(unittest.TestCase):
    def test_classifies_known_sync_crc_and_loss_patterns(self):
        self.assertEqual(
            classify_receiver_line("TMB-SAP SYNC CC 000001(0x01) TN 2"),
            "sync",
        )
        self.assertEqual(
            classify_receiver_line("TMV-UNITDATA.ind BSCH CRC=1 SYNC"),
            "sync",
        )
        self.assertEqual(classify_receiver_line("CRC COMP: 0x1d0f OK"), "crc_ok")
        self.assertEqual(classify_receiver_line("CRC COMP: FAIL"), "crc_error")
        self.assertEqual(classify_receiver_line("SYNC LOST"), "lost")
        self.assertIsNone(classify_receiver_line("ordinary receiver diagnostic"))


class ReceiverLogCollectorTests(unittest.TestCase):
    def test_status_reports_receiver_log_availability(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "receiver.log"
            initialize_database(database)

            missing = get_receiver_status(database, log_file=log_file)
            self.assertFalse(missing["source_log_available"])
            self.assertEqual(missing["source_log_path"], str(log_file))

            log_file.touch()
            available = get_receiver_status(database, log_file=log_file)
            self.assertTrue(available["source_log_available"])

    def test_collector_updates_recent_sync_and_crc_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "receiver.log"
            initialize_database(database)
            log_file.write_text(
                "TMB-SAP SYNC CC 000001(0x01) TN 2\n"
                "CRC COMP: 0x1d0f OK\n"
                "CRC COMP: FAIL\n",
                encoding="utf-8",
            )
            collector = ReceiverLogCollector(database, log_file)
            self.assertEqual(collector.poll_once(), 3)
            self.assertEqual(collector.poll_once(), 0)

            status = get_receiver_status(database)
            self.assertEqual(status["lock_status"], "LOCKED")
            self.assertEqual(status["crc_ok_count"], 1)
            self.assertEqual(status["crc_error_count"], 1)
            self.assertIn("TMB-SAP SYNC", status["last_sync_message"])

    def test_stale_sync_is_not_reported_as_locked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            initialize_database(database)
            log_file = root / "receiver.log"
            log_file.touch()
            ReceiverLogCollector(database, log_file).poll_once()
            with sqlite3.connect(database) as connection:
                connection.execute(
                    """
                    UPDATE receiver_monitor_state
                    SET lock_state='LOCKED', last_sync_at=?, updated_at=?
                    WHERE singleton=1
                    """,
                    (
                        (datetime.now(timezone.utc) - timedelta(seconds=40)).isoformat(),
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
            status = get_receiver_status(database)
            self.assertEqual(status["lock_status"], "STALE")

    def test_explicit_sync_loss_takes_precedence_until_new_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "receiver.log"
            initialize_database(database)
            log_file.write_text(
                "TMB-SAP SYNC CC 000001(0x01)\nSYNC LOST\n",
                encoding="utf-8",
            )
            collector = ReceiverLogCollector(database, log_file)
            self.assertEqual(collector.poll_once(), 2)
            self.assertEqual(get_receiver_status(database)["lock_status"], "NO LOCK")
            with log_file.open("a", encoding="utf-8") as handle:
                handle.write("TMB-SAP SYNC CC 000001(0x01)\n")
            self.assertEqual(collector.poll_once(), 1)
            self.assertEqual(get_receiver_status(database)["lock_status"], "LOCKED")

    def test_incomplete_final_line_waits_for_newline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "receiver.log"
            initialize_database(database)
            log_file.write_text("TMB-SAP SYNC", encoding="utf-8")
            collector = ReceiverLogCollector(database, log_file)
            self.assertEqual(collector.poll_once(), 0)
            with log_file.open("a", encoding="utf-8") as handle:
                handle.write("\n")
            self.assertEqual(collector.poll_once(), 1)
            self.assertEqual(get_receiver_status(database)["lock_status"], "LOCKED")


if __name__ == "__main__":
    unittest.main()
