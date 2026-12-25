import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class WaterfallPatchTests(unittest.TestCase):
    def setUp(self):
        self.script = Path(__file__).resolve().parents[1] / "scripts" / "patch_tetra_rtlsdr_waterfall.py"
        spec = importlib.util.spec_from_file_location("tetra_waterfall_patch", self.script)
        self.patch_module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(self.patch_module)

    def make_upstream_tree(self, root):
        """Build a minimal source fixture from every exact upstream patch anchor."""
        for relative, changes in self.patch_module.PATCHES.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "\n".join(old for old, _new in changes) + "\n",
                encoding="utf-8",
            )
        return root / "web_server.c"

    def run_patch(self, action, source):
        return subprocess.run(
            [sys.executable, str(self.script), action, str(source)],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_apply_and_reverse_runtime_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self.make_upstream_tree(root)

            applied = self.run_patch("apply", source)
            self.assertEqual(applied.returncode, 0, applied.stderr)

            spectrum_header = (root / "spectrum.h").read_text(encoding="utf-8")
            spectrum_source = (root / "spectrum.c").read_text(encoding="utf-8")
            web_source = source.read_text(encoding="utf-8")
            self.assertIn("#define SPECTRUM_NFFT   512", spectrum_header)
            self.assertIn("s->enabled   = 0;", spectrum_source)
            self.assertIn("spectrum_set_enabled", spectrum_source)
            self.assertIn("/api/waterfall", web_source)
            self.assertIn("/api/ppm", web_source)
            self.assertIn("INADDR_LOOPBACK", web_source)
            self.assertNotIn("INADDR_ANY", web_source)

            reversed_result = self.run_patch("reverse", source)
            self.assertEqual(reversed_result.returncode, 0, reversed_result.stderr)
            for relative, changes in self.patch_module.PATCHES.items():
                restored = (root / relative).read_text(encoding="utf-8")
                self.assertEqual(
                    restored,
                    "\n".join(old for old, _new in changes) + "\n",
                )

    def test_status_json_anchor_matches_upstream_indentation(self):
        # Regression fixture copied from alphafox02/tetra-rtlsdr/web_server.c.
        upstream_status = r'''                 "{\"freq\":%u,\"gain\":%.1f,\"offset\":%.0f,\"rssi\":%.1f,"
                 "\"multi\":%s,\"channels\":%d,\"max_channels\":%d,"
                 "\"scanning\":%s}",
                 ws->target_freq, ws->gain_db, ws->freq_offset,
                 spectrum ? spectrum->rssi_db : 0.0f,
                 ws->chmgr ? "true" : "false", nch, maxch,
                 scanning ? "false" : "false");'''
        original, _patched = self.patch_module.PATCHES["web_server.c"][4]
        self.assertIn(original, upstream_status)

    def test_apply_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self.make_upstream_tree(root)
            first = self.run_patch("apply", source)
            self.assertEqual(first.returncode, 0, first.stderr)
            snapshot = {
                relative: (root / relative).read_text(encoding="utf-8")
                for relative in self.patch_module.PATCHES
            }
            second = self.run_patch("apply", source)
            self.assertEqual(second.returncode, 0, second.stderr)
            for relative, expected in snapshot.items():
                self.assertEqual(
                    (root / relative).read_text(encoding="utf-8"), expected
                )

    def test_apply_upgrades_legacy_loopback_only_patch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self.make_upstream_tree(root)
            original = source.read_text(encoding="utf-8")
            source.write_text(
                original.replace(
                    self.patch_module.BIND_ANY,
                    self.patch_module.BIND_LOOPBACK,
                ),
                encoding="utf-8",
            )

            result = self.run_patch("apply", source)
            self.assertEqual(result.returncode, 0, result.stderr)
            web_source = source.read_text(encoding="utf-8")
            self.assertIn(self.patch_module.BIND_LOOPBACK, web_source)
            self.assertIn("/api/waterfall", web_source)
            self.assertIn("/api/ppm", web_source)
            self.assertNotIn(self.patch_module.BIND_ANY, web_source)

    def test_unexpected_upstream_source_is_rejected_without_partial_modification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self.make_upstream_tree(root)
            source.write_text(
                source.read_text(encoding="utf-8").replace(
                    "INADDR_ANY", "INADDR_BROADCAST"
                ),
                encoding="utf-8",
            )
            before = {
                relative: (root / relative).read_text(encoding="utf-8")
                for relative in self.patch_module.PATCHES
            }
            result = self.run_patch("apply", source)
            self.assertNotEqual(result.returncode, 0)
            for relative, expected in before.items():
                self.assertEqual(
                    (root / relative).read_text(encoding="utf-8"), expected
                )


if __name__ == "__main__":
    unittest.main()
