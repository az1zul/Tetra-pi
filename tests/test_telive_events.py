import sqlite3
import tempfile
import unittest
from pathlib import Path

from tetra_pi.dashboard_db import initialize_database
from tetra_pi.telive_events import TeliveLogCollector, parse_telive_log_line


class TeliveEventParserTests(unittest.TestCase):
    def test_parse_timestamp_and_signalling_fields(self):
        event = parse_telive_log_line(
            "20261224 19:42:10 FUNC: DSETUPDEC IDT:6 SSI:90611 SSI2:1311002 IDX:2 ENCR:0 RX:1 CID:123"
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.function, "DSETUPDEC")
        self.assertEqual(event.received_at, "2026-12-24T19:42:10")
        self.assertEqual(event.call_id, "123")
        self.assertFalse(event.encrypted)
        self.assertEqual(event.fields["SSI"], "90611")
        self.assertEqual(event.fields["SSI2"], "1311002")

    def test_encryption_flag_accepts_decimal_hex_and_clear_tokens(self):
        cases = [
            ("ENCR:0", False),
            ("ENCR:0x0", False),
            ("ENCR:1", True),
            ("ENCR:0x1", True),
            ("ENCR:CLEAR", False),
            ("ENCR:Crypt", True),
        ]
        for field, expected in cases:
            with self.subTest(field=field):
                event = parse_telive_log_line(
                    "20261224 19:42:11 FUNC: DTXGRANTDEC " + field + " CID:123"
                )
                self.assertIsNotNone(event)
                self.assertEqual(event.encrypted, expected)

    def test_encrypted_flag_and_malformed_lines(self):
        event = parse_telive_log_line(
            "20261224 19:42:11 FUNC: DTXGRANTDEC IDT:6 SSI:90611 ENCR:1 CID:123"
        )
        self.assertTrue(event.encrypted)
        self.assertIsNone(parse_telive_log_line("not a Telive log line"))
        self.assertIsNone(parse_telive_log_line("20261224 99:99:99 FUNC: DSETUPDEC"))


class TeliveLogCollectorTests(unittest.TestCase):
    def test_collects_unique_frames_and_call_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "telive.log"
            initialize_database(database, mcc_text="502;Malaysia\n")
            log_file.write_text(
                "20261224 19:42:10 FUNC: DSETUPDEC IDT:6 SSI:90611 SSI2:1311002 IDX:2 ENCR:0 RX:1 CID:123 MCC:1F6 MNC:141\n"
                "20261224 19:42:11 FUNC: DCONNECTDEC IDT:6 SSI:90611 SSI2:1311002 IDX:2 ENCR:0 RX:1 CID:123\n"
                "20261224 19:42:12 FUNC: DTXGRANTDEC IDT:6 SSI:90611 IDX:2 ENCR:0 RX:1 CID:123 TXGRANT:0\n"
                "20261224 19:42:19 FUNC: D-RELEASE IDT:6 SSI:90611 IDX:2 ENCR:0 RX:1 CID:123\n",
                encoding="utf-8",
            )
            collector = TeliveLogCollector(database, log_file)
            self.assertEqual(collector.poll_once(), 4)
            self.assertEqual(collector.poll_once(), 0)

            with sqlite3.connect(database) as connection:
                frame_count = connection.execute(
                    "SELECT COUNT(*) FROM decoded_frames"
                ).fetchone()[0]
                call = connection.execute(
                    """
                    SELECT source_call_id, call_type, state, encrypted, started_at, ended_at,
                           raw_ssi_1, raw_ssi_2, usage_id, address_type, receiver_id
                    FROM calls
                    """
                ).fetchone()
                country = connection.execute(
                    "SELECT country FROM decoded_frames WHERE frame_type='DSETUPDEC'"
                ).fetchone()[0]

            self.assertEqual(frame_count, 4)
            self.assertEqual(call[0], "123")
            self.assertEqual(call[1], "signalling")
            self.assertEqual(call[2], "released")
            self.assertEqual(call[3], 0)
            self.assertEqual(call[4], "2026-12-24T19:42:10")
            self.assertEqual(call[5], "2026-12-24T19:42:19")
            self.assertEqual(call[6], "90611")
            self.assertEqual(call[7], "1311002")
            self.assertEqual(call[8], "2")
            self.assertEqual(call[9], "6")
            self.assertEqual(call[10], "1")
            self.assertEqual(country, "Malaysia")

    def test_incomplete_final_line_is_not_consumed_until_newline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "telive.log"
            initialize_database(database)
            log_file.write_text(
                "20261224 19:42:10 FUNC: DSETUPDEC CID:123",
                encoding="utf-8",
            )
            collector = TeliveLogCollector(database, log_file)
            self.assertEqual(collector.poll_once(), 0)
            with log_file.open("a", encoding="utf-8") as handle:
                handle.write("\n")
            self.assertEqual(collector.poll_once(), 1)


if __name__ == "__main__":
    unittest.main()
