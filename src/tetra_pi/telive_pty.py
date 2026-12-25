"""Run Telive's curses UI inside a service-managed pseudo-terminal."""

from __future__ import annotations

import argparse
import errno
import fcntl
import logging
import os
import pty
import select
import signal
import sqlite3
import socket
import struct
import sys
import termios
import time
import tomllib
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG = logging.getLogger("tetra_pi.telive")
_STOP = False
_CHILD_PID: int | None = None


def _load_settings(config_path: str) -> dict:
    with open(config_path, "rb") as handle:
        raw = tomllib.load(handle)
    settings = raw.get("telive", {})
    if not isinstance(settings, dict):
        raise ValueError("Bahagian [telive] mesti table TOML.")
    audio = raw.get("audio", {})
    recording = raw.get("recording", {})
    if not isinstance(audio, dict):
        raise ValueError("Bahagian [audio] mesti table TOML.")
    if not isinstance(recording, dict):
        raise ValueError("Bahagian [recording] mesti table TOML.")
    audio_mode = audio.get("mode", "single")
    audio_channels = audio.get("channels", 2 if audio_mode == "stereo2" else 1)
    if audio_mode not in {"single", "stereo2"}:
        raise ValueError("audio.mode mesti 'single' atau 'stereo2'.")
    expected_channels = 1 if audio_mode == "single" else 2
    if isinstance(audio_channels, bool) or audio_channels != expected_channels:
        raise ValueError(
            f"audio.channels mesti {expected_channels} apabila audio.mode = '{audio_mode}'."
        )

    def get_string(key: str, default: str) -> str:
        value = settings.get(key, default)
        if not isinstance(value, str) or not value:
            raise ValueError(f"telive.{key} mesti string tidak kosong.")
        return value

    port = settings.get("port", 7379)
    rows = settings.get("terminal_rows", 60)
    columns = settings.get("terminal_columns", 203)
    timeout = settings.get("startup_timeout_seconds", 20)
    log_signalling = settings.get("log_signalling", True)
    if not isinstance(log_signalling, bool):
        raise ValueError("telive.log_signalling mesti true atau false.")
    for key, value, low, high in (
        ("port", port, 1, 65535),
        ("terminal_rows", rows, 20, 200),
        ("terminal_columns", columns, 80, 400),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"telive.{key} mesti antara {low} hingga {high}.")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= float(timeout) <= 300:
        raise ValueError("telive.startup_timeout_seconds mesti antara 1 hingga 300.")

    out_dir_value = Path(get_string("out_dir", "/var/lib/tetra-pi/in")).expanduser()
    recording_enabled = recording.get("enabled", True)
    if not isinstance(recording_enabled, bool):
        raise ValueError("recording.enabled mesti true atau false.")
    recording_idle = recording.get("fallback_idle_seconds", 180)
    if (
        isinstance(recording_idle, bool) or not isinstance(recording_idle, int)
        or not 30 <= recording_idle <= 3600
    ):
        raise ValueError("recording.fallback_idle_seconds mesti antara 30 hingga 3600.")
    rec_gssi_file = recording.get("group_file", str(out_dir_value.parent / "TETRA_rec_gssi.txt"))
    database_path = recording.get("database_path", str(out_dir_value.parent / "dashboard.sqlite3"))
    if not isinstance(rec_gssi_file, str) or not rec_gssi_file:
        raise ValueError("recording.group_file mesti path string.")
    if not isinstance(database_path, str) or not database_path:
        raise ValueError("recording.database_path mesti path string.")

    return {
        "rxx_path": Path(get_string("rxx_path", "/opt/tetra-pi/upstream/telive-2/rxx")).expanduser(),
        "working_directory": Path(get_string("working_directory", "/opt/tetra-pi/upstream/telive-2")).expanduser(),
        "port": port,
        "out_dir": out_dir_value,
        "rec_gssi_file": Path(rec_gssi_file).expanduser(),
        "database_path": Path(database_path).expanduser(),
        "recording_enabled": recording_enabled,
        "recording_idle": recording_idle,
        "log_file": Path(get_string("log_file", "/var/lib/tetra-pi/telive.log")).expanduser(),
        "console_log": Path(get_string("console_log", "/var/lib/tetra-pi/telive-console.log")).expanduser(),
        "rows": rows,
        "columns": columns,
        "startup_timeout": float(timeout),
        "audio_mode": audio_mode,
        "log_signalling": log_signalling,
    }


