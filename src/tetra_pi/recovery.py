"""Stale-lock recovery watchdog for the Tetra-pi receiver.

The watchdog is deliberately a separate process from the receiver supervisor.
It reads the filtered receiver sync log, applies a bounded restart policy and
persists its circuit-breaker state so service restarts cannot reset the attempt
budget.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Callable

from .config import ConfigError, RecoveryConfig, load_config
from .receiver_sync_log import get_receiver_sync_status

LOG = logging.getLogger("tetra_pi.recovery")
DEFAULT_CONFIG = Path("/etc/tetra-pi/config.toml")
STATE_VERSION = 1
RESTART_COMMAND = (
    "/usr/bin/sudo",
    "-n",
    "/usr/bin/systemctl",
    "restart",
    "tetra-pi.service",
)
HARDWARE_RESET_COMMAND = (
    "/usr/bin/sudo",
    "-n",
    "/usr/local/libexec/tetra-pi-recover-receiver",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _as_utc(value).isoformat(timespec="seconds")


def _parse_iso(value: object) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return _as_utc(datetime.fromisoformat(raw.replace("Z", "+00:00")))
    except ValueError:
        return None


@dataclass
class RecoveryState:
    version: int = STATE_VERSION
    stale_since: str | None = None
    stable_since: str | None = None
    attempts: list[str] = field(default_factory=list)
    last_restart_at: str | None = None
    grace_until: str | None = None
    next_eligible_at: str | None = None
    lockout: bool = False
    last_status: str = "UNKNOWN"
    last_checked_at: str | None = None
    last_action: str = "none"
    last_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "stale_since": self.stale_since,
            "stable_since": self.stable_since,
            "attempts": list(self.attempts),
            "last_restart_at": self.last_restart_at,
            "grace_until": self.grace_until,
            "next_eligible_at": self.next_eligible_at,
            "lockout": self.lockout,
            "last_status": self.last_status,
            "last_checked_at": self.last_checked_at,
            "last_action": self.last_action,
            "last_message": self.last_message,
        }

    @classmethod
    def from_dict(cls, raw: object) -> "RecoveryState":
        if not isinstance(raw, dict):
            raise ValueError("state root is not an object")
        if raw.get("version") != STATE_VERSION:
            raise ValueError("unsupported state version")
        attempts_raw = raw.get("attempts", [])
        if not isinstance(attempts_raw, list) or not all(
            isinstance(item, str) for item in attempts_raw
        ):
            raise ValueError("invalid attempts list")

        def optional_text(name: str) -> str | None:
            value = raw.get(name)
            if value is None:
                return None
            if not isinstance(value, str):
                raise ValueError(f"invalid {name}")
            return value

        lockout = raw.get("lockout", False)
        if not isinstance(lockout, bool):
            raise ValueError("invalid lockout")
        return cls(
            stale_since=optional_text("stale_since"),
            stable_since=optional_text("stable_since"),
            attempts=list(attempts_raw),
            last_restart_at=optional_text("last_restart_at"),
            grace_until=optional_text("grace_until"),
            next_eligible_at=optional_text("next_eligible_at"),
            lockout=lockout,
            last_status=str(raw.get("last_status", "UNKNOWN")),
            last_checked_at=optional_text("last_checked_at"),
            last_action=str(raw.get("last_action", "none")),
            last_message=str(raw.get("last_message", "")),
        )


def load_state(path: str | Path) -> tuple[RecoveryState, str | None]:
    state_path = Path(path)
    if not state_path.exists():
        return RecoveryState(), None
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        return RecoveryState.from_dict(raw), None
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        message = (
            "Recovery state tidak sah; watchdog dikunci sehingga LOCKED stabil "
            f"atau reset manual: {exc}"
        )
        return RecoveryState(
            lockout=True,
            last_action="state_corrupt",
            last_message=message,
        ), message


def save_state(path: str | Path, state: RecoveryState) -> None:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{state_path.name}.",
        dir=str(state_path.parent),
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(state.to_dict(), handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, state_path)
        if getattr(os, "geteuid", lambda: -1)() == 0:
            try:
                import grp
                import pwd

                uid = pwd.getpwnam("tetra-pi").pw_uid
                gid = grp.getgrnam("tetra-pi").gr_gid
                os.chown(state_path, uid, gid)
                os.chmod(state_path, 0o600)
            except (KeyError, OSError):
                pass
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def _pruned_attempts(
    attempts: list[str],
    now: datetime,
    window_seconds: float,
) -> list[str]:
    kept: list[str] = []
    cutoff = now - timedelta(seconds=window_seconds)
    for raw in attempts:
        timestamp = _parse_iso(raw)
        if timestamp is not None and cutoff < timestamp <= now:
            kept.append(_iso(timestamp))
    return sorted(set(kept))


def _cooldown_for_attempt(settings: RecoveryConfig, attempt_number: int) -> float:
    exponential = settings.cooldown_seconds * (2 ** max(0, attempt_number - 1))
    return min(exponential, settings.cooldown_max_seconds)


def evaluate_recovery(
    settings: RecoveryConfig,
    state: RecoveryState,
    sync_status: dict[str, object],
    now: datetime,
) -> tuple[RecoveryState, str]:
    """Advance the recovery state machine by one observation."""
    current = _as_utc(now)
    lock_status = str(sync_status.get("lock_status") or "UNKNOWN")
    state.version = STATE_VERSION
    state.last_checked_at = _iso(current)
    state.last_status = lock_status
    state.attempts = _pruned_attempts(
        state.attempts, current, settings.attempt_window_seconds
    )

    stale_since = _parse_iso(state.stale_since)
    stable_since = _parse_iso(state.stable_since)
    next_eligible = _parse_iso(state.next_eligible_at)
    grace_until = _parse_iso(state.grace_until)
    if grace_until is not None and current >= grace_until:
        grace_until = None
    state.grace_until = _iso(grace_until) if grace_until is not None else None

    action = "none"

    if lock_status == "LOCKED":
        stale_since = None
        if stable_since is None:
            stable_since = current
        elapsed_stable = (current - stable_since).total_seconds()
        if elapsed_stable >= settings.stable_reset_seconds:
            counters_active = bool(
                state.attempts or state.lockout or next_eligible is not None
            )
            if counters_active:
                state.attempts = []
                state.lockout = False
                state.next_eligible_at = None
                next_eligible = None
                state.grace_until = None
                grace_until = None
                state.last_action = "recovered_reset"
                state.last_message = (
                    "LOCKED stabil; kiraan cubaan pemulihan telah ditetapkan semula."
                )
                action = "recovered_reset"
            else:
                state.last_action = "locked"
                state.last_message = "Receiver LOCKED."
                action = "locked"
        else:
            remaining = max(0.0, settings.stable_reset_seconds - elapsed_stable)
            state.last_action = "lock_stabilising"
            state.last_message = (
                f"LOCKED; menunggu {int(remaining + 0.999)}s lagi untuk reset pemulihan."
            )
            action = "lock_stabilising"

    elif lock_status == "STALE":
        stable_since = None
        if grace_until is not None and current < grace_until:
            stale_since = None
            state.last_action = "startup_grace"
            state.last_message = (
                f"Tempoh bertenang selepas restart sehingga {_iso(grace_until)}."
            )
            action = "startup_grace"
        elif state.lockout:
            if stale_since is None:
                stale_since = current
            state.last_action = "lockout"
            state.last_message = (
                "LOCKOUT; menunggu LOCKED stabil atau jalankan recovery-reset."
            )
            action = "lockout"
        else:
            if stale_since is None:
                stale_since = current
            stale_elapsed = max(0.0, (current - stale_since).total_seconds())
            if next_eligible is not None and current < next_eligible:
                state.last_action = "cooldown"
                state.last_message = (
                    f"Cooldown sehingga {_iso(next_eligible)}."
                )
                action = "cooldown"
            elif stale_elapsed < settings.stale_after_seconds:
                remaining = max(0.0, settings.stale_after_seconds - stale_elapsed)
                state.last_action = "stale_monitoring"
                state.last_message = (
                    f"STALE {int(stale_elapsed)}s; restart selepas {int(remaining + 0.999)}s lagi."
                )
                action = "stale_monitoring"
            else:
                state.attempts.append(_iso(current))
                attempt_number = len(state.attempts)
                cooldown = _cooldown_for_attempt(settings, attempt_number)
                next_eligible = current + timedelta(seconds=cooldown)
                grace_until = current + timedelta(
                    seconds=settings.startup_grace_seconds
                )
                state.last_restart_at = _iso(current)
                state.next_eligible_at = _iso(next_eligible)
                state.grace_until = _iso(grace_until)
                state.stale_since = None
                state.stable_since = None
                if attempt_number == 1:
                    action = "restart"
                    state.last_action = "restart_pending"
                    recovery_name = "restart servis"
                else:
                    action = "hardware_reset"
                    state.last_action = "hardware_reset_pending"
                    recovery_name = "reset RTL-SDR"
                if attempt_number >= settings.max_attempts:
                    state.lockout = True
                    state.last_message = (
                        f"Cubaan {recovery_name} {attempt_number}/{settings.max_attempts}; "
                        "had dicapai, masuk LOCKOUT."
                    )
                else:
                    state.last_message = (
                        f"Cubaan {recovery_name} {attempt_number}/{settings.max_attempts}; "
                        f"cooldown {int(cooldown)}s."
                    )

    elif lock_status == "NO LOCK":
        stale_since = None
        stable_since = None
        if state.lockout:
            state.last_action = "lockout"
            state.last_message = (
                "LOCKOUT; receiver melaporkan NO LOCK, restart automatik tidak dijalankan."
            )
            action = "lockout"
        else:
            state.last_action = "no_lock"
            state.last_message = "NO LOCK; restart automatik tidak dijalankan."
            action = "no_lock"

    else:
        stale_since = None
        stable_since = None
        if state.lockout:
            state.last_action = "lockout"
            state.last_message = (
                "LOCKOUT; status sync UNKNOWN, restart automatik tidak dijalankan."
            )
            action = "lockout"
        else:
            state.last_action = "unknown"
            state.last_message = "Status sync UNKNOWN; restart automatik tidak dijalankan."
            action = "unknown"

    state.stale_since = _iso(stale_since) if stale_since is not None else None
    state.stable_since = _iso(stable_since) if stable_since is not None else None
    if next_eligible is None:
        state.next_eligible_at = None
    elif action != "restart":
        state.next_eligible_at = _iso(next_eligible)
    return state, action


def restart_tetra_pi_service() -> bool:
    """Restart only tetra-pi.service using the constrained sudo rule."""
    try:
        result = subprocess.run(
            list(RESTART_COMMAND),
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.error("Perintah restart gagal dijalankan: %s", exc)
        return False
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[-600:]
        LOG.error("systemctl restart gagal (%d): %s", result.returncode, detail)
        return False
    return True


def reset_tetra_pi_receiver() -> bool:
    """Reinitialize RTL-SDR device 0 while tetra-pi.service is stopped."""
    try:
        result = subprocess.run(
            list(HARDWARE_RESET_COMMAND),
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.error("Reset RTL-SDR gagal dijalankan: %s", exc)
        return False
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[-600:]
        LOG.error("Reset RTL-SDR gagal (%d): %s", result.returncode, detail)
        return False
    return True


def run_recovery_check(
    settings: RecoveryConfig,
    *,
    now: datetime | None = None,
    sync_status: dict[str, object] | None = None,
    restart_callback: Callable[[], bool] | None = None,
    reset_callback: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    if not settings.enabled:
        return {
            "action": "disabled",
            "message": "Recovery watchdog disabled dalam konfigurasi.",
            "lock_status": "UNKNOWN",
        }

    current = _as_utc(now or _utc_now())
    state, state_error = load_state(settings.state_file)
    if state_error:
        LOG.error("%s", state_error)
    observed = sync_status if sync_status is not None else get_receiver_sync_status(
        settings.sync_log_file, now=current
    )
    state, action = evaluate_recovery(settings, state, observed, current)
    save_state(settings.state_file, state)

    if action in {"restart", "hardware_reset"}:
        LOG.warning("%s", state.last_message)
        if action == "restart":
            callback = restart_callback or restart_tetra_pi_service
            success_action = "restart"
            failure_action = "restart_failed"
            success_prefix = "Restart servis diterima"
            failure_prefix = "Perintah restart gagal"
        else:
            callback = reset_callback or reset_tetra_pi_receiver
            success_action = "hardware_reset"
            failure_action = "hardware_reset_failed"
            success_prefix = "Reset RTL-SDR diterima"
            failure_prefix = "Reset RTL-SDR gagal"
        try:
            recovered = bool(callback())
        except Exception as exc:
            LOG.exception("Recovery callback raised: %s", exc)
            recovered = False
        if recovered:
            state.last_action = success_action
            state.last_message = f"{success_prefix}; {state.last_message}"
            LOG.warning("%s: %s", success_prefix, state.last_message)
        else:
            state.last_action = failure_action
            state.last_message = (
                f"{failure_prefix}; cubaan tetap dikira untuk mengelak gelung. "
                + state.last_message
            )
            LOG.error("%s", state.last_message)
        save_state(settings.state_file, state)
    elif action == "recovered_reset":
        LOG.info("%s", state.last_message)

    return {
        "action": state.last_action,
        "message": state.last_message,
        "lock_status": state.last_status,
        "state": state.to_dict(),
    }


def recovery_status(
    settings: RecoveryConfig,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = _as_utc(now or _utc_now())
    state, state_error = load_state(settings.state_file)
    observed = get_receiver_sync_status(settings.sync_log_file, now=current)
    lock_status = str(observed.get("lock_status") or "UNKNOWN")
    state.attempts = _pruned_attempts(
        state.attempts, current, settings.attempt_window_seconds
    )
    next_eligible = _parse_iso(state.next_eligible_at)
    stale_since = _parse_iso(state.stale_since)

    if not settings.enabled:
        mode = "DISABLED"
    elif state.lockout:
        mode = "LOCKOUT"
    elif next_eligible is not None and current < next_eligible:
        mode = "COOLDOWN"
    elif lock_status == "STALE":
        mode = "STALE_MONITORING"
    elif lock_status == "LOCKED":
        mode = "LOCKED"
    elif lock_status == "NO LOCK":
        mode = "NO_LOCK"
    else:
        mode = "UNKNOWN"

    seconds_until_restart: float | None = None
    if (
        settings.enabled
        and mode == "STALE_MONITORING"
        and stale_since is not None
    ):
        stale_remaining = max(
            0.0,
            settings.stale_after_seconds
            - (current - stale_since).total_seconds(),
        )
        cooldown_remaining = (
            max(0.0, (next_eligible - current).total_seconds())
            if next_eligible is not None else 0.0
        )
        seconds_until_restart = round(
            max(stale_remaining, cooldown_remaining), 1
        )
    elif (
        settings.enabled
        and mode == "COOLDOWN"
        and next_eligible is not None
    ):
        seconds_until_restart = round(
            max(0.0, (next_eligible - current).total_seconds()), 1
        )

    return {
        "enabled": settings.enabled,
        "mode": mode,
        "lock_status": lock_status,
        "attempts_in_window": len(state.attempts),
        "max_attempts": settings.max_attempts,
        "lockout": state.lockout,
        "seconds_until_restart": seconds_until_restart,
        "state_error": state_error,
        "state": state.to_dict(),
    }


def reset_recovery_state(settings: RecoveryConfig) -> Path:
    state = RecoveryState(
        last_action="manual_reset",
        last_message="Recovery state ditetapkan semula oleh operator.",
    )
    save_state(settings.state_file, state)
    return Path(settings.state_file)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tetra_pi.recovery",
        description="Check receiver lock status and recover a stale receiver safely.",
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        LOG.error("Konfigurasi tidak sah: %s", exc)
        return 1
    result = run_recovery_check(config.recovery)
    return 1 if str(result.get("action", "")).endswith("_failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())

