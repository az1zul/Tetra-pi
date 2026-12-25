from __future__ import annotations

import sqlite3
import tempfile
import unittest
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
