"""Dashboard-backed GSSI allowlist and offline raw-ACELP recording worker."""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .dashboard_db import list_recording_gssis

LOG = logging.getLogger("tetra_pi.raw_recording")
_NAME = re.compile(r"^gssi-(\d+)_usage-(\d+)_cid-(\d+)_start-(\d+)\.raw\.ready$")
_ARCHIVE_NAME = re.compile(r"^gssi-(\d+)_usage-(\d+)_cid-(\d+)_start-(\d+)\.raw$")



def _decimal_network_code(value: str | None) -> str:
    """Return a network code as decimal; Telive may provide hexadecimal text."""
    if value is None:
        return "unknown"
    raw = str(value).strip()
    if not raw:
        return "unknown"
    try:
        if raw.lower().startswith("0x"):
            return str(int(raw, 16))
        if any(character in "abcdefABCDEF" for character in raw):
            return str(int(raw, 16))
        return str(int(raw, 10))
    except ValueError:
        return "unknown"


class RawRecordingService:
    """Synchronize dashboard REC groups and transcode completed clear-call files."""

    def __init__(
        self,
        database: str | Path,
        data_dir: str | Path,
        cdecoder: str = "/tetra/bin/cdecoder",
        sdecoder: str = "/tetra/bin/sdecoder",
        ffmpeg: str = "ffmpeg",
        interval: float = 1.0,
    ) -> None:
        self.database = Path(database)
        self.data_dir = Path(data_dir)
        self.raw_dir = self.data_dir / "raw-recordings"
        self.recordings_dir = self.data_dir / "recordings"
        self.allowlist = self.data_dir / "TETRA_rec_gssi.txt"
        self.cdecoder = cdecoder
        self.sdecoder = sdecoder
        self.ffmpeg = ffmpeg
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_error_log = 0.0

    def start(self) -> None:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._sync_allowlist()
        except Exception:
            # Recording is optional: do not prevent the receiver from starting
            # while the dashboard database is being initialized or migrated.
            LOG.exception("REC GSSI allowlist belum boleh disegerakkan; akan cuba semula.")
            self._last_error_log = time.monotonic()
        self._thread = threading.Thread(
            target=self._run, name="tetra-raw-recording", daemon=True
        )
        self._thread.start()
        LOG.info("Raw ACELP worker aktif; allowlist: %s", self.allowlist)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _sync_allowlist(self) -> None:
        groups = list_recording_gssis(self.database)
        normalized: list[str] = []
        for value in groups:
            if value.isdecimal() and 1 <= int(value) <= 0xFFFFFF:
                normalized.append(str(int(value)))
        payload = "".join(f"{value}\n" for value in sorted(set(normalized), key=int))
        current = self.allowlist.read_text(encoding="ascii") if self.allowlist.exists() else None
        if current == payload:
            return
        temporary = self.allowlist.with_suffix(".txt.tmp")
        temporary.write_text(payload, encoding="ascii")
        os.chmod(temporary, 0o640)
        os.replace(temporary, self.allowlist)
        LOG.info("REC GSSI allowlist dikemas kini: %d kumpulan.", len(normalized))

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._sync_allowlist()
                for raw_file in sorted(self.raw_dir.glob("*.raw.ready")):
                    if self._stop.is_set():
                        break
                    self._transcode(raw_file)
            except Exception:
                now = time.monotonic()
                if now - self._last_error_log >= 60:
                    LOG.exception("Ralat dalam raw ACELP worker; percubaan akan diteruskan.")
                    self._last_error_log = now
            self._stop.wait(self.interval)


    def _call_metadata(
        self, gssi: int, cid: int, started_epoch: int
    ) -> tuple[str, str, str]:
        """Resolve the non-group radio ID and decimal network for one recording."""
        try:
            with sqlite3.connect(self.database, timeout=10) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA busy_timeout=10000")
                rows = connection.execute(
                    """
                    SELECT id, source_call_id, started_at,
                           raw_ssi_1, raw_ssi_2, from_issi, to_issi, mcc, mnc
                    FROM calls
                    WHERE gssi=?
                    ORDER BY id DESC
                    LIMIT 500
                    """,
                    (str(gssi),),
                ).fetchall()
        except sqlite3.Error:
            LOG.exception(
                "Metadata panggilan tidak dapat dibaca untuk GSSI %s CID %s.",
                gssi, cid,
            )
            return "unknown", "unknown", "unknown"

        matches = []
        for row in rows:
            try:
                call_started = datetime.fromisoformat(str(row["started_at"])).astimezone()
            except (TypeError, ValueError):
                continue
            delta = abs(call_started.timestamp() - started_epoch)
            if delta <= 600:
                cid_mismatch = str(row["source_call_id"] or "") != str(cid)
                matches.append((cid_mismatch, delta, -int(row["id"]), row))
        if not matches:
            return "unknown", "unknown", "unknown"

        row = min(matches, key=lambda item: item[:3])[3]
        radio_id = "unknown"
        for value in (
            row["from_issi"], row["raw_ssi_1"], row["raw_ssi_2"], row["to_issi"],
        ):
            if value is None:
                continue
            try:
                candidate = str(int(str(value).strip(), 10))
            except ValueError:
                continue
            if candidate != str(gssi):
                radio_id = candidate
                break
        return (
            radio_id,
            _decimal_network_code(row["mcc"]),
            _decimal_network_code(row["mnc"]),
        )

    def _decode_raw_to_mp3(self, raw_file: Path, output: Path) -> None:
        """Decode an archived ACELP call and loudness-normalize it to MP3."""
        processes: list[subprocess.Popen] = []
        try:
            with raw_file.open("rb") as source:
                cproc = subprocess.Popen(
                    [self.cdecoder, "/dev/stdin", "/dev/stdout"],
                    stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                )
                processes.append(cproc)
                assert cproc.stdout is not None
                sproc = subprocess.Popen(
                    [self.sdecoder, "/dev/stdin", "/dev/stdout"],
                    stdin=cproc.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                )
                cproc.stdout.close()
                processes.append(sproc)
                assert sproc.stdout is not None
                ffproc = subprocess.Popen(
                    [
                        self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "s16le", "-ar", "8000", "-ac", "1", "-i", "pipe:0",
                        "-af", "loudnorm=I=-16:TP=-1.0:LRA=7,aformat=sample_fmts=s16:sample_rates=8000:channel_layouts=mono",
                        "-ar", "8000", "-ac", "1",
                        "-codec:a", "libmp3lame", "-b:a", "24k", "-f", "mp3",
                        str(output),
                    ],
                    stdin=sproc.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                )
                sproc.stdout.close()
                processes.append(ffproc)
                ff_error = ffproc.communicate(timeout=900)[1]
                s_code = sproc.wait(timeout=10)
                c_code = cproc.wait(timeout=10)
                if c_code or s_code or ffproc.returncode:
                    detail = ff_error.decode("utf-8", "replace")[-1000:]
                    raise RuntimeError(
                        f"decoder exit c={c_code} s={s_code} ffmpeg={ffproc.returncode}: {detail}"
                    )
            if not output.is_file() or output.stat().st_size < 128:
                raise RuntimeError("Output MP3 kosong atau tidak sah.")
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass

    def _normalize_mp3(self, source: Path, output: Path) -> None:
        """Normalize an existing MP3 when its lossless raw source is unavailable."""
        result = subprocess.run(
            [
                self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source),
                "-af", "loudnorm=I=-16:TP=-1.0:LRA=7,aformat=sample_fmts=s16:sample_rates=8000:channel_layouts=mono",
                "-ar", "8000", "-ac", "1",
                "-codec:a", "libmp3lame", "-b:a", "24k", "-f", "mp3",
                str(output),
            ],
            capture_output=True, timeout=900, check=False,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", "replace")[-1000:]
            raise RuntimeError(f"FFmpeg normalize exit={result.returncode}: {detail}")
        if not output.is_file() or output.stat().st_size < 128:
            raise RuntimeError("Output MP3 kosong atau tidak sah.")

    def _probe_duration(self, path: Path) -> float | None:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path),
            ],
            capture_output=True, text=True, timeout=15, check=False,
        )
        if result.returncode:
            return None
        try:
            duration = float(result.stdout.strip())
        except ValueError:
            return None
        return duration if duration >= 0 else None

    def normalize_existing(self, *, dry_run: bool = False) -> dict[str, int]:
        """Rebuild every stored recording at normalized loudness, preferring raw archives."""
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        raw_sources: dict[tuple[str, int], Path] = {}
        for source in self.raw_dir.glob("*.raw"):
            match = _ARCHIVE_NAME.match(source.name)
            if match:
                gssi, _usage, _cid, started_epoch = match.groups()
                raw_sources[(gssi, int(started_epoch))] = source

        with sqlite3.connect(self.database, timeout=10) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT id, gssi, file_path, started_at
                FROM recordings
                WHERE lower(format)='mp3'
                ORDER BY id
                """
            ).fetchall()

        counts = {"raw": 0, "mp3": 0, "missing": 0, "failed": 0}
        for row in rows:
            destination = Path(str(row["file_path"]))
            if not destination.is_file():
                counts["missing"] += 1
                LOG.warning("Rakaman #%s tiada; dilangkau: %s", row["id"], destination)
                continue
            try:
                started_epoch = int(datetime.fromisoformat(str(row["started_at"])).timestamp())
            except (TypeError, ValueError, OverflowError):
                started_epoch = -1
            source = raw_sources.get((str(row["gssi"] or ""), started_epoch))
            source_is_raw = source is not None
            if source is None:
                source = destination
            counts["raw" if source_is_raw else "mp3"] += 1
            LOG.info(
                "%s rakaman #%s dari %s",
                "Akan normalisasi" if dry_run else "Normalisasi",
                row["id"],
                "raw arkib" if source_is_raw else "MP3 sedia ada",
            )
            if dry_run:
                continue

            temporary = destination.with_name(f".{destination.stem}.normalized.tmp.mp3")
            try:
                if source_is_raw:
                    self._decode_raw_to_mp3(source, temporary)
                else:
                    self._normalize_mp3(source, temporary)
                os.replace(temporary, destination)
                duration = self._probe_duration(destination)
                with sqlite3.connect(self.database, timeout=10) as connection:
                    connection.execute("PRAGMA busy_timeout=10000")
                    connection.execute(
                        "UPDATE recordings SET duration_seconds=?, size_bytes=? WHERE id=?",
                        (duration, destination.stat().st_size, row["id"]),
                    )
            except Exception:
                counts["failed"] += 1
                temporary.unlink(missing_ok=True)
                LOG.exception("Gagal normalisasi rakaman #%s; fail asal dikekalkan.", row["id"])
        return counts

    def _transcode(self, raw_file: Path) -> None:
        match = _NAME.match(raw_file.name)
        if not match:
            LOG.warning("Nama fail raw tidak dikenali; fail dikekalkan: %s", raw_file)
            return
        gssi, _usage, cid, started_epoch = map(int, match.groups())
        if not raw_file.is_file() or raw_file.stat().st_size < 1380:
            LOG.warning("Rakaman raw terlalu kecil; fail dikekalkan: %s", raw_file)
            return

        started_at = datetime.fromtimestamp(started_epoch).astimezone()
        started = started_at.isoformat(timespec="seconds")
        radio_id, mcc, mnc = self._call_metadata(gssi, cid, started_epoch)
        base_stem = f"{started_at.strftime('%d%m%Y%H%M%S')}-{radio_id}-{gssi}-{mcc}_{mnc}"
        stem = base_stem
        collision = 1
        while (self.recordings_dir / f"{stem}.mp3").exists():
            collision += 1
            stem = f"{base_stem}-{collision}"
        output = self.recordings_dir / f"{stem}.mp3"
        temporary = self.recordings_dir / f".{stem}.mp3.tmp"
        if output.exists():
            raw_file.rename(raw_file.with_name(raw_file.name[:-len(".ready")] + ".duplicate"))
            return

        try:
            self._decode_raw_to_mp3(raw_file, temporary)
            os.replace(temporary, output)
            duration = self._probe_duration(output)
            with sqlite3.connect(self.database, timeout=10) as connection:
                connection.execute("PRAGMA busy_timeout=10000")
                connection.execute(
                    """INSERT OR IGNORE INTO recordings
                       (call_id, gssi, file_path, format, started_at, duration_seconds, size_bytes, state)
                       VALUES (NULL, ?, ?, 'mp3', ?, ?, ?, 'complete')""",
                    (str(gssi), str(output), started, duration, output.stat().st_size),
                )
            # Keep the raw source alongside the MP3 for reprocessing/audit.
            archived = raw_file.with_name(raw_file.name[:-len(".ready")])
            os.replace(raw_file, archived)
            LOG.info("Rakaman GSSI %s berjaya dinyahkod: %s", gssi, output.name)
        except Exception:
            LOG.exception("Gagal memproses rakaman %s; raw source dikekalkan.", raw_file)
            temporary.unlink(missing_ok=True)
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
