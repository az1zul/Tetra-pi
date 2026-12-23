import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


class TelivePtyTests(unittest.TestCase):
    def test_managed_pty_waits_for_udp_listener_and_stops_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()

            fake_rxx = root / "fake-rxx"
            fake_rxx.write_text(
                "#!/usr/bin/python3\n"
                "import os,socket,time\n"
                "with open(os.environ['TETRA_TEST_AUDIO_MODE_FILE'],'w') as f: f.write(os.environ.get('TETRA_AUDIO_MODE','unset'))\n"
                "s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)\n"
                "s.bind(('127.0.0.1', int(os.environ['TETRA_PORT'])))\n"
                "while True: time.sleep(0.2)\n",
                encoding="utf-8",
            )
            fake_rxx.chmod(0o755)
            config = root / "config.toml"
            config.write_text(
                "[telive]\n"
                f"rxx_path = {json.dumps(str(fake_rxx))}\n"
                f"working_directory = {json.dumps(str(root))}\n"
                f"port = {port}\n"
                f"out_dir = {json.dumps(str(root / 'in'))}\n"
                f"log_file = {json.dumps(str(root / 'telive.log'))}\n"
                f"console_log = {json.dumps(str(root / 'console.log'))}\n"
                "startup_timeout_seconds = 5\n"
                '[audio]\nmode = "stereo2"\nchannels = 2\n',
                encoding="utf-8",
            )
            env = os.environ.copy()
            source_root = str(Path(__file__).resolve().parents[1] / "src")
            env["PYTHONPATH"] = source_root + os.pathsep + env.get("PYTHONPATH", "")
            audio_mode_file = root / "audio-mode.txt"
            env["TETRA_TEST_AUDIO_MODE_FILE"] = str(audio_mode_file)
            process = subprocess.Popen(
                [sys.executable, "-m", "tetra_pi.telive_pty", "--config", str(config)],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            try:
                deadline = time.monotonic() + 8
                ready = False
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as check:
                            check.bind(("127.0.0.1", port))
                    except OSError:
                        ready = True
                        break
                    time.sleep(0.1)
                self.assertTrue(ready, "Telive pseudo-terminal did not bind the UDP port")
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and not audio_mode_file.exists():
                    time.sleep(0.05)
                self.assertEqual(audio_mode_file.read_text(encoding="utf-8"), "stereo2")
            finally:
                process.terminate()
                process.wait(timeout=8)
                if process.stdout:
                    process.stdout.close()
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as check:
                check.bind(("127.0.0.1", port))


if __name__ == "__main__":
    unittest.main()
