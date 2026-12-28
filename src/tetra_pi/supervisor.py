"""Subprocess pipeline supervisor. Commands are executed without a shell."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time

from .config import AppConfig, ConfigError, PipelineConfig, expand_value, validate_config
from .receiver_sync_log import ReceiverSyncLog

LOG = logging.getLogger("tetra_pi.supervisor")


def _pump_receiver_sync_log(stream: object, sync_log: ReceiverSyncLog) -> None:
    """Drain merged decoder output and persist only sync/lost events."""
    write_error_logged = False
    try:
        for raw_line in iter(stream.readline, b""):
            line = raw_line.decode("utf-8", errors="replace")
            try:
                sync_log.record_line(line)
                write_error_logged = False
            except OSError as exc:
                # Keep draining even when the hourly log cannot be written;
                # otherwise a full disk could block the receiver's stdout pipe.
                if not write_error_logged:
                    LOG.warning("Gagal menulis receiver-sync.log: %s", exc)
                    write_error_logged = True
    except (OSError, ValueError) as exc:
        LOG.debug("Saluran output receiver ditutup: %s", exc)


class PipelineWorker(threading.Thread):
    def __init__(self, pipeline: PipelineConfig, app: AppConfig, stop_event: threading.Event):
        super().__init__(name=f"pipeline-{pipeline.name}", daemon=True)
        self.pipeline = pipeline
        self.app = app
        self.stop_event = stop_event
        self.processes: list[subprocess.Popen[bytes]] = []
        self.terminal_exit_code: int | None = None

    def run(self) -> None:
        delay = self.pipeline.restart_delay_seconds or self.app.service.restart_delay_seconds
        while not self.stop_event.is_set():
            exit_code = self._run_once()
            if self.stop_event.is_set():
                return
            if self.pipeline.restart == "never":
                self.terminal_exit_code = exit_code
                LOG.info("Pipeline '%s' tamat dengan exit code %s.", self.pipeline.name, exit_code)
                return
            should_restart = self.pipeline.restart == "always" or (
                self.pipeline.restart == "on-failure" and exit_code != 0
            )
            if not should_restart:
                self.terminal_exit_code = exit_code
                LOG.info("Pipeline '%s' tamat dengan exit code %s.", self.pipeline.name, exit_code)
                return
            LOG.warning(
                "Pipeline '%s' berhenti (exit %s); cuba semula dalam %.1f saat.",
                self.pipeline.name, exit_code, delay,
            )
            if self.stop_event.wait(delay):
                return
            delay = min(delay * 2, self.app.service.restart_delay_max_seconds)

    def _run_once(self) -> int:
        child_env = os.environ.copy()
        try:
            child_env.update({
                key: expand_value(value, child_env | self.pipeline.env)
                for key, value in self.pipeline.env.items()
            })
            commands = [
                [expand_value(part, child_env | self.pipeline.env) for part in command]
                for command in self.pipeline.commands
            ]
            cwd = expand_value(self.pipeline.cwd, child_env | self.pipeline.env) if self.pipeline.cwd else None
        except ConfigError as exc:
            LOG.error("Pipeline '%s': %s", self.pipeline.name, exc)
            return 78

        LOG.info("Memulakan pipeline '%s'.", self.pipeline.name)
        previous_stdout = None
        stderr_handle = None
        sync_log: ReceiverSyncLog | None = None
        sync_reader: threading.Thread | None = None
        self.processes = []
        try:
            if self.pipeline.stderr_log_file and self.pipeline.sync_log_file:
                LOG.error(
                    "Pipeline '%s': stderr_log_file dan sync_log_file tidak boleh digunakan serentak.",
                    self.pipeline.name,
                )
                return 78
            if self.pipeline.stderr_log_file:
                stderr_path = Path(expand_value(self.pipeline.stderr_log_file, child_env | self.pipeline.env))
                stderr_path.parent.mkdir(parents=True, exist_ok=True)
                stderr_handle = stderr_path.open("ab", buffering=0)
            elif self.pipeline.sync_log_file:
                sync_path = Path(expand_value(
                    self.pipeline.sync_log_file, child_env | self.pipeline.env,
                ))
                sync_log = ReceiverSyncLog(sync_path)
            for index, command in enumerate(commands):
                is_last = index == len(commands) - 1
                capture_sync = is_last and sync_log is not None
                process = subprocess.Popen(
                    command,
                    stdin=previous_stdout,
                    stdout=(
                        subprocess.PIPE if capture_sync
                        else stderr_handle if is_last and stderr_handle is not None
                        else None if is_last
                        else subprocess.PIPE
                    ),
                    stderr=subprocess.STDOUT if capture_sync else stderr_handle,
                    cwd=cwd,
                    env=child_env,
                    close_fds=True,
                    start_new_session=True,
                )
                if previous_stdout is not None:
                    previous_stdout.close()
                previous_stdout = process.stdout
                self.processes.append(process)
                if capture_sync and process.stdout is not None:
                    sync_reader = threading.Thread(
                        target=_pump_receiver_sync_log,
                        args=(process.stdout, sync_log),
                        name=f"receiver-sync-log-{self.pipeline.name}",
                        daemon=True,
                    )
                    sync_reader.start()
                LOG.info(
                    "Pipeline '%s': proses dimulakan (pid=%s): %s",
                    self.pipeline.name, process.pid, command[0],
                )

            while not self.stop_event.is_set():
                codes = [process.poll() for process in self.processes]
                failed = next((code for code in codes[:-1] if code not in (None, 0)), None)
                if failed is not None:
                    return failed
                if codes and codes[-1] is not None:
                    return codes[-1]
                if all(code is not None for code in codes):
                    return codes[-1] if codes else 0
                self.stop_event.wait(0.25)
            return 0
        except FileNotFoundError as exc:
            LOG.error("Pipeline '%s': program tidak dijumpai: %s", self.pipeline.name, exc)
            return 127
        except OSError as exc:
            LOG.exception("Pipeline '%s': gagal memulakan proses: %s", self.pipeline.name, exc)
            return 1
        finally:
            self._stop_processes()
            if sync_reader is not None:
                sync_reader.join(timeout=2)
            if previous_stdout is not None:
                try:
                    previous_stdout.close()
                except OSError:
                    pass
            if sync_log is not None:
                sync_log.close()
            if stderr_handle is not None:
                try:
                    stderr_handle.close()
                except OSError:
                    pass

    def _stop_processes(self) -> None:
        running = [process for process in self.processes if process.poll() is None]
        if not running:
            self.processes = []
            return
        for process in running:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError:
                process.terminate()

        deadline = time.monotonic() + self.app.service.shutdown_timeout_seconds
        while time.monotonic() < deadline and any(p.poll() is None for p in running):
            time.sleep(0.1)

        for process in running:
            if process.poll() is None:
                LOG.warning("Paksa tamatkan proses pid=%s.", process.pid)
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    process.kill()

        for process in self.processes:
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.processes = []


def _wait_udp_port_bound(
    port: int,
    timeout: float,
    stop_event: threading.Event,
    worker: PipelineWorker,
) -> bool:
    """Wait until a local UDP service has bound its receiver port."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not stop_event.is_set() and worker.is_alive():
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
        finally:
            probe.close()
        stop_event.wait(0.1)
    return False


