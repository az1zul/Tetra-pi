"""Two-usage TETRA ACELP decoder pool with left/right PCM routing."""

from __future__ import annotations

import logging
import os
import queue
import subprocess
import threading
import time
from typing import BinaryIO

from .audio_bridge import BridgeSettings

LOG = logging.getLogger("tetra_pi.audio.multi")
_STOP = object()

RECORD_MAGIC = b"TPA1"
RECORD_HEADER_SIZE = 7
TRAFFIC_PAYLOAD_SIZE = 1380
PCM_FRAME_BYTES = 320  # 20 ms at 8 kHz, mono S16_LE.


def encode_traffic_record(usage: int, payload: bytes) -> bytes:
    """Encode one Telive TRA payload as TPA1 + usage + big-endian length."""
    if not 1 <= usage <= 63:
        raise ValueError("usage mesti antara 1 hingga 63")
    if not 1 <= len(payload) <= 65535:
        raise ValueError("saiz payload mesti antara 1 hingga 65535 bait")
    return RECORD_MAGIC + bytes((usage,)) + len(payload).to_bytes(2, "big") + payload


def interleave_stereo(left: bytes, right: bytes, frame_bytes: int = PCM_FRAME_BYTES) -> bytes:
    """Interleave mono S16_LE samples; pad a missing/short side with silence."""
    if frame_bytes <= 0 or frame_bytes % 2:
        raise ValueError("frame_bytes mesti nombor genap positif")
    left = left[:frame_bytes]
    right = right[:frame_bytes]
    left = left[:len(left) - (len(left) % 2)].ljust(frame_bytes, b"\x00")
    right = right[:len(right) - (len(right) % 2)].ljust(frame_bytes, b"\x00")
    stereo = bytearray(frame_bytes * 2)
    for offset in range(0, frame_bytes, 2):
        target = offset * 2
        stereo[target:target + 2] = left[offset:offset + 2]
        stereo[target + 2:target + 4] = right[offset:offset + 2]
    return bytes(stereo)


