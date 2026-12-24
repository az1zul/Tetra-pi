import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class WaterfallPatchTests(unittest.TestCase):
    def setUp(self):
        self.script = Path(__file__).resolve().parents[1] / "scripts" / "patch_tetra_rtlsdr_waterfall.py"

    def run_patch(self, action, source):
        return subprocess.run(
            [sys.executable, str(self.script), action, str(source)],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_apply_and_reverse_loopback_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "web_server.c"
            original = "addr.sin_addr.s_addr = htonl(INADDR_ANY);\n"
            source.write_text(original, encoding="utf-8")

            applied = self.run_patch("apply", source)
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertEqual(
                source.read_text(encoding="utf-8"),
                "addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);\n",
            )

            reversed_result = self.run_patch("reverse", source)
            self.assertEqual(reversed_result.returncode, 0, reversed_result.stderr)
            self.assertEqual(source.read_text(encoding="utf-8"), original)

    def test_patch_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "web_server.c"
            source.write_text(
                "addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);\n",
                encoding="utf-8",
            )
            first = self.run_patch("apply", source)
            second = self.run_patch("apply", source)
            self.assertEqual(first.returncode, 0)
            self.assertEqual(second.returncode, 0)

    def test_unexpected_upstream_source_is_rejected_without_modification(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "web_server.c"
            original = "addr.sin_addr.s_addr = htonl(INADDR_BROADCAST);\n"
            source.write_text(original, encoding="utf-8")
            result = self.run_patch("apply", source)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(source.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
