"""Command-line interface for Tetra-pi."""

from __future__ import annotations

import argparse
import ctypes.util
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .config import ConfigError, load_config, validate_config
from .supervisor import run_supervisor

DEFAULT_CONFIG = Path("/etc/tetra-pi/config.toml")
SERVICE_NAME = "tetra-pi.service"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tetra-pi",
        description="Pengurus pipeline penerimaan TETRA untuk Raspberry Pi.",
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="Laluan fail konfigurasi TOML.")
    parser.add_argument("--version", action="version", version=f"tetra-pi {__version__}")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in (
        "validate", "doctor", "daemon", "start", "stop", "restart", "status",
        "logs", "config", "recovery-status", "recovery-reset",
    ):
        command = sub.add_parser(action)
        if action == "logs":
            command.add_argument("-n", "--lines", type=int, default=100, help="Bilangan baris log awal.")
            command.add_argument("--no-follow", action="store_true", help="Jangan ikut log secara live.")
    return parser


def _load(path: str):
    try:
        return load_config(path)
    except ConfigError as exc:
        print(f"Ralat konfigurasi: {exc}", file=sys.stderr)
        return None


def _systemctl(*args: str) -> int:
    if not shutil.which("systemctl"):
        print("systemctl tidak dijumpai. Sistem ini mungkin bukan systemd.", file=sys.stderr)
        return 1
    try:
        return subprocess.run(["systemctl", *args], check=False).returncode
    except OSError as exc:
        print(f"Gagal menjalankan systemctl: {exc}", file=sys.stderr)
        return 1


def _doctor(config_path: str) -> int:
    print("Tetra-pi system check")
    print(f"Python: {sys.version.split()[0]} ({'OK' if sys.version_info >= (3, 11) else 'perlu >= 3.11'})")
    print(f"Platform: {sys.platform}")
    print(f"Konfigurasi: {config_path} ({'ada' if Path(config_path).is_file() else 'tiada'})")

    tools = (
        "tetra-rtlsdr", "tetra-rx", "tetra-pi-telive", "tplay",
        "rtl_test", "aplay", "ffmpeg", "systemctl", "journalctl",
    )
    for name in tools:
        location = shutil.which(name)
        print(f"{name}: {location if location else 'tidak dijumpai'}")

    configured_paths = (
        Path("/opt/tetra-pi/upstream/telive-2/rxx"),
        Path("/opt/tetra-pi/upstream/telive-2/telive"),
        Path("/tetra/bin/cdecoder"),
        Path("/tetra/bin/sdecoder"),
    )
    for path in configured_paths:
        print(f"{path}: {'ada' if path.exists() and os.access(path, os.X_OK) else 'tiada/tidak boleh execute'}")
    print(f"libshout: {ctypes.util.find_library('shout') or 'tidak dijumpai'}")

    usb_path = Path("/dev/bus/usb")
    print(f"USB device tree: {'ada' if usb_path.exists() else 'tiada'} ({usb_path})")
    print(f"ALSA device tree: {'ada' if Path('/dev/snd').exists() else 'tiada'} (/dev/snd)")

    config = _load(config_path)
    if config is None:
        return 1
    errors = validate_config(config)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"Pipeline aktif dalam konfigurasi: {len(config.enabled_pipelines)}")
    if not config.enabled_pipelines:
        print("INFO: Belum ada pipeline aktif; daemon belum boleh dimulakan.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.action == "start":
        return _systemctl("start", SERVICE_NAME)
    if args.action == "stop":
        return _systemctl("stop", SERVICE_NAME)
    if args.action == "restart":
        return _systemctl("restart", SERVICE_NAME)
    if args.action == "status":
        return _systemctl("status", SERVICE_NAME, "--no-pager")
    if args.action == "logs":
        command = ["journalctl", "-u", SERVICE_NAME, f"-n{args.lines}", "--no-pager"]
        if not args.no_follow:
            command.append("-f")
        try:
            return subprocess.run(command, check=False).returncode
        except OSError as exc:
            print(f"Gagal membaca journal: {exc}", file=sys.stderr)
            return 1
    if args.action == "doctor":
        return _doctor(args.config)
    if args.action == "config":
        try:
            print(Path(args.config).expanduser().read_text(encoding="utf-8"), end="")
            return 0
        except OSError as exc:
            print(f"Tidak dapat membaca konfigurasi: {exc}", file=sys.stderr)
            return 1

    config = _load(args.config)
    if config is None:
        return 2
    if args.action == "recovery-status":
        from .recovery import recovery_status

        print(json.dumps(recovery_status(config.recovery), indent=2, sort_keys=True))
        return 0
    if args.action == "recovery-reset":
        from .recovery import reset_recovery_state

        state_path = reset_recovery_state(config.recovery)
        print(f"Recovery state ditetapkan semula: {state_path}")
        return 0
    if args.action == "validate":
        errors = validate_config(config)
        if errors:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            return 1
        print(f"Konfigurasi sah: {config.path}")
        if not config.enabled_pipelines:
            print("Amaran: tiada pipeline aktif lagi.")
        return 0
    if args.action == "daemon":
        logging.basicConfig(
            level=getattr(logging, config.service.log_level),
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            stream=sys.stdout,
        )
        return run_supervisor(config)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
