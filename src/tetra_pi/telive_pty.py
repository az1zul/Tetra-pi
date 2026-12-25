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
import socket
import struct
import sys
import termios
import time
import tomllib
from logging.handlers import RotatingFileHandler

from .raw_recording import RawRecordingService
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
    if not isinstance(audio, dict):
        raise ValueError("Bahagian [audio] mesti table TOML.")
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

    return {
        "rxx_path": Path(get_string("rxx_path", "/opt/tetra-pi/upstream/telive-2/rxx")).expanduser(),
        "working_directory": Path(get_string("working_directory", "/opt/tetra-pi/upstream/telive-2")).expanduser(),
        "port": port,
        "out_dir": Path(get_string("out_dir", "/var/lib/tetra-pi/in")).expanduser(),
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


def run(config_path: str) -> int:
    global _CHILD_PID, _STOP
    _STOP = False
    settings = _load_settings(config_path)
    if not settings["rxx_path"].is_file():
        raise FileNotFoundError(f"Skrip rxx tidak dijumpai: {settings['rxx_path']}")
    if not settings["working_directory"].is_dir():
        raise FileNotFoundError(f"Direktori Telive tidak dijumpai: {settings['working_directory']}")

    settings["out_dir"].mkdir(parents=True, exist_ok=True)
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
    data_dir = Path(os.environ.get("TETRA_PI_DATA_DIR", "/var/lib/tetra-pi"))
    database = Path(os.environ.get("TETRA_PI_DASHBOARD_DB", str(data_dir / "dashboard.sqlite3")))
    recorder: RawRecordingService | None = None
    if database.is_file():
        try:
            recorder = RawRecordingService(database, data_dir)
            recorder.start()
        except Exception:
            LOG.exception("REC GSSI recorder gagal dimulakan; Telive diteruskan tanpa rakaman kumpulan.")
            recorder = None
    else:
        LOG.warning("Dashboard DB belum wujud; REC GSSI recorder belum diaktifkan: %s", database)

    env.update({
        "TERM": "xterm",
        "TETRA_REC_GSSI_FILE": str(data_dir / "TETRA_rec_gssi.txt"),
        "TETRA_REC_DIR": str(data_dir / "raw-recordings"),
        "TETRA_PORT": str(settings["port"]),
        "TETRA_OUTDIR": str(settings["out_dir"]),
        "TETRA_LOGFILE": str(settings["log_file"]),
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
        if recorder:
            recorder.stop()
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
