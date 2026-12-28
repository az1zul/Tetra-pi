from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from tetra_pi.receiver_sync_log import (
    ReceiverSyncLog,
    classify_sync_event,
    get_receiver_sync_status,
)


def utc(hour: int, minute: int, second: int = 0, millisecond: int = 0) -> datetime:
    return datetime(
        2026, 12, 28, hour, minute, second, millisecond * 1000, tzinfo=timezone.utc
    )


class ReceiverSyncClassificationTests(unittest.TestCase):
    def test_retains_only_sync_and_lost_events(self):
        self.assertEqual(
            classify_sync_event("TMB-SAP SYNC CC 00(0x00) TN 01(1)"), "sync"
        )
        self.assertEqual(classify_sync_event("BSCH CRC OK SYNC"), "sync")
        self.assertEqual(classify_sync_event("Tetra decoder: NO SYNC"), "lost")
        self.assertEqual(classify_sync_event("SYNC LOST after timeout"), "lost")
        self.assertIsNone(classify_sync_event("CRC COMP: 0x1234 OK"))
        self.assertIsNone(classify_sync_event("random decoder output"))


class ReceiverSyncLogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.log_path = self.root / "receiver-sync.log"

    def test_records_timestamp_and_kind_without_raw_decoder_lines(self):
        writer = ReceiverSyncLog(self.log_path)
        self.addCleanup(writer.close)

        first = utc(10, 1, 2, 345)
        second = utc(10, 1, 3, 456)
        self.assertFalse(writer.record_line("CRC COMP: OK raw noise", at=first))
        self.assertTrue(writer.record_line("TMB-SAP SYNC CC 00 TN 01", at=first))
        self.assertTrue(writer.record_line("BSCH lost sync", at=second))

        content = self.log_path.read_text(encoding="utf-8")
        self.assertEqual(
            content.splitlines(),
            [
                "2026-12-28T10:01:02.345+00:00\tsync",
                "2026-12-28T10:01:03.456+00:00\tlost",
            ],
        )
        self.assertNotIn("CRC", content)
        self.assertNotIn("TN 01", content)

    def test_rotates_hourly_with_exactly_one_archive(self):
        first_hour = utc(10, 59, 59, 900)
        second_hour = utc(11, 0, 0, 100)
        third_hour = utc(12, 0, 0, 100)
        archive = self.root / "receiver-sync.log.1"

        writer = ReceiverSyncLog(self.log_path)
        try:
            writer.write_event("sync", at=first_hour - timedelta(seconds=1))
            writer.write_event("sync", at=first_hour)
            writer.write_event("sync", at=second_hour)
            self.assertIn("10:59:58.900", archive.read_text(encoding="utf-8"))
            self.assertNotIn("11:00:00", archive.read_text(encoding="utf-8"))
            self.assertIn("11:00:00", self.log_path.read_text(encoding="utf-8"))
        finally:
            writer.close()

        # A service restart in a later hour must rotate the existing active file,
        # not append into yesterday's data or create receiver-sync.log.2.
        restarted = ReceiverSyncLog(self.log_path)
        try:
            restarted.write_event("lost", at=third_hour)
        finally:
            restarted.close()

        self.assertEqual(
            archive.read_text(encoding="utf-8").splitlines(),
            ["2026-12-28T11:00:00.100+00:00\tsync"],
        )
        self.assertEqual(
            self.log_path.read_text(encoding="utf-8").splitlines(),
            ["2026-12-28T12:00:00.100+00:00\tlost"],
        )
        self.assertEqual(list(self.root.glob("receiver-sync.log.*")), [archive])

    def test_coalesces_same_kind_heartbeat_but_keeps_transitions_immediately(self):
        writer = ReceiverSyncLog(self.log_path, heartbeat_interval_seconds=1.0)
        self.addCleanup(writer.close)
        started = utc(10, 0, 0, 100)

        self.assertTrue(writer.record_line("TMB-SAP SYNC", at=started))
        self.assertFalse(writer.record_line("TMB-SAP SYNC", at=started + timedelta(milliseconds=999)))
        self.assertTrue(writer.record_line("TMB-SAP SYNC", at=started + timedelta(seconds=1)))
        self.assertTrue(writer.record_line("SYNC LOST", at=started + timedelta(seconds=1, milliseconds=10)))
        self.assertTrue(writer.record_line("TMB-SAP SYNC", at=started + timedelta(seconds=1, milliseconds=20)))
        self.assertFalse(writer.record_line("TMB-SAP SYNC", at=started + timedelta(seconds=1, milliseconds=30)))

        kinds = [
            line.split("\t", 1)[1]
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(kinds, ["sync", "sync", "lost", "sync"])

    def test_status_transitions_from_sync_age_and_lost_report(self):
        missing = get_receiver_sync_status(self.log_path, now=utc(10, 0, 10))
        self.assertEqual(missing["lock_status"], "UNKNOWN")
        self.assertFalse(missing["source_log_available"])

        synced_at = utc(10, 0, 0)
        writer = ReceiverSyncLog(self.log_path)
        writer.write_event("sync", at=synced_at)
        writer.close()

        locked = get_receiver_sync_status(self.log_path, now=utc(10, 0, 15))
        self.assertEqual(locked["lock_status"], "LOCKED")
        self.assertEqual(locked["last_event"], "sync")
        self.assertEqual(locked["sync_age_seconds"], 15.0)

        stale = get_receiver_sync_status(self.log_path, now=utc(10, 0, 15, 1))
        self.assertEqual(stale["lock_status"], "STALE")

        writer = ReceiverSyncLog(self.log_path)
        writer.write_event("lost", at=utc(10, 0, 20))
        writer.close()
        unlocked = get_receiver_sync_status(self.log_path, now=utc(10, 0, 21))
        self.assertEqual(unlocked["lock_status"], "NO LOCK")
        self.assertEqual(unlocked["last_event"], "lost")
        self.assertEqual(unlocked["last_sync_at"], "2026-12-28T10:00:00+00:00")
        self.assertEqual(unlocked["last_lost_at"], "2026-12-28T10:00:20+00:00")
        self.assertEqual(unlocked["event_age_seconds"], 1.0)

    def test_lost_report_without_prior_sync_is_no_lock_and_garbage_is_unknown(self):
        self.log_path.write_text("not a sync event\n", encoding="utf-8")
        unknown = get_receiver_sync_status(self.log_path, now=utc(10, 0))
        self.assertEqual(unknown["lock_status"], "UNKNOWN")
        self.assertTrue(unknown["source_log_available"])

        writer = ReceiverSyncLog(self.log_path)
        writer.write_event("lost", at=utc(10, 0))
        writer.close()
        status = get_receiver_sync_status(self.log_path, now=utc(10, 0, 1))
        self.assertEqual(status["lock_status"], "NO LOCK")
        self.assertIsNone(status["sync_age_seconds"])


if __name__ == "__main__":
    unittest.main()
