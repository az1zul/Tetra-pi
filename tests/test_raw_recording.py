from __future__ import annotations

import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from tetra_pi.raw_recording import RawRecordingService


class RawRecordingServiceTests(unittest.TestCase):
    def test_dashboard_rec_groups_are_atomically_exported_as_allowlist(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "dashboard.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    "CREATE TABLE recording_groups (gssi TEXT PRIMARY KEY)"
                )
                connection.executemany(
                    "INSERT INTO recording_groups(gssi) VALUES (?)",
                    [("51004",), ("90611",), ("bad-value",), ("0",)],
                )

            service = RawRecordingService(database, root)
            service._sync_allowlist()
            allowlist = root / "TETRA_rec_gssi.txt"
            self.assertEqual(allowlist.read_text(encoding="ascii"), "51004\n90611\n")
            self.assertFalse((root / "TETRA_rec_gssi.txt.tmp").exists())

            with sqlite3.connect(database) as connection:
                connection.execute("DELETE FROM recording_groups WHERE gssi='51004'")
            service._sync_allowlist()
            self.assertEqual(allowlist.read_text(encoding="ascii"), "90611\n")

    def test_transcode_failure_keeps_raw_source_without_masking_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "dashboard.sqlite3"
            service = RawRecordingService(database, root)
            service.raw_dir.mkdir()
            service.recordings_dir.mkdir()
            raw_file = service.raw_dir / "gssi-90611_usage-1_cid-42_start-1790000000.raw.ready"
            raw_file.write_bytes(b"\\x00" * 1380)

            with patch.object(
                service, "_decode_raw_to_mp3", side_effect=RuntimeError("decoder failed")
            ):
                with self.assertLogs("tetra_pi.raw_recording", level="ERROR"):
                    service._transcode(raw_file)

            self.assertTrue(raw_file.is_file())
            self.assertEqual(list(service.recordings_dir.iterdir()), [])

    def test_empty_dashboard_selection_produces_empty_fail_closed_allowlist(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "dashboard.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    "CREATE TABLE recording_groups (gssi TEXT PRIMARY KEY)"
                )

            service = RawRecordingService(database, root)
            service._sync_allowlist()
            self.assertEqual((root / "TETRA_rec_gssi.txt").read_text(), "")


if __name__ == "__main__":
    unittest.main()
