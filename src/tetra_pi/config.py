"""Configuration loading and validation for Tetra-pi."""

from __future__ import annotations

import os
import re
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """Raised when configuration is invalid."""


@dataclass(frozen=True)
class PipelineConfig:
    name: str
    enabled: bool
    commands: tuple[tuple[str, ...], ...]
    restart: str = "on-failure"
    restart_delay_seconds: float | None = None
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    ready_udp_port: int | None = None
    ready_timeout_seconds: float = 20.0
    requires: tuple[str, ...] = ()
    stderr_log_file: str | None = None
    sync_log_file: str | None = None


@dataclass(frozen=True)
class ServiceConfig:
    shutdown_timeout_seconds: float = 10.0
    restart_delay_seconds: float = 2.0
    restart_delay_max_seconds: float = 30.0
    log_level: str = "INFO"


@dataclass(frozen=True)
class RecoveryConfig:
    enabled: bool = False
    stale_after_seconds: float = 300.0
    startup_grace_seconds: float = 120.0
    stable_reset_seconds: float = 90.0
    cooldown_seconds: float = 600.0
    cooldown_max_seconds: float = 2400.0
    max_attempts: int = 3
    attempt_window_seconds: float = 3600.0
    sync_log_file: str = "/var/lib/tetra-pi/receiver-sync.log"
    state_file: str = "/var/lib/tetra-pi/recovery-state.json"


@dataclass(frozen=True)
class AppConfig:
    path: Path
    service: ServiceConfig
    pipelines: tuple[PipelineConfig, ...]
    recovery: RecoveryConfig = field(default_factory=RecoveryConfig)

    @property
    def enabled_pipelines(self) -> tuple[PipelineConfig, ...]:
        return tuple(p for p in self.pipelines if p.enabled)


def _number(value: Any, key: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"'{key}' mesti nombor.")
    result = float(value)
    if not minimum <= result <= maximum:
        raise ConfigError(f"'{key}' mesti antara {minimum} hingga {maximum}.")
    return result


