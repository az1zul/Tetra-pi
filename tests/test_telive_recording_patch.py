import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class TeliveRecordingPatchTests(unittest.TestCase):
    def setUp(self):
        self.script = (
            Path(__file__).resolve().parents[1]
            / "scripts" / "patch_telive_recording.py"
        )
        spec = importlib.util.spec_from_file_location(
            "telive_recording_patch", self.script
        )
        self.module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(self.module)

    def _source(self) -> str:
        return "\n".join(old for old,_new in self.module.PATCHES) + "\n"

    def _run(self, action: str, source: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable,str(self.script),action,str(source)],
            check=False,capture_output=True,text=True,
        )

    def test_apply_adds_selection_and_idle_recording_behaviour(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"telive.c"
            source.write_text(self._source(),encoding="utf-8")
            result=self._run("apply",source)
            self.assertEqual(result.returncode,0,result.stderr)
            patched=source.read_text(encoding="utf-8")
            self.assertIn("TETRA_REC_GSSI_FILE",patched)
            self.assertIn("find_selected_gssi",patched)
            self.assertIn("finish_raw_recording",patched)
            self.assertIn("rec_gssi!=find_selected_gssi(usage)",patched)
            self.assertIn("ps_record || find_selected_gssi(usage)",patched)

    def test_apply_is_idempotent_and_reverse_restores_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"telive.c"
            original=self._source()
            source.write_text(original,encoding="utf-8")
            first=self._run("apply",source)
            self.assertEqual(first.returncode,0,first.stderr)
            once=source.read_text(encoding="utf-8")
            second=self._run("apply",source)
            self.assertEqual(second.returncode,0,second.stderr)
            self.assertEqual(source.read_text(encoding="utf-8"),once)
            reversed_result=self._run("reverse",source)
            self.assertEqual(reversed_result.returncode,0,reversed_result.stderr)
            self.assertEqual(source.read_text(encoding="utf-8"),original)

    def test_unexpected_upstream_source_fails_without_partial_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"telive.c"
            original=self._source()
            source.write_text(original,encoding="utf-8")
            changed=original.replace(self.module.PATCHES[0][0],"unexpected upstream fragment",1)
            source.write_text(changed,encoding="utf-8")
            before=source.read_text(encoding="utf-8")
            result=self._run("apply",source)
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(source.read_text(encoding="utf-8"),before)


if __name__ == "__main__":
    unittest.main()
