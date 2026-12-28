import sys
import tempfile
import threading
import unittest
from pathlib import Path

from tetra_pi.config import AppConfig, PipelineConfig, ServiceConfig
from tetra_pi.supervisor import PipelineWorker


class SupervisorTests(unittest.TestCase):
    def test_commands_are_connected_by_pipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "result.txt"
            first = [sys.executable, "-c", "import sys; sys.stdout.write('tetra-pi-pipe-ok')"]
            second = [
                sys.executable,
                "-c",
                "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text(sys.stdin.read())",
                str(output),
            ]
            pipeline = PipelineConfig(
                name="test-pipe",
                enabled=True,
                commands=(tuple(first), tuple(second)),
                restart="never",
            )
            app = AppConfig(
                path=Path("test.toml"),
                service=ServiceConfig(shutdown_timeout_seconds=2),
                pipelines=(pipeline,),
            )
            worker = PipelineWorker(pipeline, app, threading.Event())
            result = worker._run_once()
            self.assertEqual(result, 0)
            self.assertEqual(output.read_text(), "tetra-pi-pipe-ok")

    def test_nonzero_exit_is_reported(self):
        pipeline = PipelineConfig(
            name="test-fail",
            enabled=True,
            commands=((sys.executable, "-c", "raise SystemExit(7)"),),
            restart="never",
        )
        app = AppConfig(path=Path("test.toml"), service=ServiceConfig(shutdown_timeout_seconds=2), pipelines=(pipeline,))
        worker = PipelineWorker(pipeline, app, threading.Event())
        self.assertEqual(worker._run_once(), 7)

    def test_sync_log_captures_only_filtered_stdout_and_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            sync_log = Path(tmp) / "receiver-sync.log"
            program = (
                "import sys; "
                "print('TMB-SAP SYNC CC 00 TN 01', flush=True); "
                "print('CRC COMP: 0x1234 OK', flush=True); "
                "print('SYNC LOST after timeout', file=sys.stderr); "
                "print('raw stderr noise', file=sys.stderr)"
            )
            pipeline = PipelineConfig(
                name="test-decoder",
                enabled=True,
                commands=((sys.executable, "-c", program),),
                restart="never",
                sync_log_file=str(sync_log),
            )
            app = AppConfig(
                path=Path("test.toml"),
                service=ServiceConfig(shutdown_timeout_seconds=2),
                pipelines=(pipeline,),
            )
            worker = PipelineWorker(pipeline, app, threading.Event())
            self.assertEqual(worker._run_once(), 0)

            lines = sync_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual([line.split("\t", 1)[1] for line in lines], ["sync", "lost"])
            content = "\n".join(lines)
            self.assertNotIn("CRC COMP", content)
            self.assertNotIn("raw stderr noise", content)


if __name__ == "__main__":
    unittest.main()
