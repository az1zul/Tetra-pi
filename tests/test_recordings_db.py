from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from tetra_pi.dashboard_db import initialize_database


class RecordingMetadataMigrationTests(unittest.TestCase):
    def test_legacy_recordings_table_gains_star_and_comment_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "dashboard.sqlite3"
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute(
                    """
                    CREATE TABLE recordings (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        call_id INTEGER,
                        gssi TEXT,
                        file_path TEXT NOT NULL UNIQUE,
                        format TEXT NOT NULL DEFAULT 'mp3',
                        started_at TEXT,
                        duration_seconds REAL,
                        size_bytes INTEGER,
                        state TEXT NOT NULL DEFAULT 'complete'
                    )
                    """
                )
                connection.execute(
                    "INSERT INTO recordings(file_path, started_at) VALUES ('/tmp/a.mp3', '2026-12-28T20:00:00')"
                )

            initialize_database(database)
            with closing(sqlite3.connect(database)) as connection:
                columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(recordings)")
                }
                self.assertIn("starred", columns)
                self.assertIn("comment", columns)
                row = connection.execute(
                    "SELECT starred, comment FROM recordings"
                ).fetchone()
                self.assertEqual(row, (0, ""))


if __name__ == "__main__":
    unittest.main()
