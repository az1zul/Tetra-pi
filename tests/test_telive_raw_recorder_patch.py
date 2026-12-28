from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import patch_telive_raw_recorder as patch


class TeliveRawRecorderPatchTests(unittest.TestCase):
    @staticmethod
    def fixture() -> str:
        return "\n".join(
            (
                "struct usi ssis[MAXUS];",
                "",
                patch.PARSING_VARS,
                patch.SETUP_OLD,
                patch.ACTUAL_SETUP_OLD,
                patch.CONNECT_OLD,
                patch.ACTUAL_CONNECT_OLD,
                patch.RELEASE_OLD,
                patch.TIMEOUT_OLD,
                patch.TRAFFIC_OLD,
            )
        )

    def test_patch_is_idempotent_and_reversible(self):
        fixture = self.fixture()
        updated = patch.apply(fixture)
        self.assertIn(patch.MARKER, updated)
        self.assertEqual(patch.apply(updated), updated)
        self.assertEqual(patch.reverse(updated), fixture)

    def test_real_dsetup_and_dconnect_handlers_capture_gssi_and_encryption(self):
        updated = patch.apply(self.fixture())
        self.assertIn(patch.ACTUAL_SETUP_NEW, updated)
        self.assertIn(patch.ACTUAL_CONNECT_NEW, updated)
        self.assertNotIn(patch.ACTUAL_SETUP_OLD, updated)
        self.assertNotIn(patch.ACTUAL_CONNECT_OLD, updated)

    def test_release_closes_matching_slot_when_usage_is_zero(self):
        updated = patch.apply(self.fixture())
        self.assertIn("int tetra_rec_i;", updated)
        self.assertIn("if (ssi>0) {", updated)
        self.assertIn("tetra_rec_close(tetra_rec_i);", updated)

    def test_reverse_of_unpatched_source_is_noop(self):
        self.assertEqual(patch.reverse("int main(void) { return 0; }"), "int main(void) { return 0; }")


if __name__ == "__main__":
    unittest.main()