class StereoPcmMixer:
    """Convert two independent mono decoder streams into one stereo stream."""

    def __init__(self, outputs, queue_chunks: int):
        self.outputs = outputs
        self.queue: queue.Queue[tuple[int, bytes] | object] = queue.Queue(
            maxsize=max(8, queue_chunks * 4)
        )
        self.pending = [bytearray(), bytearray()]
        self.dropped_chunks = 0
        self.thread = threading.Thread(target=self._run, name="tetra-stereo-mixer", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def put(self, side: int, data: bytes) -> None:
        if side not in (0, 1) or not data:
            return
        data = data[:len(data) - (len(data) % 2)]
        if not data:
            return
        item = (side, data)
        try:
            self.queue.put_nowait(item)
        except queue.Full:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                pass
            self.dropped_chunks += 1
            try:
                self.queue.put_nowait(item)
            except queue.Full:
                self.dropped_chunks += 1

    def _accept(self, item: tuple[int, bytes] | object) -> bool:
        if item is _STOP:
            return False
        side, data = item
        self.pending[side].extend(data)
        return True

    def _take(self, side: int) -> bytes:
        data = bytes(self.pending[side][:PCM_FRAME_BYTES])
        del self.pending[side][:PCM_FRAME_BYTES]
        return data

    def _run(self) -> None:
        stopping = False
        while True:
            if not any(self.pending) and not stopping:
                try:
                    stopping = not self._accept(self.queue.get(timeout=0.1))
                except queue.Empty:
                    continue

            while not stopping:
                try:
                    item = self.queue.get_nowait()
                except queue.Empty:
                    break
                stopping = not self._accept(item)

            if stopping and not any(self.pending):
                break
            if not any(self.pending):
                continue

            # Give the other decoder a short chance to contribute to this
            # stereo frame. A single active call is still emitted promptly.
            if not stopping and (
                len(self.pending[0]) < PCM_FRAME_BYTES
                or len(self.pending[1]) < PCM_FRAME_BYTES
            ):
                deadline = time.monotonic() + 0.008
                while time.monotonic() < deadline and not stopping:
                    try:
                        item = self.queue.get(timeout=max(0.001, deadline - time.monotonic()))
                    except queue.Empty:
                        break
                    stopping = not self._accept(item)
                    while not stopping:
                        try:
                            item = self.queue.get_nowait()
                        except queue.Empty:
                            break
                        stopping = not self._accept(item)

            if any(self.pending):
                left = self._take(0)
                right = self._take(1)
                self.outputs.publish(interleave_stereo(left, right))

        if self.dropped_chunks:
            LOG.warning("Stereo mixer membuang %d chunk PCM akibat queue penuh.", self.dropped_chunks)

    def close(self) -> None:
        if self.thread.ident is None:
            return
        try:
            self.queue.put_nowait(_STOP)
        except queue.Full:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                pass
            self.queue.put_nowait(_STOP)
        self.thread.join(timeout=5)


class UsageDecoder:
    """One isolated cdecoder/sdecoder pair for one Telive usage identifier."""

    def __init__(self, usage: int, side: int, settings, mixer: StereoPcmMixer):
        self.usage = usage
        self.side = side
        self.settings = settings
        self.mixer = mixer
        self.input_queue: queue.Queue[bytes | object] = queue.Queue(
            maxsize=settings.queue_chunks
        )
        self.cproc: subprocess.Popen[bytes] | None = None
        self.sproc: subprocess.Popen[bytes] | None = None
        self.writer: threading.Thread | None = None
        self.reader: threading.Thread | None = None
        self.dropped_frames = 0

    @property
    def healthy(self) -> bool:
        return bool(
            self.cproc and self.sproc
            and self.cproc.poll() is None and self.sproc.poll() is None
        )

    def start(self) -> None:
        for executable in (self.settings.cdecoder_path, self.settings.sdecoder_path):
            if not os.path.isfile(executable):
                raise RuntimeError(f"Codec binary tidak dijumpai: {executable}")
        self.cproc = subprocess.Popen(
            [self.settings.cdecoder_path, "/dev/stdin", "/dev/stdout"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0,
        )
        try:
            assert self.cproc.stdout
            self.sproc = subprocess.Popen(
                [self.settings.sdecoder_path, "/dev/stdin", "/dev/stdout"],
                stdin=self.cproc.stdout, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, bufsize=0,
            )
            self.cproc.stdout.close()
        except Exception:
            self.cproc.terminate()
            self.cproc.wait(timeout=2)
            raise

        self.writer = threading.Thread(
            target=self._write_frames, name=f"tetra-usage-{self.usage}-input", daemon=True
        )
        self.reader = threading.Thread(
            target=self._read_pcm, name=f"tetra-usage-{self.usage}-pcm", daemon=True
        )
        self.writer.start()
        self.reader.start()
        LOG.info(
            "Decoder usage %d diperuntukkan kepada channel %s.",
            self.usage, "Left" if self.side == 0 else "Right",
        )

    def put(self, payload: bytes) -> None:
        try:
            self.input_queue.put_nowait(payload)
        except queue.Full:
            try:
                self.input_queue.get_nowait()
            except queue.Empty:
                pass
            self.dropped_frames += 1
            try:
                self.input_queue.put_nowait(payload)
            except queue.Full:
                self.dropped_frames += 1

    def _write_frames(self) -> None:
        assert self.cproc and self.cproc.stdin
        try:
            while True:
                item = self.input_queue.get()
                if item is _STOP:
                    break
                self.cproc.stdin.write(item)
        except (BrokenPipeError, OSError) as exc:
            LOG.warning("Input decoder usage %d terhenti: %s", self.usage, exc)
        finally:
            try:
                self.cproc.stdin.close()
            except OSError:
                pass

    def _read_pcm(self) -> None:
        assert self.sproc and self.sproc.stdout
        reader = getattr(self.sproc.stdout, "read1", self.sproc.stdout.read)
        try:
            while block := reader(PCM_FRAME_BYTES):
                self.mixer.put(self.side, block)
        except (OSError, ValueError) as exc:
            LOG.warning("Output decoder usage %d terhenti: %s", self.usage, exc)

    def close(self) -> None:
        if self.writer and self.writer.is_alive():
            try:
                self.input_queue.put_nowait(_STOP)
            except queue.Full:
                try:
                    self.input_queue.get_nowait()
                except queue.Empty:
                    pass
                self.input_queue.put_nowait(_STOP)
            self.writer.join(timeout=2)

        # Let the codec flush buffered speech after its input reaches EOF.
        for process in (self.cproc, self.sproc):
            if process and process.poll() is None:
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        if self.writer:
            self.writer.join(timeout=2)
        if self.reader:
            self.reader.join(timeout=2)
        for process in (self.sproc, self.cproc):
            if process:
                for pipe in (process.stdin, process.stdout):
                    if pipe and not pipe.closed:
                        try:
                            pipe.close()
                        except OSError:
                            pass
        if self.dropped_frames:
            LOG.warning(
                "Decoder usage %d membuang %d frame kerana queue penuh.",
                self.usage, self.dropped_frames,
            )


class MultiUsageAudio:
    """Route up to two simultaneous Telive TRA usage IDs to L/R."""

    def __init__(self, settings, outputs):
        self.settings = settings
        self.outputs = outputs
        self.mixer = StereoPcmMixer(outputs, settings.queue_chunks)
        self.streams: dict[int, tuple[int, UsageDecoder, float]] = {}
        self.side_usage: list[int | None] = [None, None]
        self.dropped_usages: set[int] = set()
        self.mixer.start()

    def _release_expired(self, now: float) -> None:
        expired = [
            usage for usage, (_, _, last_seen) in self.streams.items()
            if now - last_seen > self.settings.stream_idle_timeout_seconds
        ]
        for usage in expired:
            side, decoder, _ = self.streams.pop(usage)
            self.side_usage[side] = None
            LOG.info("Usage %d tamat selepas idle; channel %s dibebaskan.",
                     usage, "Left" if side == 0 else "Right")
            decoder.close()

    def submit(self, usage: int, payload: bytes) -> None:
        if not 1 <= usage <= 63:
            raise ValueError(f"Usage ID tidak sah: {usage}")
        now = time.monotonic()
        self._release_expired(now)

        current = self.streams.get(usage)
        if current and not current[1].healthy:
            side, decoder, _ = self.streams.pop(usage)
            self.side_usage[side] = None
            decoder.close()
            current = None

        if current:
            side, decoder, _ = current
            self.streams[usage] = (side, decoder, now)
            decoder.put(payload)
            return

        try:
            side = self.side_usage.index(None)
        except ValueError:
            if usage not in self.dropped_usages:
                LOG.warning(
                    "Usage %d tidak dimainkan: kedua-dua saluran stereo sedang digunakan.",
                    usage,
                )
                self.dropped_usages.add(usage)
            return

        decoder = UsageDecoder(usage, side, self.settings, self.mixer)
        decoder.start()
        self.side_usage[side] = usage
        self.streams[usage] = (side, decoder, now)
        decoder.put(payload)
        self.dropped_usages.discard(usage)

    @staticmethod
    def _read_exact(stream: BinaryIO, count: int) -> bytes | None:
        data = bytearray()
        reader = getattr(stream, "read1", stream.read)
        while len(data) < count:
            block = reader(count - len(data))
            if not block:
                if not data:
                    return None
                raise ValueError("Rekod audio stereo terpotong pada EOF.")
            data.extend(block)
        return bytes(data)

    def consume(self, stream: BinaryIO) -> None:
        while True:
            magic = self._read_exact(stream, 4)
            if magic is None:
                return
            if magic != RECORD_MAGIC:
                raise ValueError(f"Magic protokol audio tidak sah: {magic!r}")
            metadata = self._read_exact(stream, 3)
            if metadata is None:
                raise ValueError("Header protokol audio tidak lengkap.")
            usage = metadata[0]
            length = int.from_bytes(metadata[1:3], "big")
            if not 1 <= usage <= 63 or length != TRAFFIC_PAYLOAD_SIZE:
                raise ValueError(
                    f"Header TRA tidak sah: usage={usage}, payload={length}."
                )
            payload = self._read_exact(stream, length)
            if payload is None:
                raise ValueError("Payload TRA tiada.")
            self.submit(usage, payload)

    def close(self) -> None:
        for usage, (_, decoder, _) in list(self.streams.items()):
            LOG.info("Menutup decoder usage %d.", usage)
            decoder.close()
        self.streams.clear()
        self.side_usage[:] = [None, None]
        self.mixer.close()


def run_multi_bridge(settings: BridgeSettings, input_stream: BinaryIO) -> int:
    """Run the stereo bridge using framed TRA input from patched Telive."""
    from .audio_bridge import AudioOutputs

    if settings.audio.mode != "stereo2" or settings.audio.channels != 2:
        LOG.error("Mod stereo2 memerlukan [audio] mode = \"stereo2\" dan channels = 2.")
        return 2

    outputs = AudioOutputs(settings)
    bridge: MultiUsageAudio | None = None
    try:
        outputs.start()
        bridge = MultiUsageAudio(settings.audio, outputs)
        bridge.consume(input_stream)
        return 0
    except Exception:
        LOG.exception("Multi-channel audio bridge gagal.")
        return 1
    finally:
        if bridge:
            bridge.close()
        outputs.close()
