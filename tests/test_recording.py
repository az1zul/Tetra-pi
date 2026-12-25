import sqlite3
import tempfile
import unittest
from pathlib import Path

from tetra_pi.dashboard_db import initialize_database, set_group_recording, upsert_group
from tetra_pi.recording import (
    RecordingSettings,
    RecordingWorker,
    _parse_source_name,
)


class RecordingSourceNameTests(unittest.TestCase):
    def test_parses_telive_raw_traffic_filename(self):
        parsed = _parse_source_name(
            Path("traffic_20261225_211500_idx29_callid123_90631_1313017_0.out")
        )
        self.assertEqual(parsed["started_at"], "2026-12-25T21:15:00")
        self.assertEqual(parsed["usage_id"], "29")
        self.assertEqual(parsed["call_identifier"], "123")
        self.assertEqual(parsed["ssis"], ["90631", "1313017", "0"])

    def test_rejects_unknown_filename(self):
        self.assertIsNone(_parse_source_name(Path("traffic_29.out")))


class RecordingWorkerTests(unittest.TestCase):
    def make_database(self, root: Path) -> Path:
        database = root / "dashboard.sqlite3"
        initialize_database(database, mcc_text="502;Malaysia\n")
        upsert_group(
            database, gssi="90631", mcc="502", mnc="321", label="AFRS"
        )
        set_group_recording(database, gssi="90631", enabled=True)
        with sqlite3.connect(database) as connection:
            connection.execute(
                """
                INSERT INTO calls(
                    source_call_id,call_type,started_at,last_event_at,state,
                    receiver_id,usage_id,timeslot,gssi,raw_ssi_1,raw_ssi_2,
                    encrypted,call_identifier
                )
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    "RX1-IDX29","group","2026-12-25T21:15:00",
                    "2026-12-25T21:15:23","connected","1","29",1,
                    "90631","90631","1313017",0,"123",
                ),
            )
        return database

    def test_metadata_matches_only_selected_group_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = self.make_database(root)
            settings = RecordingSettings(
                database_path=str(database),
                input_directory=str(root / "in"),
                output_directory=str(root / "recordings"),
            )
            worker = RecordingWorker(settings)
            metadata = worker._metadata({
                "started_at": "2026-12-25T21:15:00",
                "usage_id": "29",
                "call_identifier": "123",
                "ssis": ["90631","1313017","0"],
            })
            self.assertIsNotNone(metadata)
            self.assertEqual(metadata["gssi"], "90631")
            self.assertEqual(metadata["from_issi"], "1313017")
            self.assertEqual(metadata["end_reason"], "uncertain-timeout")

    def test_completed_raw_file_is_archived_as_mp3_after_successful_decode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = self.make_database(root)
            input_dir = root / "in"
            output_dir = root / "recordings"
            input_dir.mkdir()
            output_dir.mkdir()
            raw = input_dir / (
                "traffic_20261225_211500_idx29_callid123_90631_1313017_0.out"
            )
            raw.write_bytes(b"clear-tra-payload")
            worker = RecordingWorker(RecordingSettings(
                database_path=str(database),
                input_directory=str(input_dir),
                output_directory=str(output_dir),
            ))

            def fake_decode(_source: Path, destination: Path) -> None:
                destination.write_bytes(b"ID3" + b"mock-mp3-data" * 64)

            worker._decode_to_mp3 = fake_decode
            self.assertTrue(worker.process_file(raw))
            self.assertFalse(raw.exists())
            mp3_files = list(output_dir.glob("*.mp3"))
            self.assertEqual(len(mp3_files), 1)
            with sqlite3.connect(database) as connection:
                row = connection.execute(
                    """
                    SELECT gssi,format,state,source_file,call_identifier,from_issi,end_reason
                    FROM recordings
                    """
                ).fetchone()
            self.assertEqual(row, (
                "90631","mp3","complete",raw.name,"123","1313017","uncertain-timeout"
            ))

    def test_unselected_raw_file_is_retained_without_archiving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = self.make_database(root)
            # Selection is removed while the completed raw file is waiting.
            set_group_recording(database, gssi="90631", enabled=False)
            input_dir = root / "in"
            output_dir = root / "recordings"
            input_dir.mkdir()
            output_dir.mkdir()
            raw = input_dir / (
                "traffic_20261225_211500_idx29_callid123_90631_1313017_0.out"
            )
            raw.write_bytes(b"clear-tra-payload")
            worker = RecordingWorker(RecordingSettings(
                database_path=str(database),
                input_directory=str(input_dir),
                output_directory=str(output_dir),
            ))
            self.assertFalse(worker.process_file(raw))
            self.assertTrue(raw.exists())
            self.assertEqual(list(output_dir.glob("*.mp3")), [])


if __name__ == "__main__":
    unittest.main()