def _integer(value: Any, key: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"'{key}' mesti integer.")
    if not minimum <= value <= maximum:
        raise ConfigError(f"'{key}' mesti antara {minimum} hingga {maximum}.")
    return value


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path).expanduser()
    if not config_path.is_file():
        raise ConfigError(f"Fail konfigurasi tidak dijumpai: {config_path}")
    try:
        with config_path.open("rb") as handle:
            raw = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Format TOML tidak sah: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Tidak dapat membaca konfigurasi: {exc}") from exc

    service_raw = raw.get("service", {})
    if not isinstance(service_raw, dict):
        raise ConfigError("Bahagian [service] mesti berbentuk table TOML.")
    log_level = str(service_raw.get("log_level", "INFO")).upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ConfigError("'service.log_level' tidak sah.")

    service = ServiceConfig(
        shutdown_timeout_seconds=_number(
            service_raw.get("shutdown_timeout_seconds", 10),
            "service.shutdown_timeout_seconds", minimum=1, maximum=300,
        ),
        restart_delay_seconds=_number(
            service_raw.get("restart_delay_seconds", 2),
            "service.restart_delay_seconds", minimum=0.1, maximum=300,
        ),
        restart_delay_max_seconds=_number(
            service_raw.get("restart_delay_max_seconds", 30),
            "service.restart_delay_max_seconds", minimum=0.1, maximum=3600,
        ),
        log_level=log_level,
    )
    if service.restart_delay_max_seconds < service.restart_delay_seconds:
        raise ConfigError(
            "'service.restart_delay_max_seconds' tidak boleh lebih kecil daripada "
            "'service.restart_delay_seconds'."
        )

    recovery_raw = raw.get("recovery", {})
    if not isinstance(recovery_raw, dict):
        raise ConfigError("Bahagian [recovery] mesti berbentuk table TOML.")
    recovery_enabled = recovery_raw.get("enabled", False)
    if not isinstance(recovery_enabled, bool):
        raise ConfigError("'recovery.enabled' mesti true atau false.")
    recovery = RecoveryConfig(
        enabled=recovery_enabled,
        stale_after_seconds=_number(
            recovery_raw.get("stale_after_seconds", 300),
            "recovery.stale_after_seconds", minimum=30, maximum=86400,
        ),
        startup_grace_seconds=_number(
            recovery_raw.get("startup_grace_seconds", 120),
            "recovery.startup_grace_seconds", minimum=0, maximum=86400,
        ),
        stable_reset_seconds=_number(
            recovery_raw.get("stable_reset_seconds", 90),
            "recovery.stable_reset_seconds", minimum=1, maximum=86400,
        ),
        cooldown_seconds=_number(
            recovery_raw.get("cooldown_seconds", 600),
            "recovery.cooldown_seconds", minimum=1, maximum=86400,
        ),
        cooldown_max_seconds=_number(
            recovery_raw.get("cooldown_max_seconds", 2400),
            "recovery.cooldown_max_seconds", minimum=1, maximum=604800,
        ),
        max_attempts=_integer(
            recovery_raw.get("max_attempts", 3),
            "recovery.max_attempts", minimum=1, maximum=20,
        ),
        attempt_window_seconds=_number(
            recovery_raw.get("attempt_window_seconds", 3600),
            "recovery.attempt_window_seconds", minimum=60, maximum=604800,
        ),
        sync_log_file=str(recovery_raw.get(
            "sync_log_file", "/var/lib/tetra-pi/receiver-sync.log"
        )),
        state_file=str(recovery_raw.get(
            "state_file", "/var/lib/tetra-pi/recovery-state.json"
        )),
    )
    if recovery.cooldown_max_seconds < recovery.cooldown_seconds:
        raise ConfigError(
            "'recovery.cooldown_max_seconds' tidak boleh lebih kecil daripada "
            "'recovery.cooldown_seconds'."
        )
    for key, value in (
        ("sync_log_file", recovery.sync_log_file),
        ("state_file", recovery.state_file),
    ):
        if not value or not value.startswith("/"):
            raise ConfigError(f"'recovery.{key}' mesti laluan mutlak.")

    pipelines_raw = raw.get("pipelines", [])
    if not isinstance(pipelines_raw, list):
        raise ConfigError("'pipelines' mesti menggunakan [[pipelines]].")

    pipelines: list[PipelineConfig] = []
    names: set[str] = set()
    for index, item in enumerate(pipelines_raw, start=1):
        label = f"pipelines[{index}]"
        if not isinstance(item, dict):
            raise ConfigError(f"{label} mesti berbentuk table.")
        name = item.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", name):
            raise ConfigError(f"{label}.name mesti mengandungi huruf, nombor, '-' atau '_'.")
        if name in names:
            raise ConfigError(f"Nama pipeline berulang: {name}")
        names.add(name)

        enabled = item.get("enabled", False)
        if not isinstance(enabled, bool):
            raise ConfigError(f"{label}.enabled mesti true atau false.")
        raw_commands = item.get("commands", [])
        if not isinstance(raw_commands, list):
            raise ConfigError(f"{label}.commands mesti senarai arahan.")
        commands: list[tuple[str, ...]] = []
        for command_index, command in enumerate(raw_commands, start=1):
            if not isinstance(command, list) or not command or not all(
                isinstance(part, str) and part for part in command
            ):
                raise ConfigError(
                    f"{label}.commands[{command_index}] mesti senarai string dan tidak kosong."
                )
            commands.append(tuple(command))

        restart = item.get("restart", "on-failure")
        if restart not in {"always", "on-failure", "never"}:
            raise ConfigError(f"{label}.restart mesti always, on-failure atau never.")
        delay_value = item.get("restart_delay_seconds")
        delay = None if delay_value is None else _number(
            delay_value, f"{label}.restart_delay_seconds",
            minimum=0.1, maximum=3600,
        )
        cwd = item.get("cwd")
        if cwd is not None and not isinstance(cwd, str):
            raise ConfigError(f"{label}.cwd mesti string.")
        env_raw = item.get("env", {})
        if not isinstance(env_raw, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in env_raw.items()
        ):
            raise ConfigError(f"{label}.env mesti table dengan key dan value string.")

        ready_port = item.get("ready_udp_port")
        if ready_port is not None and (
            isinstance(ready_port, bool) or not isinstance(ready_port, int)
            or not 1 <= ready_port <= 65535
        ):
            raise ConfigError(f"{label}.ready_udp_port mesti antara 1 hingga 65535.")
        ready_timeout = _number(
            item.get("ready_timeout_seconds", 20),
            f"{label}.ready_timeout_seconds", minimum=1, maximum=300,
        )
        stderr_log_file = item.get("stderr_log_file")
        if stderr_log_file is not None and (not isinstance(stderr_log_file, str) or not stderr_log_file):
            raise ConfigError(f"{label}.stderr_log_file mesti string path atau tidak ditetapkan.")
        sync_log_file = item.get("sync_log_file")
        if sync_log_file is not None and (not isinstance(sync_log_file, str) or not sync_log_file):
            raise ConfigError(f"{label}.sync_log_file mesti string path atau tidak ditetapkan.")
        if stderr_log_file is not None and sync_log_file is not None:
            raise ConfigError(
                f"{label} tidak boleh menetapkan stderr_log_file dan sync_log_file serentak."
            )

        requires_raw = item.get("requires", [])
        if not isinstance(requires_raw, list) or not all(
            isinstance(required, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", required)
            for required in requires_raw
        ):
            raise ConfigError(f"{label}.requires mesti senarai nama pipeline yang sah.")
        if len(set(requires_raw)) != len(requires_raw):
            raise ConfigError(f"{label}.requires tidak boleh mengandungi nama berulang.")

        pipelines.append(PipelineConfig(
            name=name, enabled=enabled, commands=tuple(commands), restart=restart,
            restart_delay_seconds=delay, cwd=cwd, env=dict(env_raw),
            ready_udp_port=ready_port, ready_timeout_seconds=ready_timeout,
            requires=tuple(requires_raw), stderr_log_file=stderr_log_file,
            sync_log_file=sync_log_file,
        ))

    return AppConfig(
        path=config_path,
        service=service,
        pipelines=tuple(pipelines),
        recovery=recovery,
    )


_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_PLACEHOLDER_PATTERN = re.compile(r"<[^<>]+>")


def expand_value(value: str, env: dict[str, str]) -> str:
    """Expand environment references using the configured child environment."""
    def replace(match: re.Match[str]) -> str:
        key = match.group(1) or match.group(2)
        if key not in env:
            raise ConfigError(f"Environment variable belum ditetapkan: {key}")
        return env[key]
    return os.path.expanduser(_ENV_PATTERN.sub(replace, value))


def validate_config(config: AppConfig) -> list[str]:
    """Return validation errors; an empty list means the config is valid."""
    errors: list[str] = []
    base_env = os.environ.copy()
    positions = {pipeline.name: index for index, pipeline in enumerate(config.pipelines)}
    enabled = {pipeline.name for pipeline in config.enabled_pipelines}
    known = set(positions)

    for pipeline in config.enabled_pipelines:
        for required in pipeline.requires:
            if required not in known:
                errors.append(f"Pipeline '{pipeline.name}' memerlukan pipeline yang tidak wujud: '{required}'.")
            elif required not in enabled:
                errors.append(f"Pipeline '{pipeline.name}' memerlukan pipeline '{required}' diaktifkan.")
            elif positions[required] >= positions[pipeline.name]:
                errors.append(
                    f"Pipeline '{required}' mesti disenaraikan sebelum '{pipeline.name}' "
                    "dalam fail konfigurasi."
                )
        if pipeline.name in pipeline.requires:
            errors.append(f"Pipeline '{pipeline.name}' tidak boleh bergantung pada dirinya sendiri.")
        if not pipeline.commands:
            errors.append(f"Pipeline '{pipeline.name}' tidak mempunyai commands.")
            continue

        child_env = base_env | pipeline.env
        if pipeline.stderr_log_file:
            try:
                stderr_path = expand_value(pipeline.stderr_log_file, child_env)
                if _PLACEHOLDER_PATTERN.search(stderr_path):
                    errors.append(
                        f"Pipeline '{pipeline.name}': ganti placeholder dalam stderr_log_file."
                    )
            except ConfigError as exc:
                errors.append(f"Pipeline '{pipeline.name}': {exc}")
        if pipeline.sync_log_file:
            try:
                sync_path = expand_value(pipeline.sync_log_file, child_env)
                if _PLACEHOLDER_PATTERN.search(sync_path):
                    errors.append(
                        f"Pipeline '{pipeline.name}': ganti placeholder dalam sync_log_file."
                    )
            except ConfigError as exc:
                errors.append(f"Pipeline '{pipeline.name}': {exc}")
        if pipeline.cwd:
            try:
                cwd = Path(expand_value(pipeline.cwd, child_env))
                if not cwd.is_dir():
                    errors.append(f"Pipeline '{pipeline.name}': direktori cwd tiada: {cwd}")
            except ConfigError as exc:
                errors.append(f"Pipeline '{pipeline.name}': {exc}")

        for command_index, command in enumerate(pipeline.commands, start=1):
            try:
                expanded = [expand_value(part, child_env) for part in command]
            except ConfigError as exc:
                errors.append(f"Pipeline '{pipeline.name}', arahan {command_index}: {exc}")
                continue
            if any(_PLACEHOLDER_PATTERN.search(part) for part in expanded):
                errors.append(
                    f"Pipeline '{pipeline.name}', arahan {command_index}: "
                    "ganti placeholder <...> dengan nilai sebenar."
                )
                continue
            executable = expanded[0]
            found = (
                Path(executable).is_file() and os.access(executable, os.X_OK)
                if os.path.sep in executable else bool(shutil.which(executable))
            )
            if not found:
                errors.append(
                    f"Pipeline '{pipeline.name}', arahan {command_index}: "
                    f"program tidak dijumpai: {executable}"
                )
    return errors
