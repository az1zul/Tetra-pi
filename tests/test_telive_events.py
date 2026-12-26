import sqlite3
import tempfile
import unittest
from pathlib import Path

from tetra_pi.dashboard_db import initialize_database, upsert_group, upsert_radio_user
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

    def test_native_timeslot_field_is_preserved(self):
        for slot in ("1", "2", "3", "4"):
            with self.subTest(slot=slot):
                event = parse_telive_log_line(
                    "20261224 19:42:10 FUNC:DSETUPDEC SSI:90631 IDX:7 TN:" + slot + " RX:1"
                )
                self.assertIsNotNone(event)
                self.assertEqual(event.fields["TN"], slot)

    def test_telive_native_usage_key_without_cid(self):
        event = parse_telive_log_line(
            "20261223 21:24:45 FUNC:D-SETUP SSI:00090631 IDX:029 IDT:6 ENCR:0 RX:1"
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.call_id, "RX1-IDX29")

        unallocated = parse_telive_log_line(
            "20261223 21:24:47 FUNC:D-RELEASE SSI:00090631 IDX:000 IDT:1 ENCR:0 RX:1"
        )
        self.assertIsNotNone(unallocated)
        self.assertIsNone(unallocated.call_id)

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
            self.assertEqual(call[0], "RX1-IDX2")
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

    def test_telive_native_setup_connect_resolves_ttt_group_and_radio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "telive.log"
            initialize_database(database, mcc_text="502;Malaysia\n")
            upsert_group(
                database, gssi="90631", mcc="502", mnc="321", label="AFRS"
            )
            upsert_radio_user(
                database, issi="1313017", gssi="90631", mcc="502", mnc="321",
                label="Radio Test",
            )
            log_file.write_text(
                "20261223 21:24:45 FUNC:NETINFO1 CCODE:01 MCC:01f6 MNC:0141 DLF:428118750 ULF:418118750 LA:1 CRYPT:1 RX:1\n"
                "20261223 21:24:45 FUNC:FREQINFO2 DLF:428118750 RX:1\n"
                "20261223 21:24:45 FUNC:D-SETUP SSI:00090631 IDX:029 IDT:6 ENCR:0 TN:3 RX:1\n"
                "20261223 21:24:46 FUNC:D-CONNECT SSI:01313017 IDX:029 IDT:6 ENCR:0 TN:3 RX:1\n"
                "20261223 21:24:47 FUNC:D-RELEASE SSI:00090631 IDX:000 IDT:1 ENCR:0 TN:3 RX:1\n",
                encoding="utf-8",
            )

            collector = TeliveLogCollector(database, log_file)
            self.assertEqual(collector.poll_once(), 5)

            with sqlite3.connect(database) as connection:
                connection.row_factory = sqlite3.Row
                calls = connection.execute("SELECT * FROM calls").fetchall()
                frame_types = [
                    row[0] for row in connection.execute(
                        "SELECT frame_type FROM decoded_frames ORDER BY id"
                    ).fetchall()
                ]

            self.assertEqual(len(calls), 1)
            call = calls[0]
            self.assertEqual(call["source_call_id"], "RX1-IDX29")
            self.assertEqual(call["call_type"], "group")
            self.assertEqual(call["state"], "released")
            self.assertEqual(call["ended_at"], "2026-12-23T21:24:47")
            self.assertEqual(call["raw_ssi_1"], "90631")
            self.assertEqual(call["raw_ssi_2"], "1313017")
            self.assertEqual(call["gssi"], "90631")
            self.assertEqual(call["mcc"], "502")
            self.assertEqual(call["mnc"], "321")
            self.assertEqual(call["main_carrier"], 428118750)
            self.assertEqual(call["timeslot"], 3)
            self.assertEqual(
                frame_types,
                ["NETINFO1", "FREQINFO2", "D-SETUP", "D-CONNECT", "D-RELEASE"],
            )

    def test_backfills_existing_decoded_frames_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "telive.log"
            initialize_database(database, mcc_text="502;Malaysia\n")
            upsert_group(
                database, gssi="90631", mcc="502", mnc="321", label="AFRS"
            )
            frames = [
                (
                    "2026-12-23T21:24:45", "NETINFO1",
                    '{"MCC":"01f6","MNC":"0141","DLF":"428118750"}',
                ),
                (
                    "2026-12-23T21:24:45", "FREQINFO2",
                    '{"DLF":"428118750"}',
                ),
                (
                    "2026-12-23T21:24:45", "D-SETUP",
                    '{"SSI":"00090631","IDX":"029","IDT":"6","ENCR":"0","RX":"1"}',
                ),
                (
                    "2026-12-23T21:24:46", "D-CONNECT",
                    '{"SSI":"01313017","IDX":"029","IDT":"6","ENCR":"0","RX":"1"}',
                ),
                (
                    "2026-12-23T21:24:47", "D-RELEASE",
                    '{"SSI":"00090631","IDX":"000","IDT":"1","ENCR":"0","RX":"1"}',
                ),
            ]
            with sqlite3.connect(database) as connection:
                connection.executemany(
                    """
                    INSERT INTO decoded_frames(received_at, frame_type, data, message)
                    VALUES (?, ?, ?, ?)
                    """,
                    [(when, kind, data, kind) for when, kind, data in frames],
                )
            log_file.write_text("", encoding="utf-8")

            collector = TeliveLogCollector(database, log_file)
            self.assertEqual(collector.poll_once(), 0)
            self.assertEqual(collector.poll_once(), 0)
            with sqlite3.connect(database) as connection:
                calls = connection.execute(
                    """
                    SELECT source_call_id, gssi, mcc, mnc, main_carrier, state, ended_at
                    FROM calls
                    """
                ).fetchall()
                backfill_count = connection.execute(
                    "SELECT COUNT(*) FROM telive_call_backfill_state"
                ).fetchone()[0]

            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], "RX1-IDX29")
            self.assertEqual(calls[0][1:5], ("90631", "502", "321", 428118750))
            self.assertEqual(calls[0][5], "released")
            self.assertEqual(calls[0][6], "2026-12-23T21:24:47")
            self.assertEqual(backfill_count, 1)

    def test_unallocated_release_closes_latest_recent_matching_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "telive.log"
            initialize_database(database)
            log_file.write_text(
                "20261223 21:24:45 FUNC:NETINFO1 MCC:01f6 MNC:0141 DLF:428118750 RX:1\n"
                "20261223 21:24:46 FUNC:D-SETUP SSI:00090631 IDX:029 IDT:6 RX:1\n"
                "20261223 21:24:47 FUNC:D-CONNECT SSI:01313017 IDX:029 IDT:6 RX:1\n"
                "20261223 21:24:48 FUNC:D-SETUP SSI:00090631 IDX:030 IDT:6 RX:1\n"
                "20261223 21:24:49 FUNC:D-CONNECT SSI:01313018 IDX:030 IDT:6 RX:1\n"
                "20261223 21:24:50 FUNC:D-RELEASE SSI:00090631 IDX:000 IDT:1 RX:1\n",
                encoding="utf-8",
            )

            TeliveLogCollector(database, log_file).poll_once()
            with sqlite3.connect(database) as connection:
                states = [
                    row[0] for row in connection.execute(
                        "SELECT state FROM calls ORDER BY started_at"
                    ).fetchall()
                ]
            self.assertEqual(states, ["connected", "released"])

    def test_unallocated_release_matches_unique_call_when_release_tn_differs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "telive.log"
            initialize_database(database)
            log_file.write_text(
                "20261223 21:24:45 FUNC:NETINFO1 MCC:01f6 MNC:0141 RX:1\n"
                "20261223 21:24:46 FUNC:D-SETUP SSI:00090621 IDX:014 IDT:6 TN:1 RX:1\n"
                "20261223 21:24:47 FUNC:D-CONNECT SSI:01313017 IDX:014 IDT:6 TN:1 RX:1\n"
                "20261223 21:24:48 FUNC:D-RELEASE SSI:00090621 IDX:000 IDT:1 TN:3 RX:1\n",
                encoding="utf-8",
            )

            TeliveLogCollector(database, log_file).poll_once()
            with sqlite3.connect(database) as connection:
                call = connection.execute(
                    "SELECT state, timeslot, ended_at FROM calls"
                ).fetchone()

            self.assertEqual(call[0], "released")
            self.assertEqual(call[1], 3)
            self.assertEqual(call[2], "2026-12-23T21:24:48")

    def test_tx_grant_tn_assigns_traffic_timeslots_per_active_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "telive.log"
            initialize_database(database)
            log_file.write_text(
                "20261226 07:57:26 FUNC:D-CONNECT SSI:01313017 IDX:011 IDT:6 ENCR:0 TN:1 RX:1\n"
                "20261226 07:57:26 FUNC:D-SETUP SSI:00090631 IDX:011 IDT:6 ENCR:0 TN:1 RX:1\n"
                "20261226 07:57:30 FUNC:D-CONNECT SSI:01311316 IDX:015 IDT:6 ENCR:0 TN:1 RX:1\n"
                "20261226 07:57:30 FUNC:D-SETUP SSI:00090611 IDX:015 IDT:6 ENCR:0 TN:1 RX:1\n"
                "20261226 07:57:38 FUNC:D-TX GRANTED SSI:00090631 IDX:000 IDT:1 ENCR:0 TN:2 RX:1\n"
                "20261226 07:57:40 FUNC:D-TX GRANTED SSI:01311316 IDX:000 IDT:1 ENCR:0 TN:3 RX:1\n"
                "20261226 07:57:42 FUNC:D-SETUP SSI:00090631 IDX:011 IDT:6 ENCR:0 TN:1 RX:1\n"
                "20261226 07:57:46 FUNC:D-RELEASE SSI:00090631 IDX:000 IDT:1 ENCR:0 TN:2 RX:1\n",
                encoding="utf-8",
            )
            TeliveLogCollector(database, log_file).poll_once()
            with sqlite3.connect(database) as connection:
                rows = connection.execute(
                    "SELECT usage_id, state, timeslot FROM calls ORDER BY usage_id"
                ).fetchall()
                grant_type = connection.execute(
                    "SELECT frame_type FROM decoded_frames WHERE frame_type='D-TX GRANTED' LIMIT 1"
                ).fetchone()
            self.assertEqual(rows, [("11", "released", 2), ("15", "connected", 3)])
            self.assertIsNotNone(grant_type)

    def test_repeated_unallocated_release_only_closes_latest_call_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "dashboard.sqlite3"
            log_file = root / "telive.log"
            initialize_database(database)
            log_file.write_text(
                "20261226 00:00:00 FUNC:NETINFO1 MCC:01f6 MNC:0141 RX:1\n"
                "20261226 00:00:01 FUNC:D-SETUP SSI:00090602 IDX:017 IDT:6 TN:1 RX:1\n"
                "20261226 00:00:02 FUNC:D-SETUP SSI:00090602 IDX:018 IDT:6 TN:1 RX:1\n"
                "20261226 00:00:03 FUNC:D-RELEASE SSI:00090602 IDX:000 IDT:1 TN:2 RX:1\n"
                "20261226 00:00:03 FUNC:D-RELEASE SSI:00090602 IDX:000 IDT:1 TN:2 RX:1\n"
                "20261226 00:00:03 FUNC:D-RELEASE SSI:00090602 IDX:000 IDT:1 TN:2 RX:1\n",
                encoding="utf-8",
            )
            TeliveLogCollector(database, log_file).poll_once()
            with sqlite3.connect(database) as connection:
                states = connection.execute(
                    "SELECT usage_id, state FROM calls ORDER BY usage_id"
                ).fetchall()
            self.assertEqual(states, [("17", "setup"), ("18", "released")])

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
