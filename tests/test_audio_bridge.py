import ctypes.util
import io
import math
import os
import shutil
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tetra_pi.audio_bridge import (
    AudioSettings, BoundedFanout, IcecastSettings, IcecastSink,
    load_bridge_settings, run_bridge,
)
from tetra_pi.config import ConfigError


class AudioBridgeTests(unittest.TestCase):
    def test_bounded_fanout_drops_oldest_chunk(self):
        fanout = BoundedFanout(2, "test")
        fanout.put(b"one")
        fanout.put(b"two")
        fanout.put(b"three")
        self.assertEqual(fanout.dropped_chunks, 1)
        self.assertEqual(fanout.queue.get_nowait(), b"two")
        self.assertEqual(fanout.queue.get_nowait(), b"three")

    def test_default_audio_settings_use_local_output_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text("[audio]\nenabled = true\n", encoding="utf-8")
            settings = load_bridge_settings(config)
        self.assertTrue(settings.audio.local_enabled)
        self.assertFalse(settings.icecast.enabled)
        self.assertEqual(settings.audio.sample_rate, 8000)
        self.assertEqual(settings.icecast.gain_db, 6.0)

    def test_audio_format_rejects_non_codec_sample_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text("[audio]\nsample_rate = 44100\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_bridge_settings(config)

    def test_icecast_mount_must_be_absolute(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text(
                '[audio]\nlocal_enabled = false\n[icecast]\nmount = "invalid.mp3"\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_bridge_settings(config)

    def test_icecast_requires_password_environment_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text(
                '[audio]\nlocal_enabled = false\n[icecast]\nenabled = true\npassword_env = "TETRA_TEST_ICECAST_PASSWORD"\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ConfigError):
                    load_bridge_settings(config)

    def test_icecast_accepts_password_environment_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text(
                '[audio]\nlocal_enabled = false\n[icecast]\nenabled = true\npassword_env = "TETRA_TEST_ICECAST_PASSWORD"\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"TETRA_TEST_ICECAST_PASSWORD": "secret"}, clear=True):
                settings = load_bridge_settings(config)
        self.assertTrue(settings.icecast.enabled)

    def test_icecast_gain_is_configurable_and_followed_by_peak_limiter(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text(
                '[audio]\nlocal_enabled = false\n[icecast]\nenabled = true\n'
                'password_env = "TETRA_TEST_ICECAST_PASSWORD"\ngain_db = 9.5\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"TETRA_TEST_ICECAST_PASSWORD": "secret"}, clear=True):
                settings = load_bridge_settings(config)
                sink = IcecastSink(settings.audio, settings.icecast)
        self.assertEqual(settings.icecast.gain_db, 9.5)
        command = sink._encoder_command("ffmpeg")
        audio_filter = command[command.index("-af") + 1]
        self.assertEqual(
            audio_filter,
            "volume=9.50dB,alimiter=limit=0.891251:level=false",
        )

    def test_icecast_gain_rejects_out_of_range_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text("[icecast]\ngain_db = 25\n", encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "gain_db"):
                load_bridge_settings(config)

    def test_icecast_encoder_paces_burst_frames_in_real_time(self):
        class FakeStdin:
            def __init__(self):
                self.writes = []
                self.closed = False

            def write(self, data):
                self.writes.append((time.monotonic(), bytes(data)))
                return len(data)

            def close(self):
                self.closed = True

        class FakeProcess:
            def __init__(self):
                self.stdin = FakeStdin()

        audio = AudioSettings(
            local_enabled=False, sample_rate=8000, channels=2, queue_chunks=8
        )
        icecast = IcecastSettings(
            enabled=True, host="127.0.0.1", port=8000, mount="/unit-test.mp3",
            bitrate_kbps=24, reconnect_seconds=1,
        )
        with patch.dict(os.environ, {"TETRA_PI_ICECAST_PASSWORD": "test-secret"}):
            sink = IcecastSink(audio, icecast)
        fake_process = FakeProcess()
        sink.process = fake_process
        frames = [bytes([index]) * 640 for index in range(5)]
        for frame in frames:
            sink.fanout.queue.put_nowait(frame)
        sink.fanout.close()

        worker = threading.Thread(target=sink._feed_encoder)
        worker.start()
        worker.join(timeout=2)

        self.assertFalse(worker.is_alive(), "paced encoder feed did not stop")
        writes = fake_process.stdin.writes
        self.assertEqual([data for _, data in writes], frames)
        self.assertTrue(fake_process.stdin.closed)
        # Five queued frames must span four 20 ms output intervals, rather than
        # being written to FFmpeg immediately as one burst.
        span = writes[-1][0] - writes[0][0]
        self.assertGreaterEqual(span, 0.065)

    @unittest.skipUnless(ctypes.util.find_library("shout") and shutil.which("ffmpeg"), "requires libshout and ffmpeg")
    def test_ffmpeg_to_libshout_http_source_smoke_test(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(4)
        server.settimeout(8)
        port = server.getsockname()[1]
        received_requests = []
        received_audio = bytearray()
        server_errors = []

        def read_headers(connection):
            data = bytearray()
            while b"\r\n\r\n" not in data:
                block = connection.recv(4096)
                if not block:
                    break
                data.extend(block)
            return bytes(data)

        def serve_source():
            try:
                for index in range(2):
                    connection, _ = server.accept()
                    with connection:
                        connection.settimeout(8)
                        request = read_headers(connection)
                        received_requests.append(request)
                        connection.sendall(b"HTTP/1.0 200 OK\r\nServer: Icecast test\r\n\r\n")
                        if index == 1:
                            while True:
                                block = connection.recv(4096)
                                if not block:
                                    break
                                received_audio.extend(block)
            except Exception as exc:
                server_errors.append(repr(exc))
            finally:
                server.close()

        thread = threading.Thread(target=serve_source, daemon=True)
        thread.start()
        audio = AudioSettings(local_enabled=False, sample_rate=8000, channels=1, queue_chunks=8)
        icecast = IcecastSettings(
            enabled=True, host="127.0.0.1", port=port, mount="/unit-test.mp3",
            username="source", password_env="TETRA_TEST_ICECAST_PASSWORD",
            bitrate_kbps=24, reconnect_seconds=1,
        )
        with patch.dict(os.environ, {"TETRA_TEST_ICECAST_PASSWORD": "test-secret"}):
            sink = IcecastSink(audio, icecast)
            sink.start()
            samples = [int(7000 * math.sin(2 * math.pi * 440 * i / 8000)) for i in range(8000)]
            pcm = b"".join(struct.pack("<h", sample) for sample in samples)
            sink.put(pcm)
            sink.close()
        thread.join(timeout=8)
        self.assertFalse(thread.is_alive(), "mock Icecast source did not finish")
        self.assertEqual(server_errors, [])
        self.assertGreaterEqual(len(received_requests), 2)
        self.assertIn(b"Authorization: Basic ", received_requests[1])
        self.assertGreater(len(received_audio), 500)

    def test_acelp_to_pcm_bridge_fans_out_to_local_sink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cdecoder, sdecoder, aplay = root / "cdecoder", root / "sdecoder", root / "aplay"
            output, config = root / "pcm.raw", root / "config.toml"
            for executable in (cdecoder, sdecoder):
                executable.write_text("#!/bin/sh\nexec cat\n", encoding="utf-8")
                executable.chmod(0o755)
            aplay.write_text(
                "#!/usr/bin/python3\nimport os,sys\n"
                "with open(os.environ['TETRA_TEST_PCM_OUT'], 'wb') as f: f.write(sys.stdin.buffer.read())\n",
                encoding="utf-8",
            )
            aplay.chmod(0o755)
            config.write_text(
                "[audio]\nenabled = true\nlocal_enabled = true\n"
                f"cdecoder_path = {str(cdecoder)!r}\n"
                f"sdecoder_path = {str(sdecoder)!r}\n"
                f"aplay_path = {str(aplay)!r}\n"
                f"log_path = {str(root / 'audio.log')!r}\n"
                "queue_chunks = 8\n",
                encoding="utf-8",
            )
            payload = bytes(range(256)) * 64
            with patch.dict(os.environ, {"TETRA_TEST_PCM_OUT": str(output)}):
                result = run_bridge(config, io.BytesIO(payload))
            self.assertEqual(result, 0)
            self.assertEqual(output.read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
