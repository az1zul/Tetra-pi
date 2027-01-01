from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from tetra_pi.dashboard_db import (
    delete_radio_user,
    export_ttt_records,
    import_ttt_records,
    initialize_database,
    list_radio_users,
    upsert_radio_user,
)


class RadioUserAliasTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "dashboard.sqlite3"
        initialize_database(self.database)

    def mapping_labels(self):
        return {
            (row["issi"], row["gssi"]): row["label"]
            for row in list_radio_users(self.database)
        }

    def test_alias_is_updated_for_every_mapping_of_the_same_issi(self):
        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90611", mcc="502", mnc="321",
            last_seen="01/12/2026 10:00:00 AM",
        )
        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90621", mcc="502", mnc="321",
            last_seen="01/12/2026 10:01:00 AM",
        )
        upsert_radio_user(
            self.database,
            issi="1313002", gssi="90611", mcc="502", mnc="321",
            label="OTHER",
        )

        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90611", mcc="502", mnc="321",
            label="ALPHA",
        )
        self.assertEqual(
            self.mapping_labels(),
            {
                ("1313001", "90611"): "ALPHA",
                ("1313001", "90621"): "ALPHA",
                ("1313002", "90611"): "OTHER",
            },
        )

        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90621", mcc="502", mnc="321",
            label="BRAVO",
        )
        self.assertEqual(
            self.mapping_labels()[("1313001", "90611")], "BRAVO"
        )
        self.assertEqual(
            self.mapping_labels()[("1313001", "90621")], "BRAVO"
        )

        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90611", mcc="502", mnc="321",
            label="",
        )
        self.assertEqual(self.mapping_labels()[("1313001", "90611")], "")
        self.assertEqual(self.mapping_labels()[("1313001", "90621")], "")
        self.assertEqual(self.mapping_labels()[("1313002", "90611")], "OTHER")

    def test_ttt_import_uses_one_global_non_empty_alias_per_issi(self):
        source = (
            "1313001;90611;502;321;;01/12/2026 10:00:00 AM\n"
            "1313001;90621;502;321;ALPHA;01/12/2026 10:01:00 AM\n"
            "1313002;90611;502;321;CHARLIE;01/12/2026 10:02:00 AM\n"
        )
        import_ttt_records(self.database, ssi_text=source)

        self.assertEqual(
            self.mapping_labels(),
            {
                ("1313001", "90611"): "ALPHA",
                ("1313001", "90621"): "ALPHA",
                ("1313002", "90611"): "CHARLIE",
            },
        )
        exported = export_ttt_records(self.database)["TETRA_SSI.txt"]
        self.assertIn(
            "1313001;90611;502;321;ALPHA;01/12/2026 10:00:00 AM", exported
        )
        self.assertIn(
            "1313001;90621;502;321;ALPHA;01/12/2026 10:01:00 AM", exported
        )

    def test_imported_alias_updates_existing_mismapped_rows(self):
        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90611", mcc="502", mnc="321",
            label="ALPHA",
        )
        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90631", mcc="502", mnc="321",
            label="ALPHA",
        )
        import_ttt_records(
            self.database,
            ssi_text="1313001;90611;502;321;BRAVO;02/12/2026 08:00:00 AM\n",
        )
        self.assertEqual(
            self.mapping_labels(),
            {
                ("1313001", "90611"): "BRAVO",
                ("1313001", "90631"): "BRAVO",
            },
        )

    def test_initialization_repairs_conflicting_legacy_aliases_by_latest_seen(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.executemany(
                """
                INSERT INTO radio_users(issi, gssi, mcc, mnc, label, last_seen)
                VALUES (?, ?, '502', '321', ?, ?)
                """,
                [
                    ("1313001", "90611", "OLD", "8/12/2026 7:02:54 PM"),
                    ("1313001", "90621", "NEW", "8/12/2026 7:05:24 PM"),
                ],
            )

        initialize_database(self.database)
        self.assertEqual(
            self.mapping_labels(),
            {
                ("1313001", "90611"): "NEW",
                ("1313001", "90621"): "NEW",
            },
        )

    def test_deleting_one_mapping_keeps_the_global_alias_on_remaining_rows(self):
        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90611", mcc="502", mnc="321",
            label="ALPHA",
        )
        upsert_radio_user(
            self.database,
            issi="1313001", gssi="90621", mcc="502", mnc="321",
            label="ALPHA",
        )
        delete_radio_user(
            self.database,
            issi="1313001", gssi="90611", mcc="502", mnc="321",
        )
        self.assertEqual(
            self.mapping_labels(),
            {("1313001", "90621"): "ALPHA"},
        )


if __name__ == "__main__":
    unittest.main()

