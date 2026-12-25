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

    def _transcode(self, raw_file: Path) -> None:
        match = _NAME.match(raw_file.name)
        if not match:
            LOG.warning("Nama fail raw tidak dikenali; fail dikekalkan: %s", raw_file)
            return
        gssi, usage, cid, started_epoch = map(int, match.groups())
        if not raw_file.is_file() or raw_file.stat().st_size < 1380:
            LOG.warning("Rakaman raw terlalu kecil; fail dikekalkan: %s", raw_file)
            return

        started = datetime.fromtimestamp(started_epoch).astimezone().isoformat(timespec="seconds")
        stem = f"{started_epoch}_gssi-{gssi}_cid-{cid}_usage-{usage}"
        output = self.recordings_dir / f"{stem}.mp3"
        temporary = self.recordings_dir / f".{stem}.mp3.tmp"
        if output.exists():
            raw_file.rename(raw_file.with_name(raw_file.name[:-len(".ready")] + ".duplicate"))
            return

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
                        "-codec:a", "libmp3lame", "-b:a", "24k", "-f", "mp3",
                        str(temporary),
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
            if not temporary.is_file() or temporary.stat().st_size < 128:
                raise RuntimeError("Output MP3 kosong atau tidak sah.")
            os.replace(temporary, output)
            with sqlite3.connect(self.database, timeout=10) as connection:
                connection.execute("PRAGMA busy_timeout=10000")
                connection.execute(
                    """INSERT OR IGNORE INTO recordings
                       (call_id, gssi, file_path, format, started_at, size_bytes, state)
                       VALUES (NULL, ?, ?, 'mp3', ?, ?, 'complete')""",
                    (str(gssi), str(output), started, output.stat().st_size),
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
