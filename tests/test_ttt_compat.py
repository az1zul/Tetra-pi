import unittest

from tetra_pi.ttt_compat import (
    GSSIRecord,
    MCCRecord,
    SSIRecord,
    StatusCodeRecord,
    TTTFormatError,
    UnknownProtocolRecord,
    export_gssi,
    export_mcc,
    export_rec_gssi,
    export_ssi,
    export_status_codes,
    export_unknown_protocols,
    parse_mcc,
    parse_nowplaying,
    parse_rec_gssi,
    parse_ssi,
    parse_status_codes,
    parse_unknown_protocols,
    parse_gssi,
)


class TTTCompatibilityTests(unittest.TestCase):
    def test_parse_and_export_gssi_preserves_ttt_column_order(self):
        source = "90611;502;321;ATC-OPS;2;True\n90621;502;321;AVSEC;7;False\n"
        records = parse_gssi(source)
        self.assertEqual(records[0], GSSIRecord("90611", "502", "321", "ATC-OPS", 2, True))
        self.assertEqual(export_gssi(records), source)

    def test_parse_and_export_ssi_preserves_empty_labels_and_last_seen(self):
        source = (
            "1311002;90611;502;321;Aero-1;8/12/2026 7:48:29 PM\n"
            "1311008;90611;502;321;;15/6/2025 4:22:46 PM\n"
        )
        records = parse_ssi(source)
        self.assertEqual(records[0].label, "Aero-1")
        self.assertEqual(records[1].label, "")
        self.assertEqual(export_ssi(records), source)

    def test_gssi_and_ssi_reject_unexpected_comment_lines(self):
        with self.assertRaises(TTTFormatError):
            parse_gssi("# comment\n123;502;321;Test;0;False\n")
        with self.assertRaises(TTTFormatError):
            parse_ssi("# comment\n123;456;502;321;;\n")

    def test_labels_reject_ttt_unsafe_delimiters_and_long_values(self):
        with self.assertRaises(TTTFormatError):
            parse_gssi("123;502;321;Bad|Label;0;False\n")
        with self.assertRaises(TTTFormatError):
            parse_ssi("123;456;502;321;1234567890123456789012345678901;\n")

    def test_mcc_parser_preserves_duplicate_country_codes(self):
        records = parse_mcc("340;Martinique (French Department of)\n340;Guadeloupe (French Department of)\n502;Malaysia\n")
        self.assertEqual([item.mcc for item in records], ["340", "340", "502"])
        self.assertEqual(len([item for item in records if item.mcc == "340"]), 2)
        long_name = "Saint Pierre and Miquelon (Collectivité territoriale de la République française)"
        self.assertTrue(len(long_name) > 30)
        self.assertEqual(parse_mcc("308;" + long_name + chr(10))[0].label, long_name)

    def test_selected_recording_gssis_round_trip(self):
        source = "90611\n90621\n90631\n"
        values = parse_rec_gssi(source)
        self.assertEqual(values, ["90611", "90621", "90631"])
        self.assertEqual(export_rec_gssi(values), source)

    def test_selected_recording_gssis_reject_comments_and_duplicates(self):
        with self.assertRaises(TTTFormatError):
            parse_rec_gssi("# TGs\n90611\n")
        with self.assertRaises(TTTFormatError):
            parse_rec_gssi("90611\n90611\n")

    def test_nowplaying_group_call_and_priority(self):
        current = parse_nowplaying("[P] GSSI: 90611 ATC-OPS")
        self.assertEqual(current.state, "active")
        self.assertEqual(current.call_type, "group")
        self.assertEqual(current.gssi, "90611")
        self.assertEqual(current.label, "ATC-OPS")
        self.assertTrue(current.priority_call)

    def test_nowplaying_private_call(self):
        current = parse_nowplaying("Private: ISSI: 1311002 – ISSI: 1312004")
        self.assertEqual(current.call_type, "private")
        self.assertEqual(current.issi_a, "1311002")
        self.assertEqual(current.issi_b, "1312004")

    def test_nowplaying_idle_and_unknown_values(self):
        self.assertEqual(parse_nowplaying("NO CALL").state, "idle")
        with self.assertRaises(TTTFormatError):
            parse_nowplaying("unknown call state")

    def test_mcc_status_and_unknown_protocol_exports(self):
        mcc = [
            MCCRecord("340", "Martinique (French Department of)"),
            MCCRecord("340", "Guadeloupe (French Department of)"),
            MCCRecord("502", "Malaysia"),
        ]
        self.assertEqual(
            export_mcc(mcc),
            "340;Martinique (French Department of)\n"
            "340;Guadeloupe (French Department of)\n"
            "502;Malaysia\n",
        )
        statuses = [StatusCodeRecord("123", "4", "56789", "Status message")]
        self.assertEqual(
            export_status_codes(statuses),
            "# Define a message for status codes\n"
            "#\n"
            "#  MCC;MNC;status_code;message\n"
            "#\n"
            "123;4;56789;Status message\n",
        )
        protocols = [
            UnknownProtocolRecord("123", "4", "User_Defined_192", "e0,r0")
        ]
        self.assertEqual(
            export_unknown_protocols(protocols),
            "# Define a offset to start converting to text\n"
            "#\n"
            "#  For unknown SDS UDT-4 protocols (e.g.User_Defined_xxx or Reserved_xxx)\n"
            "#\n"
            "#  MCC;MNC;procotolID;bin_parameters\n"
            "#\n"
            "123;4;User_Defined_192;e0,r0\n",
        )

    def test_status_and_unknown_protocol_files_allow_documented_comments(self):
        statuses = parse_status_codes(
            "# MCC;MNC;status_code;message\n502;321;56789;Test message\n"
        )
        protocols = parse_unknown_protocols(
            "# MCC;MNC;protocolID;binary_parameters\n502;321;User_Defined_192;e0,r0\n"
        )
        self.assertEqual(statuses[0].message, "Test message")
        self.assertEqual(protocols[0].protocol_id, "User_Defined_192")
        self.assertEqual(protocols[0].binary_parameters, "e0,r0")


if __name__ == "__main__":
    unittest.main()
