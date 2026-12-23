import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from patch_telive_stereo2 import OLD_POPEN, OLD_PLAYBACK, transform


class TeliveStereoPatchTests(unittest.TestCase):
    def test_apply_is_idempotent_and_reversible(self):
        source = (
            OLD_POPEN
            + "\nvoid parse_traffic(void) {\n"
            + '  if (strncmp((char *)buf,"TRA:",4)==0) {\n'
            + OLD_PLAYBACK
            + "  }\n}\n"
        )
        patched = transform(source)
        self.assertIn("tplay --multi", patched)
        self.assertIn("TPA1", patched)
        self.assertEqual(transform(patched), patched)
        self.assertEqual(transform(patched, reverse=True), source)


if __name__ == "__main__":
    unittest.main()
