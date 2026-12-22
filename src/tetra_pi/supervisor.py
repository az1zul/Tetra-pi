"""Subprocess pipeline supervisor. Commands are executed without a shell."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time

from .config import AppConfig, ConfigError, PipelineConfig, expand_value, validate_config

LOG = logging.getLogger("tetra_pi.supervisor")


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
                self.pipeline.name,
                exit_code,
                delay,
            )
            if self.stop_event.wait(delay):
                return
            delay = min(delay * 2, self.app.service.restart_delay_max_seconds)

    def _run_once(self) -> int:
        child_env = os.environ.copy()
        try:
            child_env.update({k: expand_value(v, child_env | self.pipeline.env) for k, v in self.pipeline.env.items()})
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
        self.processes = []
        try:
            for index, command in enumerate(commands):
                is_last = index == len(commands) - 1
                process = subprocess.Popen(
                    command,
                    stdin=previous_stdout,
                    stdout=None if is_last else subprocess.PIPE,
                    stderr=None,
                    cwd=cwd,
                    env=child_env,
                    close_fds=True,
                    start_new_session=True,
                )
                if previous_stdout is not None:
                    previous_stdout.close()
                previous_stdout = process.stdout
                self.processes.append(process)
                LOG.info("Pipeline '%s': proses dimulakan (pid=%s): %s", self.pipeline.name, process.pid, command[0])

            while not self.stop_event.is_set():
                codes = [process.poll() for process in self.processes]
                # Allow downstream stages to drain data after an upstream stage
                # exits normally. A failed stage or exited final stage stops it.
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
            if previous_stdout is not None:
                try:
                    previous_stdout.close()
                except OSError:
                    pass
            self._stop_processes()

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
    try:
        for worker in workers:
            worker.start()
        while any(worker.is_alive() for worker in workers):
            for worker in workers:
                worker.join(timeout=0.25)
    finally:
        stop_event.set()
        for worker in workers:
            worker.join(timeout=config.service.shutdown_timeout_seconds + 2)
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)

    LOG.info("Semua pipeline telah dihentikan.")
    failures = [worker.terminal_exit_code for worker in workers if worker.terminal_exit_code not in (None, 0)]
    return 1 if failures else 0
