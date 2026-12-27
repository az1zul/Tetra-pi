from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import patch_telive_raw_recorder as patch


class TeliveRawRecorderPatchTests(unittest.TestCase):
    def test_patch_is_idempotent_and_reversible(self):
        fixture = "\n".join(
            (
                "struct usi ssis[MAXUS];",
                "",
                patch.PARSING_VARS,
                patch.SETUP_OLD,
                patch.CONNECT_OLD,
                patch.RELEASE_OLD,
                patch.TIMEOUT_OLD,
                patch.TRAFFIC_OLD,
            )
        )
        updated = patch.apply(fixture)
        self.assertIn(patch.MARKER, updated)
        self.assertEqual(patch.apply(updated), updated)
        self.assertEqual(patch.reverse(updated), fixture)

    def test_reverse_of_unpatched_source_is_noop(self):
        self.assertEqual(patch.reverse("int main(void) { return 0; }"), "int main(void) { return 0; }")


if __name__ == "__main__":
    unittest.main()
