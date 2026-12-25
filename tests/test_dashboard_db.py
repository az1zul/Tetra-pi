import tempfile
import unittest
from pathlib import Path

from tetra_pi.dashboard_db import (
    delete_group,
    delete_radio_user,
    export_ttt_records,
    import_ttt_records,
    initialize_database,
    list_groups,
    list_mcc_names,
    list_radio_users,
    list_recording_gssis,
    set_group_recording,
    upsert_group,
    upsert_radio_user,
    validate_ttt_import,
)


class DashboardDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "dashboard.sqlite3"
        initialize_database(
            self.database,
            mcc_text=(
                "340;Martinique (French Department of)\n"
                "340;Guadeloupe (French Department of)\n"
                "502;Malaysia\n"
            ),
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_mcc_reference_preserves_duplicate_codes(self):
        all_names = list_mcc_names(self.database)
        self.assertEqual(len(all_names), 3)
        self.assertEqual(len(list_mcc_names(self.database, "340")), 2)

    def test_ttt_import_and_export_round_trip(self):
        result = import_ttt_records(
            self.database,
            gssi_text=(
                "90611;502;321;ATC-OPS;2;True\n"
                "90621;502;321;AVSEC;7;False\n"
            ),
            ssi_text=(
                "1311002;90611;502;321;Aero-1;8/12/2026 7:48:29 PM\n"
                "1312004;90621;502;321;SOC;8/12/2026 7:05:24 PM\n"
            ),
            rec_gssi_text="90611\n90621\n",
        )
        self.assertEqual(
            result,
            {
                "groups": 2, "users": 2, "recording_groups": 2,
                "mcc": 0, "status_codes": 0, "unknown_protocols": 0,
            },
        )
        exported = export_ttt_records(self.database)
        self.assertEqual(
            exported["TETRA_GSSI.txt"],
            "90611;502;321;ATC-OPS;2;True\n90621;502;321;AVSEC;7;False\n",
        )
        self.assertEqual(
            exported["TETRA_SSI.txt"],
            "1311002;90611;502;321;Aero-1;8/12/2026 7:48:29 PM\n"
            "1312004;90621;502;321;SOC;8/12/2026 7:05:24 PM\n",
        )
        self.assertEqual(exported["TETRA_rec_gssi.txt"], "90611\n90621\n")

    def test_ttt_all_managed_files_validate_import_and_export(self):
        source_mcc = (
            "340;Martinique (French Department of)\n"
            "340;Guadeloupe (French Department of)\n"
            "502;Malaysia\n"
        )
        source_status = (
            "# Define a message for status codes\n"
            "#  MCC;MNC;status_code;message\n"
            "#\n"
            "123;4;56789;This is a status code message test\n"
        )
        source_unknown = (
            "# Define a offset to start converting to text\n"
            "#  For unknown SDS UDT-4 protocols (e.g.User_Defined_xxx or Reserved_xxx)\n"
            "#\n"
            "#  MCC;MNC;procotolID;bin_parameters\n"
            "#\n"
            "123;4;User_Defined_192;e0,r0\n"
        )
        source_groups = "90611;502;321;ATC-OPS;2;True\n"
        source_users = "1311002;90611;502;321;Aero-1;8/12/2026 7:48:29 PM\n"
        source_rec = "90611\n"

        preview = validate_ttt_import(
            gssi_text=source_groups,
            ssi_text=source_users,
            rec_gssi_text=source_rec,
            mcc_text=source_mcc,
            status_codes_text=source_status,
            unknown_protocols_text=source_unknown,
        )
        self.assertEqual(
            preview,
            {
                "groups": 1, "users": 1, "recording_groups": 1,
                "mcc": 3, "status_codes": 1, "unknown_protocols": 1,
            },
        )

        imported = import_ttt_records(
            self.database,
            gssi_text=source_groups,
            ssi_text=source_users,
            rec_gssi_text=source_rec,
            mcc_text=source_mcc,
            status_codes_text=source_status,
            unknown_protocols_text=source_unknown,
        )
        self.assertEqual(imported, preview)
        exported = export_ttt_records(self.database)
        self.assertEqual(exported["TETRA_mcc.txt"], source_mcc)
        self.assertEqual(
            exported["TETRA_status_codes.txt"],
            "# Define a message for status codes\n"
            "#\n"
            "#  MCC;MNC;status_code;message\n"
            "#\n"
            "123;4;56789;This is a status code message test\n",
        )
        self.assertEqual(
            exported["TETRA_sds_unknown_protocol.txt"],
            "# Define a offset to start converting to text\n"
            "#\n"
            "#  For unknown SDS UDT-4 protocols (e.g.User_Defined_xxx or Reserved_xxx)\n"
            "#\n"
            "#  MCC;MNC;procotolID;bin_parameters\n"
            "#\n"
            "123;4;User_Defined_192;e0,r0\n",
        )

    def test_invalid_file_prevents_all_database_changes(self):
        with self.assertRaises(ValueError):
            import_ttt_records(
                self.database,
                gssi_text="90611;502;321;ATC-OPS;2;True\n",
                unknown_protocols_text="502;321;MissingParameters\n",
            )
        self.assertEqual(list_groups(self.database), [])

    def test_empty_mcc_import_cannot_clear_country_lookup(self):
        before = list_mcc_names(self.database)
        with self.assertRaises(ValueError):
            import_ttt_records(self.database, mcc_text="")
        self.assertEqual(list_mcc_names(self.database), before)

    def test_rec_switch_updates_export_list(self):
        upsert_group(
            self.database, gssi="90611", mcc="502", mnc="321",
            label="ATC", priority=2, lockout_skip=False,
        )
        set_group_recording(self.database, gssi="90611", enabled=True)
        self.assertEqual(list_recording_gssis(self.database), ["90611"])
        self.assertEqual(list_groups(self.database)[0]["rec"], 1)
        set_group_recording(self.database, gssi="90611", enabled=False)
        self.assertEqual(list_recording_gssis(self.database), [])
        self.assertEqual(export_ttt_records(self.database)["TETRA_rec_gssi.txt"], "")

    def test_import_merges_records_and_updates_labels(self):
        import_ttt_records(
            self.database,
            gssi_text="90611;502;321;Old;1;False\n",
        )
        import_ttt_records(
            self.database,
            gssi_text="90611;502;321;New;5;True\n",
        )
        rows = list_groups(self.database)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["label"], "New")
        self.assertEqual(rows[0]["priority"], 5)
        self.assertEqual(rows[0]["lockout_skip"], 1)


    def test_deleting_last_group_clears_orphan_recording_selection(self):
        upsert_group(
            self.database, gssi="90611", mcc="502", mnc="321", label="ATC"
        )
        set_group_recording(self.database, gssi="90611", enabled=True)
        delete_group(self.database, gssi="90611", mcc="502", mnc="321")
        self.assertEqual(list_recording_gssis(self.database), [])

    def test_deleting_one_network_record_keeps_recording_selection_if_gssi_remains(self):
        upsert_group(
            self.database, gssi="90611", mcc="502", mnc="321", label="ATC"
        )
        upsert_group(
            self.database, gssi="90611", mcc="502", mnc="322", label="ATC spare"
        )
        set_group_recording(self.database, gssi="90611", enabled=True)
        delete_group(self.database, gssi="90611", mcc="502", mnc="321")
        self.assertEqual(list_recording_gssis(self.database), ["90611"])

    def test_user_and_group_crud(self):
        upsert_group(
            self.database, gssi="90611", mcc="502", mnc="321",
            label="ATC", priority=2,
        )
        upsert_radio_user(
            self.database, issi="1311002", gssi="90611",
            mcc="502", mnc="321", label="Aero-1",
            last_seen="8/12/2026 7:48:29 PM",
        )
        self.assertEqual(list_radio_users(self.database)[0]["label"], "Aero-1")
        delete_radio_user(
            self.database, issi="1311002", gssi="90611",
            mcc="502", mnc="321",
        )
        delete_group(self.database, gssi="90611", mcc="502", mnc="321")
        self.assertEqual(list_radio_users(self.database), [])
        self.assertEqual(list_groups(self.database), [])


if __name__ == "__main__":
    unittest.main()
