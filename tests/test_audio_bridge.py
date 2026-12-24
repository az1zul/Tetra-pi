import ctypes.util
import io
import math
import os
import shutil
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from tetra_pi.audio_bridge import (
    AudioSettings, BoundedFanout, IcecastSettings, IcecastSink,
    load_bridge_settings, run_bridge,
)
from tetra_pi.config import ConfigError
from tetra_pi.multi_audio import encode_traffic_record, interleave_stereo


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

    def test_audio_format_rejects_non_codec_sample_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text("[audio]\nsample_rate = 44100\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_bridge_settings(config)

    def test_stereo2_configuration_requires_two_output_channels(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text(
                '[audio]\nmode = "stereo2"\nchannels = 2\n',
                encoding="utf-8",
            )
            settings = load_bridge_settings(config)
        self.assertEqual(settings.audio.mode, "stereo2")
        self.assertEqual(settings.audio.channels, 2)

    def test_stereo_interleaves_left_and_right_pcm(self):
        left = struct.pack("<hh", 1000, -1000)
        right = struct.pack("<hh", 2000, -2000)
        self.assertEqual(
            interleave_stereo(left, right, frame_bytes=4),
            struct.pack("<hhhh", 1000, 2000, -1000, -2000),
        )

    def test_stereo_mixer_pads_an_idle_side_with_silence(self):
        left = struct.pack("<h", 1200)
        mixed = interleave_stereo(left, b"", frame_bytes=2)
        self.assertEqual(mixed, struct.pack("<hh", 1200, 0))

    def test_traffic_record_contains_usage_and_payload_length(self):
        payload = b"\x55" * 1380
        record = encode_traffic_record(7, payload)
        self.assertEqual(record[:4], b"TPA1")
        self.assertEqual(record[4], 7)
        self.assertEqual(int.from_bytes(record[5:7], "big"), 1380)
        self.assertEqual(record[7:], payload)

    def test_two_usage_decoders_are_routed_to_stereo_speaker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cdecoder, sdecoder, aplay = root / "cdecoder", root / "sdecoder", root / "aplay"
            output, config = root / "stereo.raw", root / "config.toml"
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
                '[audio]\nenabled = true\nmode = "stereo2"\nchannels = 2\n'
                'local_enabled = true\nqueue_chunks = 8\n'
                f'cdecoder_path = "{cdecoder}"\nsdecoder_path = "{sdecoder}"\n'
                f'aplay_path = "{aplay}"\nlog_path = "{root / "audio.log"}"\n'
                '[icecast]\nenabled = false\n',
                encoding="utf-8",
            )
            left_pcm = struct.pack("<h", 1200) * 690
            right_pcm = struct.pack("<h", -2300) * 690
            framed = (
                encode_traffic_record(3, left_pcm)
                + encode_traffic_record(11, right_pcm)
            )
            with patch.dict(os.environ, {"TETRA_TEST_PCM_OUT": str(output)}):
                result = run_bridge(config, io.BytesIO(framed), multi=True)
            self.assertEqual(result, 0)
            stereo = output.read_bytes()
            self.assertGreater(len(stereo), 0)
            complete_frames = stereo[:len(stereo) - (len(stereo) % 4)]
            sample_pairs = list(struct.iter_unpack("<hh", complete_frames))
            left_samples = [left for left, _right in sample_pairs]
            right_samples = [right for _left, right in sample_pairs]
            self.assertIn(1200, left_samples)
            self.assertIn(-2300, right_samples)

    def test_stereo_channel_count_is_passed_to_libshout(self):
        audio = AudioSettings(local_enabled=False, channels=2)
        icecast = IcecastSettings(
            enabled=True, host="127.0.0.1", port=8080,
            password_env="TETRA_TEST_ICECAST_PASSWORD",
        )
        with patch.dict(os.environ, {"TETRA_TEST_ICECAST_PASSWORD": "secret"}):
            with patch("tetra_pi.audio_bridge.LibShoutClient") as client_class:
                sink = IcecastSink(audio, icecast)
                self.assertTrue(sink._try_connect())
                client_class.assert_called_once_with(
                    icecast, "secret", channels=2,
                )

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

    def test_icecast_mount_starts_with_silence_before_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_ffmpeg = root / "ffmpeg"
            fake_ffmpeg.write_text(
                "#!/usr/bin/env python3\\n"
                "import sys\\n"
                "while True:\\n"
                "    block = sys.stdin.buffer.read(640)\\n"
                "    if not block:\\n"
                "        break\\n"
                "    sys.stdout.buffer.write(block)\\n"
                "    sys.stdout.buffer.flush()\\n",
                encoding="utf-8",
            )
            fake_ffmpeg.chmod(0o755)

            connected = threading.Event()
            silence_sent = threading.Event()
            real_audio_sent = threading.Event()
            sent_chunks = []
            all_sent = bytearray()

            class FakeShout:
                channels = None

                def __init__(self, _settings, _password, channels=1):
                    type(self).channels = channels

                def connect(self):
                    connected.set()

                def send(self, data):
                    chunk = bytes(data)
                    sent_chunks.append(chunk)
                    all_sent.extend(chunk)
                    if chunk and not any(chunk):
                        silence_sent.set()
                    if b"\\x11" in chunk:
                        real_audio_sent.set()

                def close(self):
                    pass

            audio = AudioSettings(
                local_enabled=False, sample_rate=8000, channels=2, queue_chunks=8,
            )
            icecast = IcecastSettings(
                enabled=True, host="127.0.0.1", port=8080,
                mount="/keepalive-test", username="source",
                password_env="TETRA_TEST_ICECAST_PASSWORD",
                ffmpeg_path=str(fake_ffmpeg), reconnect_seconds=1,
            )

            with patch.dict(os.environ, {"TETRA_TEST_ICECAST_PASSWORD": "secret"}):
                with patch("tetra_pi.audio_bridge.ctypes.util.find_library", return_value="libshout-test.so"):
                    with patch("tetra_pi.audio_bridge.ctypes.CDLL", return_value=object()):
                        with patch("tetra_pi.audio_bridge.LibShoutClient", FakeShout):
                            sink = IcecastSink(audio, icecast)
                            sink.start()
                            try:
                                self.assertTrue(connected.wait(3), "Icecast source was not opened without call audio")
                                self.assertTrue(silence_sent.wait(3), "silent PCM did not reach the Icecast sender")
                                self.assertEqual(FakeShout.channels, 2)
                                sink.put(bytes([0x11]) * 640)
                                self.assertTrue(real_audio_sent.wait(3), "decoded PCM did not reach the Icecast sender")
                            finally:
                                sink.close()

            self.assertTrue(sent_chunks)
            self.assertEqual(sent_chunks[0], bytes(len(sent_chunks[0])))
            self.assertIn(0x11, all_sent)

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
