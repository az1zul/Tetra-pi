from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from tetra_pi.config import RecoveryConfig
from tetra_pi.recovery import (
    RecoveryState,
    evaluate_recovery,
    load_state,
    reset_recovery_state,
    run_recovery_check,
)

BASE = datetime(2026, 12, 31, 0, 0, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return BASE + timedelta(seconds=seconds)


def status(kind: str) -> dict[str, str]:
    return {"lock_status": kind}


class RecoveryPolicyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = RecoveryConfig(
            enabled=True,
            stale_after_seconds=300,
            startup_grace_seconds=120,
            stable_reset_seconds=90,
            cooldown_seconds=600,
            cooldown_max_seconds=2400,
            max_attempts=3,
            attempt_window_seconds=3600,
            sync_log_file=str(self.root / "receiver-sync.log"),
            state_file=str(self.root / "recovery-state.json"),
        )

    def test_stale_must_be_continuous_for_five_minutes(self):
        state = RecoveryState()
        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(0)
        )
        self.assertEqual(action, "stale_monitoring")
        self.assertEqual(state.stale_since, at(0).isoformat())

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(299)
        )
        self.assertEqual(action, "stale_monitoring")
        self.assertEqual(state.attempts, [])

        state, action = evaluate_recovery(
            self.settings, state, status("LOCKED"), at(300)
        )
        self.assertEqual(action, "lock_stabilising")
        self.assertIsNone(state.stale_since)

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(301)
        )
        self.assertEqual(action, "stale_monitoring")
        self.assertEqual(state.stale_since, at(301).isoformat())

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(600)
        )
        self.assertEqual(action, "stale_monitoring")
        self.assertEqual(state.attempts, [])

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(601)
        )
        self.assertEqual(action, "restart")
        self.assertEqual(len(state.attempts), 1)
        self.assertEqual(state.last_restart_at, at(601).isoformat())
        self.assertEqual(state.grace_until, at(721).isoformat())
        self.assertEqual(state.next_eligible_at, at(1201).isoformat())
        self.assertFalse(state.lockout)

    def test_grace_and_cooldown_suppress_immediate_repeated_restarts(self):
        state = RecoveryState()
        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(0)
        )
        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(300)
        )
        self.assertEqual(action, "restart")

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(350)
        )
        self.assertEqual(action, "startup_grace")
        self.assertIsNone(state.stale_since)

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(420)
        )
        self.assertEqual(action, "cooldown")
        self.assertEqual(state.stale_since, at(420).isoformat())

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(720)
        )
        self.assertEqual(action, "cooldown")
        self.assertEqual(len(state.attempts), 1)

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(900)
        )
        self.assertEqual(action, "hardware_reset")
        self.assertEqual(len(state.attempts), 2)
        self.assertEqual(state.next_eligible_at, at(2100).isoformat())

    def test_three_attempts_trigger_lockout_until_stable_lock(self):
        state = RecoveryState()
        recovery_actions = []
        current = at(0)
        end = at(2100)
        while current <= end:
            state, action = evaluate_recovery(
                self.settings, state, status("STALE"), current
            )
            if action in {"restart", "hardware_reset"}:
                recovery_actions.append((action, current))
            current += timedelta(seconds=30)

        self.assertEqual(
            recovery_actions,
            [
                ("restart", at(300)),
                ("hardware_reset", at(900)),
                ("hardware_reset", at(2100)),
            ],
        )
        self.assertEqual(len(state.attempts), 3)
        self.assertTrue(state.lockout)

        state, action = evaluate_recovery(
            self.settings, state, status("STALE"), at(2220)
        )
        self.assertEqual(action, "lockout")
        self.assertEqual(len(state.attempts), 3)

        state, action = evaluate_recovery(
            self.settings, state, status("LOCKED"), at(2300)
        )
        self.assertEqual(action, "lock_stabilising")
        state, action = evaluate_recovery(
            self.settings, state, status("LOCKED"), at(2360)
        )
        self.assertEqual(action, "lock_stabilising")
        self.assertTrue(state.lockout)

        state, action = evaluate_recovery(
            self.settings, state, status("LOCKED"), at(2390)
        )
        self.assertEqual(action, "recovered_reset")
        self.assertEqual(state.attempts, [])
        self.assertFalse(state.lockout)
        self.assertIsNone(state.next_eligible_at)
        self.assertIsNone(state.grace_until)

    def test_no_lock_and_unknown_never_trigger_restart(self):
        for kind, expected_action in (
            ("NO LOCK", "no_lock"),
            ("UNKNOWN", "unknown"),
        ):
            state = RecoveryState()
            state, action = evaluate_recovery(
                self.settings, state, status("STALE"), at(0)
            )
            state, action = evaluate_recovery(
                self.settings, state, status("STALE"), at(300)
            )
            self.assertEqual(action, "restart")
            attempts = len(state.attempts)

            current = at(330)
            while current <= at(7200):
                state, action = evaluate_recovery(
                    self.settings, state, status(kind), current
                )
                self.assertEqual(action, expected_action)
                current += timedelta(seconds=30)
            self.assertLessEqual(len(state.attempts), attempts)

    def test_restart_failure_is_counted_and_does_not_loop(self):
        calls = []

        def failed_restart():
            calls.append("attempt")
            return False

        result = run_recovery_check(
            self.settings,
            now=at(0),
            sync_status=status("STALE"),
            restart_callback=failed_restart,
        )
        self.assertEqual(result["action"], "stale_monitoring")

        result = run_recovery_check(
            self.settings,
            now=at(300),
            sync_status=status("STALE"),
            restart_callback=failed_restart,
        )
        self.assertEqual(result["action"], "restart_failed")
        self.assertEqual(calls, ["attempt"])
        self.assertEqual(len(result["state"]["attempts"]), 1)

        result = run_recovery_check(
            self.settings,
            now=at(330),
            sync_status=status("STALE"),
            restart_callback=failed_restart,
        )
        self.assertEqual(result["action"], "startup_grace")
        self.assertEqual(calls, ["attempt"])

    def test_later_attempt_uses_hardware_reset_callback(self):
        restarts = []
        resets = []

        def restart_callback():
            restarts.append("restart")
            return True

        def reset_callback():
            resets.append("reset")
            return True

        first = run_recovery_check(
            self.settings,
            now=at(0),
            sync_status=status("STALE"),
            restart_callback=restart_callback,
            reset_callback=reset_callback,
        )
        self.assertEqual(first["action"], "stale_monitoring")

        second = run_recovery_check(
            self.settings,
            now=at(300),
            sync_status=status("STALE"),
            restart_callback=restart_callback,
            reset_callback=reset_callback,
        )
        self.assertEqual(second["action"], "restart")
        self.assertEqual(restarts, ["restart"])
        self.assertEqual(resets, [])

        run_recovery_check(
            self.settings,
            now=at(420),
            sync_status=status("STALE"),
            restart_callback=restart_callback,
            reset_callback=reset_callback,
        )
        run_recovery_check(
            self.settings,
            now=at(720),
            sync_status=status("STALE"),
            restart_callback=restart_callback,
            reset_callback=reset_callback,
        )
        third = run_recovery_check(
            self.settings,
            now=at(900),
            sync_status=status("STALE"),
            restart_callback=restart_callback,
            reset_callback=reset_callback,
        )
        self.assertEqual(third["action"], "hardware_reset")
        self.assertEqual(restarts, ["restart"])
        self.assertEqual(resets, ["reset"])
        self.assertEqual(len(third["state"]["attempts"]), 2)

    def test_failed_hardware_reset_is_counted(self):
        run_recovery_check(
            self.settings,
            now=at(0),
            sync_status=status("STALE"),
            restart_callback=lambda: True,
            reset_callback=lambda: True,
        )
        run_recovery_check(
            self.settings,
            now=at(300),
            sync_status=status("STALE"),
            restart_callback=lambda: True,
            reset_callback=lambda: True,
        )
        run_recovery_check(
            self.settings,
            now=at(420),
            sync_status=status("STALE"),
            restart_callback=lambda: True,
            reset_callback=lambda: True,
        )
        run_recovery_check(
            self.settings,
            now=at(720),
            sync_status=status("STALE"),
            restart_callback=lambda: True,
            reset_callback=lambda: True,
        )
        result = run_recovery_check(
            self.settings,
            now=at(900),
            sync_status=status("STALE"),
            restart_callback=lambda: True,
            reset_callback=lambda: False,
        )
        self.assertEqual(result["action"], "hardware_reset_failed")
        self.assertEqual(len(result["state"]["attempts"]), 2)

    def test_successful_restart_and_manual_reset_persist(self):
        calls = []

        def successful_restart():
            calls.append("attempt")
            return True

        run_recovery_check(
            self.settings,
            now=at(0),
            sync_status=status("STALE"),
            restart_callback=successful_restart,
        )
        result = run_recovery_check(
            self.settings,
            now=at(300),
            sync_status=status("STALE"),
            restart_callback=successful_restart,
        )
        self.assertEqual(result["action"], "restart")
        self.assertEqual(calls, ["attempt"])
        self.assertTrue(Path(self.settings.state_file).is_file())

        state, error = load_state(self.settings.state_file)
        self.assertIsNone(error)
        self.assertEqual(len(state.attempts), 1)

        reset_recovery_state(self.settings)
        state, error = load_state(self.settings.state_file)
        self.assertIsNone(error)
        self.assertEqual(state.attempts, [])
        self.assertFalse(state.lockout)
        self.assertEqual(state.last_action, "manual_reset")

    def test_corrupt_state_fails_closed_until_reset(self):
        state_path = Path(self.settings.state_file)
        state_path.write_text("{not-json", encoding="utf-8")
        calls = []

        result = run_recovery_check(
            self.settings,
            now=at(0),
            sync_status=status("STALE"),
            restart_callback=lambda: calls.append("attempt") or True,
        )
        self.assertEqual(result["action"], "lockout")
        self.assertEqual(calls, [])
        self.assertTrue(result["state"]["lockout"])

        repaired = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertTrue(repaired["lockout"])
        self.assertEqual(repaired["last_status"], "STALE")

        reset_recovery_state(self.settings)
        state, error = load_state(self.settings.state_file)
        self.assertIsNone(error)
        self.assertFalse(state.lockout)

    def test_disabled_watchdog_does_not_write_state_or_restart(self):
        disabled = RecoveryConfig(
            enabled=False,
            sync_log_file=self.settings.sync_log_file,
            state_file=self.settings.state_file,
        )
        calls = []
        result = run_recovery_check(
            disabled,
            now=at(300),
            sync_status=status("STALE"),
            restart_callback=lambda: calls.append("attempt") or True,
        )
        self.assertEqual(result["action"], "disabled")
        self.assertEqual(calls, [])
        self.assertFalse(Path(disabled.state_file).exists())


if __name__ == "__main__":
    unittest.main()

