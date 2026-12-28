"""Telive ACELP playback bridge to ALSA and optional Icecast MP3."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .config import ConfigError

LOG = logging.getLogger("tetra_pi.audio")
_STOP = object()


@dataclass(frozen=True)
class AudioSettings:
    enabled: bool = True
    mode: str = "single"
    sample_rate: int = 8000
    channels: int = 1
    stream_idle_timeout_seconds: float = 8.0
    local_enabled: bool = True
    aplay_path: str = "aplay"
    alsa_device: str = "default"
    cdecoder_path: str = "/tetra/bin/cdecoder"
    sdecoder_path: str = "/tetra/bin/sdecoder"
    queue_chunks: int = 24
    log_path: str = "/var/lib/tetra-pi/audio.log"


@dataclass(frozen=True)
class IcecastSettings:
    enabled: bool = False
    tls_enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    mount: str = "/tetra.mp3"
    username: str = "source"
    password_env: str = "TETRA_PI_ICECAST_PASSWORD"
    bitrate_kbps: int = 24
    gain_db: float = 6.0
    ffmpeg_path: str = "ffmpeg"
    libshout_path: str | None = None
    reconnect_seconds: float = 5.0


@dataclass(frozen=True)
class BridgeSettings:
    audio: AudioSettings
    icecast: IcecastSettings


def _bool(table: dict, key: str, default: bool, section: str) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"'{section}.{key}' mesti true atau false.")
    return value


def _int(table: dict, key: str, default: int, low: int, high: int, section: str) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ConfigError(f"'{section}.{key}' mesti integer antara {low} hingga {high}.")
    return value


def _float(
    table: dict, key: str, default: float, low: float, high: float, section: str
) -> float:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"'{section}.{key}' mesti nombor.")
    result = float(value)
    if not low <= result <= high:
        raise ConfigError(f"'{section}.{key}' mesti antara {low:g} hingga {high:g}.")
    return result


def _str(table: dict, key: str, default: str, section: str) -> str:
    value = table.get(key, default)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"'{section}.{key}' mesti string tidak kosong.")
    return value


def load_bridge_settings(config_path: str | Path) -> BridgeSettings:
    path = Path(config_path).expanduser()
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Tidak dapat membaca konfigurasi audio {path}: {exc}") from exc

    audio_raw = raw.get("audio", {})
    ice_raw = raw.get("icecast", {})
    if not isinstance(audio_raw, dict) or not isinstance(ice_raw, dict):
        raise ConfigError("[audio] dan [icecast] mesti table TOML.")

    # Each ACELP decoder remains 8 kHz mono S16_LE. In stereo2 mode two
    # independent mono decoder outputs are routed to Left and Right.
    mode = _str(audio_raw, "mode", "single", "audio")
    if mode not in {"single", "stereo2"}:
        raise ConfigError("'audio.mode' mesti 'single' atau 'stereo2'.")
    output_channels = 1 if mode == "single" else 2
    channels = _int(audio_raw, "channels", output_channels, output_channels, output_channels, "audio")
    idle_timeout = audio_raw.get("stream_idle_timeout_seconds", 8.0)
    if isinstance(idle_timeout, bool) or not isinstance(idle_timeout, (int, float)) or not 2 <= float(idle_timeout) <= 60:
        raise ConfigError("'audio.stream_idle_timeout_seconds' mesti antara 2 hingga 60.")
    audio = AudioSettings(
        enabled=_bool(audio_raw, "enabled", True, "audio"),
        mode=mode,
        sample_rate=_int(audio_raw, "sample_rate", 8000, 8000, 8000, "audio"),
        channels=channels,
        stream_idle_timeout_seconds=float(idle_timeout),
        local_enabled=_bool(audio_raw, "local_enabled", True, "audio"),
        aplay_path=_str(audio_raw, "aplay_path", "aplay", "audio"),
        alsa_device=_str(audio_raw, "alsa_device", "default", "audio"),
        cdecoder_path=_str(audio_raw, "cdecoder_path", "/tetra/bin/cdecoder", "audio"),
        sdecoder_path=_str(audio_raw, "sdecoder_path", "/tetra/bin/sdecoder", "audio"),
        queue_chunks=_int(audio_raw, "queue_chunks", 24, 2, 512, "audio"),
        log_path=_str(audio_raw, "log_path", "/var/lib/tetra-pi/audio.log", "audio"),
    )

    reconnect = ice_raw.get("reconnect_seconds", 5.0)
    if isinstance(reconnect, bool) or not isinstance(reconnect, (int, float)) or not 1 <= float(reconnect) <= 300:
        raise ConfigError("'icecast.reconnect_seconds' mesti antara 1 hingga 300.")
    libshout = ice_raw.get("libshout_path")
    if libshout is not None and (not isinstance(libshout, str) or not libshout):
        raise ConfigError("'icecast.libshout_path' mesti string tidak kosong atau tidak ditetapkan.")

    icecast = IcecastSettings(
        enabled=_bool(ice_raw, "enabled", False, "icecast"),
        tls_enabled=_bool(ice_raw, "tls", False, "icecast"),
        host=_str(ice_raw, "host", "127.0.0.1", "icecast"),
        port=_int(ice_raw, "port", 8000, 1, 65535, "icecast"),
        mount=_str(ice_raw, "mount", "/tetra.mp3", "icecast"),
        username=_str(ice_raw, "username", "source", "icecast"),
        password_env=_str(ice_raw, "password_env", "TETRA_PI_ICECAST_PASSWORD", "icecast"),
        bitrate_kbps=_int(ice_raw, "bitrate_kbps", 24, 16, 320, "icecast"),
        gain_db=_float(ice_raw, "gain_db", 6.0, -24.0, 24.0, "icecast"),
        ffmpeg_path=_str(ice_raw, "ffmpeg_path", "ffmpeg", "icecast"),
        libshout_path=libshout,
        reconnect_seconds=float(reconnect),
    )
    if not icecast.mount.startswith("/") or any(ch.isspace() for ch in icecast.mount):
        raise ConfigError("'icecast.mount' mesti bermula dengan '/' dan tidak mengandungi ruang.")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", icecast.password_env):
        raise ConfigError("'icecast.password_env' mesti nama environment variable yang sah.")
    if icecast.enabled and not os.environ.get(icecast.password_env):
        raise ConfigError(
            f"Icecast diaktifkan tetapi {icecast.password_env} tiada. "
            "Tetapkan dalam /etc/tetra-pi/icecast.env."
        )
    if audio.enabled and not (audio.local_enabled or icecast.enabled):
        raise ConfigError("Aktifkan sekurang-kurangnya audio.local_enabled atau icecast.enabled.")
    return BridgeSettings(audio=audio, icecast=icecast)


class BoundedFanout:
    """A slow sink cannot block the codec; discard oldest PCM on overload."""

    def __init__(self, size: int, name: str):
        self.queue: queue.Queue[bytes | object] = queue.Queue(maxsize=size)
        self.name = name
        self.dropped_chunks = 0

    def put(self, data: bytes) -> None:
        try:
            self.queue.put_nowait(data)
        except queue.Full:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                pass
            self.dropped_chunks += 1
            try:
                self.queue.put_nowait(data)
            except queue.Full:
                self.dropped_chunks += 1

    def close(self) -> None:
        try:
            self.queue.put_nowait(_STOP)
        except queue.Full:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                pass
            self.queue.put_nowait(_STOP)


class LocalAudioSink:
    def __init__(self, settings: AudioSettings):
        self.settings = settings
        self.fanout = BoundedFanout(settings.queue_chunks, "alsa")
        self.thread = threading.Thread(target=self._run, name="tetra-audio-alsa", daemon=True)
        self.process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        self.thread.start()

    def put(self, data: bytes) -> None:
        self.fanout.put(data)

    def _start_player(self) -> subprocess.Popen[bytes] | None:
        executable = (
            shutil.which(self.settings.aplay_path)
            if "/" not in self.settings.aplay_path
            else self.settings.aplay_path
        )
        if not executable:
            LOG.error("aplay tidak dijumpai; output speaker dinyahaktifkan.")
            return None
        command = [
            executable, "-q", "-t", "raw", "-f", "S16_LE",
            "-r", str(self.settings.sample_rate), "-c", str(self.settings.channels),
        ]
        if self.settings.alsa_device:
            command.extend(["-D", self.settings.alsa_device])
        try:
            return subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, bufsize=0,
            )
        except OSError as exc:
            LOG.error("Tidak dapat memulakan aplay: %s", exc)
            return None

    def _stop_player(self) -> None:
        if self.process is None:
            return
        try:
            if self.process.stdin:
                self.process.stdin.close()
            self.process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        self.process = None

    def _run(self) -> None:
        while True:
            item = self.fanout.queue.get()
            if item is _STOP:
                break
            if self.process is None or self.process.poll() is not None:
                self._stop_player()
                self.process = self._start_player()
            if self.process is None or self.process.stdin is None:
                continue
            try:
                self.process.stdin.write(item)
            except (BrokenPipeError, OSError) as exc:
                LOG.warning("Speaker audio terputus: %s", exc)
                self._stop_player()
        self._stop_player()
        if self.fanout.dropped_chunks:
            LOG.warning("ALSA membuang %d chunk audio akibat queue penuh.", self.fanout.dropped_chunks)

    def close(self) -> None:
        self.fanout.close()
        if self.thread.ident is not None:
            self.thread.join(timeout=5)


class LibShoutClient:
    """Minimal ctypes binding for the public libshout HTTP/MP3 source API."""

    SUCCESS = 0
    FORMAT_MP3 = 1
    USAGE_AUDIO = 1
    PROTOCOL_HTTP = 0

    def __init__(self, settings: IcecastSettings, password: str, channels: int = 1):
        library_path = settings.libshout_path or ctypes.util.find_library("shout")
        if not library_path:
            raise RuntimeError("libshout tidak dijumpai; pasang libshout3 dan libshout3-dev.")
        self.lib = ctypes.CDLL(library_path)
        self.settings = settings
        self.password = password
        self.channels = channels
        self.handle: int | None = None
        self._declare_api()
        self.lib.shout_init()

    def _declare_api(self) -> None:
        lib = self.lib
        lib.shout_init.argtypes, lib.shout_init.restype = [], None
        lib.shout_shutdown.argtypes, lib.shout_shutdown.restype = [], None
        lib.shout_new.argtypes, lib.shout_new.restype = [], ctypes.c_void_p
        lib.shout_free.argtypes, lib.shout_free.restype = [ctypes.c_void_p], None
        lib.shout_get_error.argtypes, lib.shout_get_error.restype = [ctypes.c_void_p], ctypes.c_char_p
        for name in ("shout_set_host", "shout_set_user", "shout_set_password", "shout_set_mount"):
            getattr(lib, name).argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            getattr(lib, name).restype = ctypes.c_int
        lib.shout_set_port.argtypes = [ctypes.c_void_p, ctypes.c_ushort]
        lib.shout_set_port.restype = ctypes.c_int
        lib.shout_set_protocol.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        lib.shout_set_protocol.restype = ctypes.c_int
        if hasattr(lib, "shout_set_tls"):
            lib.shout_set_tls.argtypes, lib.shout_set_tls.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_int
        if hasattr(lib, "shout_set_content_format"):
            lib.shout_set_content_format.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_char_p,
            ]
            lib.shout_set_content_format.restype = ctypes.c_int
        else:
            lib.shout_set_format.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            lib.shout_set_format.restype = ctypes.c_int
        if hasattr(lib, "shout_set_audio_info"):
            lib.shout_set_audio_info.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
            lib.shout_set_audio_info.restype = ctypes.c_int
        lib.shout_open.argtypes, lib.shout_open.restype = [ctypes.c_void_p], ctypes.c_int
        lib.shout_close.argtypes, lib.shout_close.restype = [ctypes.c_void_p], ctypes.c_int
        lib.shout_send.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_size_t,
        ]
        lib.shout_send.restype = ctypes.c_int
        lib.shout_sync.argtypes, lib.shout_sync.restype = [ctypes.c_void_p], None

    def _check(self, code: int, action: str) -> None:
        if code == self.SUCCESS:
            return
        detail = "unknown error"
        if self.handle:
            raw = self.lib.shout_get_error(self.handle)
            if raw:
                detail = raw.decode("utf-8", errors="replace")
        raise RuntimeError(f"libshout {action} gagal: {detail} (code={code})")

    def connect(self) -> None:
        self.close()
        handle = self.lib.shout_new()
        if not handle:
            raise RuntimeError("libshout tidak dapat memperuntukkan shout_t.")
        self.handle = handle
        values = (
            ("shout_set_host", self.settings.host.encode()),
            ("shout_set_port", self.settings.port),
            ("shout_set_user", self.settings.username.encode()),
            ("shout_set_password", self.password.encode()),
            ("shout_set_mount", self.settings.mount.encode()),
            ("shout_set_protocol", self.PROTOCOL_HTTP),
        )
        try:
            for name, value in values:
                self._check(getattr(self.lib, name)(handle, value), name)
            if hasattr(self.lib, "shout_set_tls"):
                # libshout constants: 0=disabled, 11=RFC2818 (HTTPS).
                self._check(self.lib.shout_set_tls(handle, 11 if self.settings.tls_enabled else 0), "set_tls")
            elif self.settings.tls_enabled:
                raise RuntimeError("Versi libshout ini tidak menyokong TLS.")
            if hasattr(self.lib, "shout_set_content_format"):
                self._check(
                    self.lib.shout_set_content_format(
                        handle, self.FORMAT_MP3, self.USAGE_AUDIO, None,
                    ),
                    "set_content_format",
                )
            else:
                self._check(self.lib.shout_set_format(handle, self.FORMAT_MP3), "set_format")
            if hasattr(self.lib, "shout_set_audio_info"):
                for key, value in (
                    (b"bitrate", str(self.settings.bitrate_kbps).encode()),
                    (b"samplerate", b"8000"),
                    (b"channels", str(self.channels).encode()),
                ):
                    self._check(self.lib.shout_set_audio_info(handle, key, value), "set_audio_info")
            self._check(self.lib.shout_open(handle), "open")
            LOG.info(
                "Icecast tersambung ke %s:%s%s.",
                self.settings.host, self.settings.port, self.settings.mount,
            )
        except Exception:
            self.close()
            raise

    def send(self, data: bytes) -> None:
        if not self.handle:
            raise RuntimeError("Sambungan Icecast belum dibuka.")
        buffer = ctypes.create_string_buffer(data)
        pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
        self._check(self.lib.shout_send(self.handle, pointer, len(data)), "send")
        self.lib.shout_sync(self.handle)

    def close(self) -> None:
        if self.handle:
            try:
                self.lib.shout_close(self.handle)
            except Exception:
                pass
            self.lib.shout_free(self.handle)
            self.handle = None
            self.lib.shout_shutdown()


class IcecastSink:
    def __init__(self, audio: AudioSettings, settings: IcecastSettings):
        self.audio = audio
        self.settings = settings
        self.password = os.environ[settings.password_env]
        self.fanout = BoundedFanout(audio.queue_chunks, "icecast")
        self.process: subprocess.Popen[bytes] | None = None
        self.sender: LibShoutClient | None = None
        self.input_thread = threading.Thread(target=self._feed_encoder, name="tetra-audio-ffmpeg-in", daemon=True)
        self.output_thread = threading.Thread(target=self._send_encoded, name="tetra-audio-icecast", daemon=True)

    def start(self) -> None:
        library_path = self.settings.libshout_path or ctypes.util.find_library("shout")
        if not library_path:
            raise RuntimeError("libshout tidak dijumpai; pasang libshout3 dan libshout3-dev.")
        try:
            ctypes.CDLL(library_path)
        except OSError as exc:
            raise RuntimeError(f"Tidak dapat memuat libshout ({library_path}): {exc}") from exc
        executable = (
            shutil.which(self.settings.ffmpeg_path)
            if "/" not in self.settings.ffmpeg_path
            else self.settings.ffmpeg_path
        )
        if not executable:
            raise RuntimeError(f"ffmpeg tidak dijumpai: {self.settings.ffmpeg_path}")
        command = self._encoder_command(executable)
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0,
        )
        self.input_thread.start()
        self.output_thread.start()

    def _encoder_command(self, executable: str) -> list[str]:
        return [
            executable, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", "s16le", "-ar", str(self.audio.sample_rate), "-ac", str(self.audio.channels),
            "-i", "pipe:0", "-vn",
            "-af", f"volume={self.settings.gain_db:.2f}dB,"
                   "alimiter=limit=0.891251:level=false",
            "-c:a", "libmp3lame",
            "-b:a", f"{self.settings.bitrate_kbps}k", "-f", "mp3", "pipe:1",
        ]

    def put(self, data: bytes) -> None:
        self.fanout.put(data)

    def _feed_encoder(self) -> None:
        assert self.process and self.process.stdin
        # Keep the Icecast source alive even before the first decoded call.
        # At 8 kHz this is 160 samples (20 ms) per channel; S16_LE uses
        # two bytes per sample. Silence is injected only into the Icecast
        # encoder queue and never reaches the local ALSA output.
        frame_samples = max(1, self.audio.sample_rate // 50)
        frame_bytes = frame_samples * self.audio.channels * 2
        frame_interval = frame_samples / self.audio.sample_rate
        silence_frame = bytes(frame_bytes)
        pending = bytearray()
        stopping = False
        next_frame_at = time.monotonic()
        while True:
            # Telive delivers TRA frames in bursts. Drain the queue without
            # blocking, then emit at most one PCM frame on each real-time tick
            # so FFmpeg sees the same steady cadence as the TETRA air interface.
            while not stopping and len(pending) < frame_bytes:
                try:
                    item = self.fanout.queue.get_nowait()
                except queue.Empty:
                    break
                if item is _STOP:
                    stopping = True
                    break
                pending.extend(item)

            if stopping and len(pending) < frame_bytes:
                break
            if len(pending) >= frame_bytes:
                frame = bytes(pending[:frame_bytes])
                del pending[:frame_bytes]
            else:
                frame = silence_frame
            try:
                self.process.stdin.write(frame)
            except (BrokenPipeError, OSError) as exc:
                LOG.error("Input FFmpeg terhenti: %s", exc)
                break

            next_frame_at += frame_interval
            delay = next_frame_at - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                # Do not catch up a late tick by writing queued audio in a
                # burst; doing so recreates the choppiness this pacing avoids.
                next_frame_at = time.monotonic()
        try:
            self.process.stdin.close()
        except OSError:
            pass

    def _try_connect(self) -> bool:
        try:
            self.sender = LibShoutClient(
                self.settings, self.password, channels=self.audio.channels,
            )
            self.sender.connect()
            return True
        except Exception as exc:
            LOG.warning("Icecast belum tersedia: %s", exc)
            if self.sender:
                self.sender.close()
                self.sender = None
            return False

    def _send_encoded(self) -> None:
        assert self.process and self.process.stdout
        retry_at = 0.0
        while True:
            try:
                data = self.process.stdout.read(8192)
            except OSError as exc:
                LOG.error("Gagal membaca output FFmpeg: %s", exc)
                break
            if not data:
                break
            if self.sender is None:
                if time.monotonic() < retry_at:
                    continue
                if not self._try_connect():
                    retry_at = time.monotonic() + self.settings.reconnect_seconds
                    continue
            try:
                assert self.sender
                self.sender.send(data)
            except Exception as exc:
                LOG.warning("Sambungan Icecast terputus: %s", exc)
                if self.sender:
                    self.sender.close()
                    self.sender = None
                retry_at = time.monotonic() + self.settings.reconnect_seconds
        if self.sender:
            self.sender.close()
            self.sender = None
        if self.fanout.dropped_chunks:
            LOG.warning("Icecast membuang %d chunk PCM akibat queue penuh.", self.fanout.dropped_chunks)

    def close(self) -> None:
        self.fanout.close()
        if self.input_thread.ident is not None:
            self.input_thread.join(timeout=5)
        if self.process is not None:
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
        if self.output_thread.ident is not None:
            self.output_thread.join(timeout=5)
        if self.process and self.process.stdout and not self.process.stdout.closed:
            self.process.stdout.close()


class AudioOutputs:
    def __init__(self, settings: BridgeSettings):
        self.sinks: list[LocalAudioSink | IcecastSink] = []
        if settings.audio.local_enabled:
            self.sinks.append(LocalAudioSink(settings.audio))
        if settings.icecast.enabled:
            self.sinks.append(IcecastSink(settings.audio, settings.icecast))

    def start(self) -> None:
        for sink in self.sinks:
            sink.start()

    def publish(self, pcm: bytes) -> None:
        for sink in self.sinks:
            sink.put(pcm)

    def close(self) -> None:
        for sink in self.sinks:
            try:
                sink.close()
            except Exception:
                LOG.exception("Gagal menutup output audio %s.", type(sink).__name__)


def _configure_logging(settings: AudioSettings) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    try:
        path = Path(settings.log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        from logging.handlers import RotatingFileHandler
        handlers.append(RotatingFileHandler(path, maxBytes=2_000_000, backupCount=2))
    except OSError as exc:
        handlers[0].setLevel(logging.ERROR)
        print(f"Audio log file tidak boleh dibuka: {exc}", file=sys.stderr)
    logging.basicConfig(
        level=os.environ.get("TETRA_PI_AUDIO_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def run_bridge(
    config_path: str | Path,
    input_stream: BinaryIO | None = None,
    *,
    multi: bool = False,
) -> int:
    try:
        settings = load_bridge_settings(config_path)
    except ConfigError as exc:
        print(f"tetra-pi audio: {exc}", file=sys.stderr)
        return 2
    if not settings.audio.enabled:
        print("tetra-pi audio: bridge audio dinyahaktifkan dalam konfigurasi.", file=sys.stderr)
        return 2

    if multi:
        if settings.audio.mode != "stereo2":
            print("tetra-pi audio: Telive --multi memerlukan [audio] mode = \"stereo2\".", file=sys.stderr)
            return 2
        _configure_logging(settings.audio)
        from .multi_audio import run_multi_bridge
        return run_multi_bridge(settings, input_stream or sys.stdin.buffer)

    if settings.audio.mode != "single":
        print("tetra-pi audio: mode stereo2 mesti dimulakan oleh Telive dengan tplay --multi.", file=sys.stderr)
        return 2

    _configure_logging(settings.audio)
    stream = input_stream or sys.stdin.buffer
    outputs: AudioOutputs | None = None
    cproc: subprocess.Popen[bytes] | None = None
    sproc: subprocess.Popen[bytes] | None = None
    feeder: threading.Thread | None = None

    def feed_acelp() -> None:
        assert cproc and cproc.stdin
        try:
            reader = getattr(stream, "read1", stream.read)
            while block := reader(4096):
                cproc.stdin.write(block)
        except (BrokenPipeError, OSError) as exc:
            LOG.warning("Decoder ACELP menutup input: %s", exc)
        finally:
            try:
                cproc.stdin.close()
            except OSError:
                pass

    try:
        for executable in (settings.audio.cdecoder_path, settings.audio.sdecoder_path):
            if not shutil.which(executable) and not Path(executable).is_file():
                raise RuntimeError(f"Codec binary tidak dijumpai: {executable}")
        cproc = subprocess.Popen(
            [settings.audio.cdecoder_path, "/dev/stdin", "/dev/stdout"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0,
        )
        assert cproc.stdout
        sproc = subprocess.Popen(
            [settings.audio.sdecoder_path, "/dev/stdin", "/dev/stdout"],
            stdin=cproc.stdout, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0,
        )
        cproc.stdout.close()

        outputs = AudioOutputs(settings)
        outputs.start()
        feeder = threading.Thread(target=feed_acelp, name="tetra-acelp-input", daemon=True)
        feeder.start()

        assert sproc.stdout
        while block := sproc.stdout.read(4096):
            outputs.publish(block)
        feeder.join(timeout=5)
        c_code, s_code = cproc.wait(timeout=5), sproc.wait(timeout=5)
        if c_code or s_code:
            LOG.error("Speech decoder tamat dengan kod cdecoder=%s sdecoder=%s.", c_code, s_code)
            return 1
        return 0
    except Exception:
        LOG.exception("Audio bridge gagal.")
        return 1
    finally:
        if outputs:
            outputs.close()
        for proc in (sproc, cproc):
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if proc:
                for pipe in (proc.stdin, proc.stdout):
                    if pipe and not pipe.closed:
                        try:
                            pipe.close()
                        except OSError:
                            pass
        if feeder and feeder.is_alive():
            feeder.join(timeout=1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tplay", description="Telive ACELP to ALSA/Icecast audio bridge",
    )
    parser.add_argument("--config", default="/etc/tetra-pi/config.toml")
    parser.add_argument(
        "--multi", action="store_true",
        help="terima rekod TRA berbingkai dan mainkan maksimum dua usage secara stereo",
    )
    args = parser.parse_args(argv)
    return run_bridge(args.config, multi=args.multi)


if __name__ == "__main__":
    raise SystemExit(main())
