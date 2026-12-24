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


    def test_pipeline_stderr_is_appended_to_configured_log_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "receiver.log"
            command = (
                sys.executable,
                "-c",
                "import sys; print('receiver-output-line'); print('receiver-error-line', file=sys.stderr)",
            )
            pipeline = PipelineConfig(
                name="test-stderr-log",
                enabled=True,
                commands=(command,),
                restart="never",
                stderr_log_file=str(log_file),
            )
            app = AppConfig(
                path=Path("test.toml"),
                service=ServiceConfig(shutdown_timeout_seconds=2),
                pipelines=(pipeline,),
            )
            worker = PipelineWorker(pipeline, app, threading.Event())
            self.assertEqual(worker._run_once(), 0)
            logged = log_file.read_text(encoding="utf-8")
            self.assertIn("receiver-error-line", logged)
            self.assertIn("receiver-output-line", logged)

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


if __name__ == "__main__":
    unittest.main()