def run_supervisor(config: AppConfig) -> int:
    errors = validate_config(config)
    if errors:
        for error in errors:
            LOG.error(error)
        return 2

    pipelines = config.enabled_pipelines
    if not pipelines:
        LOG.error("Tiada pipeline aktif. Aktifkan sekurang-kurangnya satu pipeline dalam config TOML.")
        return 2

    stop_event = threading.Event()
    previous_handlers: dict[int, object] = {}

    def request_stop(signum: int, _frame: object) -> None:
        LOG.info("Menerima signal %s; menghentikan semua pipeline.", signum)
        stop_event.set()

    for signum in (signal.SIGTERM, signal.SIGINT):
        previous_handlers[signum] = signal.signal(signum, request_stop)

    workers = [PipelineWorker(pipeline, config, stop_event) for pipeline in pipelines]
    LOG.info("Tetra-pi supervisor bermula dengan %d pipeline.", len(workers))
    startup_failure = False
    try:
        # Start listener services (e.g. Telive UDP receiver) before dependants.
        for worker in workers:
            worker.start()
            port = worker.pipeline.ready_udp_port
            if port is not None:
                LOG.info("Menunggu UDP listener %s untuk pipeline '%s'.", port, worker.pipeline.name)
                if not _wait_udp_port_bound(
                    port, worker.pipeline.ready_timeout_seconds, stop_event, worker,
                ):
                    LOG.error(
                        "Pipeline '%s' tidak membuka UDP port %s dalam %.1f saat.",
                        worker.pipeline.name, port, worker.pipeline.ready_timeout_seconds,
                    )
                    startup_failure = True
                    stop_event.set()
                    break
                LOG.info("UDP listener %s tersedia.", port)

        while any(worker.is_alive() for worker in workers):
            for worker in workers:
                worker.join(timeout=0.25)
    finally:
        stop_event.set()
        for worker in workers:
            if worker.ident is not None:
                worker.join(timeout=config.service.shutdown_timeout_seconds + 2)
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)

    LOG.info("Semua pipeline telah dihentikan.")
    failures = [
        worker.terminal_exit_code
        for worker in workers
        if worker.terminal_exit_code not in (None, 0)
    ]
    return 1 if failures or startup_failure else 0
