import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class OsmoTetraTimeslotPatchTests(unittest.TestCase):
    def setUp(self):
        self.script = (
            Path(__file__).resolve().parents[1]
            / "scripts" / "patch_osmo_tetra_timeslot.py"
        )
        spec = importlib.util.spec_from_file_location(
            "osmo_tetra_timeslot_patch", self.script
        )
        self.patch_module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(self.patch_module)

    def make_upstream_tree(self, root):
        for relative, changes in self.patch_module.PATCHES.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "\n".join(old for old, _new in changes) + "\n",
                encoding="utf-8",
            )
        return root / "tetra_upper_mac.c"

    def run_patch(self, action, source):
        return subprocess.run(
            [sys.executable, str(self.script), action, str(source)],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_apply_and_reverse_adds_one_based_tn_to_signalling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self.make_upstream_tree(root)

            applied = self.run_patch("apply", source)
            self.assertEqual(applied.returncode, 0, applied.stderr)

            upper = source.read_text(encoding="utf-8")
            mle = (root / "tetra_mle.c").read_text(encoding="utf-8")
            self.assertIn("ENCR:%i TN:%i RX:%i", upper)
            self.assertIn("tms->tsn+1", upper)
            for function in (
                "DRELEASEDEC", "DCONNECTDEC", "DTXGRANTDEC", "DSETUPDEC"
            ):
                self.assertIn("FUNC:" + function, mle)
                self.assertIn("TN:%i", mle)
            self.assertGreaterEqual(mle.count("tms->tsn+1"), 4)

            reversed_result = self.run_patch("reverse", source)
            self.assertEqual(reversed_result.returncode, 0, reversed_result.stderr)
            for relative, changes in self.patch_module.PATCHES.items():
                restored = (root / relative).read_text(encoding="utf-8")
                self.assertEqual(
                    restored,
                    "\n".join(old for old, _new in changes) + "\n",
                )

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

    def test_unexpected_upstream_fragment_fails_without_partial_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self.make_upstream_tree(root)
            original = source.read_text(encoding="utf-8")
            expected_fragment = self.patch_module.PATCHES["tetra_upper_mac.c"][0][0]
            changed = original.replace(
                expected_fragment, "unexpected upstream CMCE event formatter"
            )
            self.assertNotEqual(changed, original)
            source.write_text(changed, encoding="utf-8")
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