def _udp_port_bound(port: int) -> bool:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("127.0.0.1", port))
        return False
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            return True
        raise
    finally:
        probe.close()


def _handle_signal(signum: int, _frame: object) -> None:
    global _STOP
    _STOP = True
    if _CHILD_PID:
        try:
            os.killpg(_CHILD_PID, signal.SIGTERM)
        except ProcessLookupError:
            pass

def _sync_recording_groups(database: Path, destination: Path) -> list[str]:
    """Export the dashboard REC selection for the Telive C recorder."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    values: list[str] = []
    if database.is_file():
        try:
            with sqlite3.connect(database, timeout=5) as connection:
                values = [
                    str(row[0]) for row in connection.execute(
                        "SELECT gssi FROM recording_groups ORDER BY CAST(gssi AS INTEGER)"
                    ).fetchall()
                ]
        except sqlite3.Error as exc:
            LOG.warning("Tidak dapat membaca REC GSSI daripada SQLite: %s", exc)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text("".join(value + chr(10) for value in values), encoding="ascii")
    os.replace(temporary,destination)
    return values


def _recover_interrupted_recordings(out_dir: Path, database: Path, selected: set[str]) -> int:
    """Recover non-empty .tmp raw TRA files left by a previous Telive process."""
    if not database.is_file():
        return 0
    recovered = 0
    for temporary in out_dir.glob("traffic_*.tmp"):
        try:
            usage = str(int(temporary.stem.rsplit("_",1)[-1]))
            if temporary.stat().st_size <= 0:
                temporary.unlink(missing_ok=True)
                continue
            with sqlite3.connect(database,timeout=5) as connection:
                connection.row_factory = sqlite3.Row
                row = connection.execute(
                    """
                    SELECT gssi,raw_ssi_1,raw_ssi_2,call_identifier
                    FROM calls WHERE receiver_id='1' AND usage_id=?
                    ORDER BY started_at DESC LIMIT 1
                    """,
                    (usage,),
                ).fetchone()
            if row is None or str(row["gssi"] or "") not in selected:
                continue
            identities = [str(row["raw_ssi_1"] or "0"),str(row["raw_ssi_2"] or "0")]
            gssi = str(row["gssi"])
            if gssi not in identities:
                identities.insert(0,gssi)
            identities = (identities+["0","0","0"])[:3]
            timestamp = time.strftime("%Y%m%d_%H%M%S",time.localtime(temporary.stat().st_mtime))
            cid = int(row["call_identifier"] or 0)
            destination = out_dir / (
                f"traffic_{timestamp}_idx{usage}_callid{cid}_"
                f"{identities[0]}_{identities[1]}_{identities[2]}.out"
            )
            if destination.exists():
                destination = destination.with_name(
                    destination.stem+f"_recovered{int(temporary.stat().st_mtime)}.out"
                )
            os.replace(temporary,destination)
            recovered += 1
            LOG.warning("Rakaman sementara dipulihkan selepas restart: %s",destination.name)
        except (OSError,ValueError,sqlite3.Error) as exc:
            LOG.warning("Gagal memulihkan %s: %s",temporary,exc)
    return recovered




def run(config_path: str) -> int:
    global _CHILD_PID, _STOP
    _STOP = False
    settings = _load_settings(config_path)
    if not settings["rxx_path"].is_file():
        raise FileNotFoundError(f"Skrip rxx tidak dijumpai: {settings['rxx_path']}")
    if not settings["working_directory"].is_dir():
        raise FileNotFoundError(f"Direktori Telive tidak dijumpai: {settings['working_directory']}")

    settings["out_dir"].mkdir(parents=True, exist_ok=True)
    if settings["recording_enabled"]:
        selected_gssis = set(_sync_recording_groups(
            settings["database_path"],settings["rec_gssi_file"]
        ))
        _recover_interrupted_recordings(
            settings["out_dir"],settings["database_path"],selected_gssis
        )
    else:
        settings["rec_gssi_file"].parent.mkdir(parents=True,exist_ok=True)
        settings["rec_gssi_file"].write_text("",encoding="ascii")
    settings["log_file"].parent.mkdir(parents=True, exist_ok=True)
    settings["console_log"].parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            RotatingFileHandler(settings["console_log"], maxBytes=4_000_000, backupCount=2),
        ],
    )

    env = os.environ.copy()
    env.update({
        "TERM": "xterm",
        "TETRA_PORT": str(settings["port"]),
        "TETRA_OUTDIR": str(settings["out_dir"]),
        "TETRA_LOGFILE": str(settings["log_file"]),
        "TETRA_REC_GSSI_FILE": str(settings["rec_gssi_file"]),
        "TETRA_REC_TIMEOUT": str(settings["recording_idle"]),
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/tetra/bin",
    })
    if settings["audio_mode"] == "stereo2":
        env["TETRA_AUDIO_MODE"] = "stereo2"
    else:
        env.pop("TETRA_AUDIO_MODE", None)
    # Do not provide keys, key recovery, or decryption configuration.

    child_pid, master_fd = pty.fork()
    if child_pid == 0:
        try:
            os.chdir(settings["working_directory"])
            winsize = struct.pack("HHHH", settings["rows"], settings["columns"], 0, 0)
            fcntl.ioctl(0, termios.TIOCSWINSZ, winsize)
            os.execvpe(str(settings["rxx_path"]), [str(settings["rxx_path"])], env)
        except Exception as exc:
            os.write(2, f"Gagal menjalankan Telive rxx: {exc}\n".encode())
            os._exit(127)

    _CHILD_PID = child_pid
    previous = {}
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        previous[sig] = signal.signal(sig, _handle_signal)

    ready_deadline = time.monotonic() + settings["startup_timeout"]
    ready = False
    try:
        while not _STOP and time.monotonic() < ready_deadline:
            if _udp_port_bound(settings["port"]):
                ready = True
                break
            waited, status = os.waitpid(child_pid, os.WNOHANG)
            if waited == child_pid:
                child_pid = 0
                return os.waitstatus_to_exitcode(status)
            time.sleep(0.1)
        if ready:
            LOG.info("Telive sedia; UDP port %s telah dibuka.", settings["port"])
            if settings["log_signalling"]:
                try:
                    os.write(master_fd, b"l")
                    LOG.info("Telive signalling logging diaktifkan melalui kekunci 'l'.")
                except OSError as exc:
                    LOG.warning("Tidak dapat mengaktifkan Telive signalling logging: %s", exc)
        else:
            LOG.error("Telive tidak membuka UDP port %s dalam masa ditetapkan.", settings["port"])
            _handle_signal(signal.SIGTERM, None)

        while not _STOP:
            try:
                readable, _, _ = select.select([master_fd], [], [], 0.25)
            except OSError:
                break
            if readable:
                try:
                    output = os.read(master_fd, 8192)
                except OSError as exc:
                    if exc.errno == errno.EIO:
                        break
                    raise
                if not output:
                    break
            waited, status = os.waitpid(child_pid, os.WNOHANG)
            if waited == child_pid:
                child_pid = 0
                return os.waitstatus_to_exitcode(status)

        if child_pid:
            try:
                os.killpg(child_pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                waited, status = os.waitpid(child_pid, os.WNOHANG)
                if waited == child_pid:
                    child_pid = 0
                    return os.waitstatus_to_exitcode(status)
                time.sleep(0.1)
            try:
                os.killpg(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            _, status = os.waitpid(child_pid, 0)
            child_pid = 0
            return os.waitstatus_to_exitcode(status)
        return 0 if ready else 1
    finally:
        if child_pid:
            try:
                os.killpg(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(child_pid, 0)
            except ChildProcessError:
                pass
        try:
            os.close(master_fd)
        except OSError:
            pass
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        _CHILD_PID = None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tetra-pi-telive",
        description="Run Telive in a service-managed pseudo-terminal",
    )
    parser.add_argument("--config", default="/etc/tetra-pi/config.toml")
    args = parser.parse_args(argv)
    try:
        return run(args.config)
    except Exception as exc:
        print(f"tetra-pi-telive: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
