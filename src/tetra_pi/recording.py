"""Background conversion of Telive clear-TRA recordings into MP3 archive files.

Telive owns GSSI selection and raw TRA capture. This worker converts completed
files only; encrypted audio and decryption/key recovery are not supported.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import tomllib
from typing import Any

LOG = logging.getLogger("tetra_pi.recording")
_FILE_RE = re.compile(
    r"^traffic_(?P<stamp>\d{8}_\d{6})_idx(?P<usage>\d+)_callid(?P<cid>\d+)_"
    r"(?P<ssi1>\d+)_(?P<ssi2>\d+)_(?P<ssi3>\d+)\.out$"
)


@dataclass(frozen=True)
class RecordingSettings:
    enabled: bool = True
    input_directory: str = "/var/lib/tetra-pi/in"
    output_directory: str = "/var/lib/tetra-pi/recordings"
    database_path: str = "/var/lib/tetra-pi/dashboard.sqlite3"
    cdecoder_path: str = "/tetra/bin/cdecoder"
    sdecoder_path: str = "/tetra/bin/sdecoder"
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    poll_interval_seconds: float = 2.0
    bitrate_kbps: int = 24
    fallback_idle_seconds: int = 180


def load_recording_settings(config_path: str | Path) -> RecordingSettings:
    with Path(config_path).expanduser().open("rb") as handle:
        raw = tomllib.load(handle)
    section = raw.get("recording", {})
    telive = raw.get("telive", {})
    audio = raw.get("audio", {})
    if not all(isinstance(value, dict) for value in (section, telive, audio)):
        raise ValueError("[recording], [telive] dan [audio] mesti table TOML.")

    def path_value(key: str, default: str) -> str:
        value = section.get(key, default)
        if not isinstance(value, str) or not value:
            raise ValueError(f"recording.{key} mesti path string.")
        return value

    enabled = section.get("enabled", True)
    poll = section.get("poll_interval_seconds", 2.0)
    bitrate = section.get("bitrate_kbps", 24)
    idle = section.get("fallback_idle_seconds", 180)
    if not isinstance(enabled, bool):
        raise ValueError("recording.enabled mesti true atau false.")
    if isinstance(poll, bool) or not isinstance(poll, (int, float)) or not 0.5 <= float(poll) <= 60:
        raise ValueError("recording.poll_interval_seconds mesti antara 0.5 hingga 60.")
    if isinstance(bitrate, bool) or not isinstance(bitrate, int) or not 16 <= bitrate <= 128:
        raise ValueError("recording.bitrate_kbps mesti antara 16 hingga 128.")
    if isinstance(idle, bool) or not isinstance(idle, int) or not 30 <= idle <= 3600:
        raise ValueError("recording.fallback_idle_seconds mesti antara 30 hingga 3600.")

    return RecordingSettings(
        enabled=enabled,
        input_directory=path_value("input_directory", telive.get("out_dir", "/var/lib/tetra-pi/in")),
        output_directory=path_value("output_directory", "/var/lib/tetra-pi/recordings"),
        database_path=path_value("database_path", "/var/lib/tetra-pi/dashboard.sqlite3"),
        cdecoder_path=audio.get("cdecoder_path", "/tetra/bin/cdecoder"),
        sdecoder_path=audio.get("sdecoder_path", "/tetra/bin/sdecoder"),
        ffmpeg_path=section.get("ffmpeg_path", "ffmpeg"),
        ffprobe_path=section.get("ffprobe_path", "ffprobe"),
        poll_interval_seconds=float(poll),
        bitrate_kbps=bitrate,
        fallback_idle_seconds=idle,
    )


def _parse_source_name(path: Path) -> dict[str, Any] | None:
    match = _FILE_RE.match(path.name)
    if not match:
        return None
    try:
        started = datetime.strptime(match.group("stamp"), "%Y%m%d_%H%M%S")
    except ValueError:
        return None
    return {
        "started_at": started.isoformat(timespec="seconds"),
        "usage_id": str(int(match.group("usage"))),
        "call_identifier": str(int(match.group("cid"))),
        "ssis": [
            str(int(match.group("ssi1"))),
            str(int(match.group("ssi2"))),
            str(int(match.group("ssi3"))),
        ],
    }


def _ffprobe_duration(path: Path, executable: str) -> float | None:
    try:
        result = subprocess.run(
            [
                executable, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path),
            ],
            check=False, capture_output=True, text=True, timeout=15,
        )
        duration = float(result.stdout.strip()) if result.returncode == 0 else 0.0
        return duration if duration > 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


class RecordingWorker:
    """Convert Telive's completed raw TRA files independently of live playback."""

    def __init__(self, settings: RecordingSettings):
        self.settings = settings
        self.input_directory = Path(settings.input_directory).expanduser()
        self.output_directory = Path(settings.output_directory).expanduser()
        self.database = Path(settings.database_path).expanduser()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self._processing: set[str] = set()

    def start(self) -> None:
        if not self.settings.enabled:
            LOG.info("Automatic recording is disabled.")
            return
        if self.thread is not None and self.thread.is_alive():
            return
        self.input_directory.mkdir(parents=True, exist_ok=True)
        self.output_directory.mkdir(parents=True, exist_ok=True)
        self.stop_event.clear()
        self.thread = threading.Thread(
            target=self.run, name="tetra-recording-worker", daemon=True
        )
        self.thread.start()
        LOG.info(
            "Recorder worker started: input=%s output=%s idle-fallback=%ss",
            self.input_directory, self.output_directory,
            self.settings.fallback_idle_seconds,
        )

    def stop(self, timeout: float = 5.0) -> None:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=timeout)

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.process_pending()
            except Exception:
                LOG.exception("Recorder scan failed; it will retry.")
            self.stop_event.wait(self.settings.poll_interval_seconds)

    def process_pending(self) -> int:
        processed = 0
        for raw_file in sorted(self.input_directory.glob("traffic_*.out")):
            key = str(raw_file.resolve())
            if key in self._processing or not raw_file.is_file() or raw_file.stat().st_size <= 0:
                continue
            self._processing.add(key)
            try:
                if self.process_file(raw_file):
                    processed += 1
            except Exception:
                LOG.exception("Gagal menukar %s; fail sumber dikekalkan.", raw_file)
            finally:
                self._processing.discard(key)
        return processed

    def _metadata(self, parsed: dict[str, Any]) -> dict[str, Any] | None:
        with sqlite3.connect(self.database, timeout=10) as connection:
            connection.row_factory = sqlite3.Row
            candidate_ids = parsed["ssis"]
            placeholders = ",".join("?" for _ in candidate_ids)
            selected = connection.execute(
                f"SELECT gssi FROM recording_groups WHERE gssi IN ({placeholders})",
                candidate_ids,
            ).fetchall()
            selected_gssis = {row["gssi"] for row in selected}
            gssi = next((value for value in candidate_ids if value in selected_gssis), None)
            if not gssi:
                return None

            group = connection.execute(
                "SELECT label FROM groups WHERE gssi=? ORDER BY mcc,mnc LIMIT 1",
                (gssi,),
            ).fetchone()
            from_issi = next(
                (value for value in candidate_ids if value not in {gssi, "0"}),
                None,
            )
            receiver_id = "1"
            usage_id = parsed["usage_id"]
            call_row = connection.execute(
                """
                SELECT * FROM calls
                WHERE receiver_id=? AND usage_id=?
                  AND (gssi=? OR raw_ssi_1=? OR raw_ssi_2=?)
                ORDER BY ABS(julianday(started_at)-julianday(?)) ASC
                LIMIT 1
                """,
                (receiver_id,usage_id,gssi,gssi,gssi,parsed["started_at"]),
            ).fetchone()
            if call_row is not None:
                receiver_id = str(call_row["receiver_id"] or receiver_id)
                if not from_issi:
                    from_issi = next(
                        (value for value in (call_row["raw_ssi_1"],call_row["raw_ssi_2"])
                         if value and value != gssi),
                        None,
                    )
            release_seen = bool(
                call_row is not None and call_row["state"] == "released"
                and call_row["end_reason"] == "d-release"
            )
            return {
                "gssi": gssi,
                "from_issi": from_issi,
                "receiver_id": receiver_id,
                "usage_id": usage_id,
                "call_identifier": parsed["call_identifier"],
                "started_at": parsed["started_at"],
                "call_id": int(call_row["id"]) if call_row is not None else None,
                "source_call_id": (
                    call_row["source_call_id"] if call_row is not None
                    else f"RX{receiver_id}-IDX{usage_id}"
                ),
                "timeslot": call_row["timeslot"] if call_row is not None else None,
                "end_reason": "d-release" if release_seen else "uncertain-timeout",
                "group_label": group["label"] if group is not None else None,
            }

    def _decode_to_mp3(self, raw_file: Path, mp3_temp: Path) -> None:
        for executable in (self.settings.cdecoder_path,self.settings.sdecoder_path):
            if not Path(executable).is_file() and shutil.which(executable) is None:
                raise FileNotFoundError(f"Codec binary tidak dijumpai: {executable}")
        ffmpeg = shutil.which(self.settings.ffmpeg_path) or self.settings.ffmpeg_path
        if not Path(ffmpeg).is_file() and shutil.which(ffmpeg) is None:
            raise FileNotFoundError(f"FFmpeg tidak dijumpai: {self.settings.ffmpeg_path}")

        with raw_file.open("rb") as source:
            cproc = subprocess.Popen(
                [self.settings.cdecoder_path,"/dev/stdin","/dev/stdout"],
                stdin=source,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0,
            )
            assert cproc.stdout is not None
            try:
                sproc = subprocess.Popen(
                    [self.settings.sdecoder_path,"/dev/stdin","/dev/stdout"],
                    stdin=cproc.stdout,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0,
                )
            except Exception:
                cproc.kill()
                cproc.wait()
                raise
            cproc.stdout.close()
            assert sproc.stdout is not None
            try:
                ffproc = subprocess.Popen(
                    [
                        ffmpeg,"-nostdin","-hide_banner","-loglevel","error",
                        "-f","s16le","-ar","8000","-ac","1","-i","pipe:0",
                        "-vn","-c:a","libmp3lame","-b:a",f"{self.settings.bitrate_kbps}k",
                        "-f","mp3",str(mp3_temp),
                    ],
                    stdin=sproc.stdout,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                )
            except Exception:
                sproc.kill()
                cproc.kill()
                sproc.wait()
                cproc.wait()
                raise
            sproc.stdout.close()
            ff_code = ffproc.wait()
            s_code = sproc.wait()
            c_code = cproc.wait()
        if ff_code or s_code or c_code:
            raise RuntimeError(
                f"Decoder/encoder exit codes: cdecoder={c_code}, sdecoder={s_code}, ffmpeg={ff_code}"
            )
        if not mp3_temp.is_file() or mp3_temp.stat().st_size < 256:
            raise RuntimeError("FFmpeg tidak menghasilkan MP3 yang boleh digunakan.")

    def process_file(self, raw_file: Path) -> bool:
        with sqlite3.connect(self.database, timeout=10) as connection:
            existing = connection.execute(
                "SELECT 1 FROM recordings WHERE source_file=? LIMIT 1",
                (raw_file.name,),
            ).fetchone()
        if existing is not None:
            raw_file.unlink(missing_ok=True)
            return False

        parsed = _parse_source_name(raw_file)
        if parsed is None:
            LOG.warning("Nama fail rakaman mentah tidak dikenali: %s",raw_file.name)
            return False
        metadata = self._metadata(parsed)
        if metadata is None:
            # Keep captures whose REC selection changed before post-processing.
            LOG.warning("Tiada REC GSSI sepadan untuk %s; fail sumber dikekalkan.",raw_file.name)
            return False

        stamp = metadata["started_at"].replace("-","").replace(":","").replace("T","_")
        target = self.output_directory / (
            f"{stamp}_gssi{metadata['gssi']}_idx{metadata['usage_id']}_"
            f"cid{metadata['call_identifier']}.mp3"
        )
        if target.exists():
            target = self.output_directory / f"{target.stem}_{int(time.time())}.mp3"
        temporary = target.with_suffix(".mp3.part")
        try:
            self._decode_to_mp3(raw_file,temporary)
            os.replace(temporary,target)
            duration = _ffprobe_duration(target,self.settings.ffprobe_path)
            size = target.stat().st_size
            with sqlite3.connect(self.database,timeout=10) as connection:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO recordings(
                        call_id,gssi,file_path,format,started_at,duration_seconds,
                        size_bytes,state,source_file,source_call_id,call_identifier,
                        from_issi,receiver_id,usage_id,timeslot,end_reason
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        metadata["call_id"],metadata["gssi"],str(target),"mp3",
                        metadata["started_at"],duration,size,"complete",
                        raw_file.name,metadata["source_call_id"],metadata["call_identifier"],
                        metadata["from_issi"],metadata["receiver_id"],metadata["usage_id"],
                        metadata["timeslot"],metadata["end_reason"],
                    ),
                )
                connection.commit()
            raw_file.unlink(missing_ok=True)
            LOG.info(
                "Rakaman GSSI %s usage %s disimpan: %s (%s bytes).",
                metadata["gssi"],metadata["usage_id"],target.name,size,
            )
            return True
        except Exception:
            temporary.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            raise
