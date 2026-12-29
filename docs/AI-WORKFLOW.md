# AI development workflow

This guide is for Codex and other coding agents working in Tetra-pi. Its purpose is to reduce repeated repository exploration and unnecessary context loading while keeping changes safe.

## Session start

1. Read root `AGENTS.md`.
2. Run `git status --short --branch`, `git branch --show-current` and `git log -5 --oneline`.
3. Confirm the working tree is understood. Do not discard, stash or overwrite user changes without permission.
4. Identify the task's subsystem from the reading map in `AGENTS.md`.
5. Read the relevant guide, then inspect only the target module, its direct callers, configuration and tests.

Do not start with a full recursive dump, broad codebase summary or indiscriminate file reads.

## Task-specific inspection

| Task | Start here | Then inspect |
|---|---|---|
| Receiver start/stop, process supervision, readiness | `docs/ARCHITECTURE.md` | `supervisor.py`, `config.py`, related tests and systemd unit |
| TETRA events, call lifecycle, timeslots | `docs/ARCHITECTURE.md` | `telive_events.py`, `receiver_events.py`, `timeslot_status.py`, `dashboard_db.py`, relevant tests |
| Dashboard/API/UI | `docs/ARCHITECTURE.md` and `docs/MEMORY-LIMITS.md` when memory/logging is involved | `dashboard_app.py`, `dashboard_db.py`, matching static asset and tests |
| Audio playback or Icecast | `docs/AUDIO-PIPELINE.md` | `audio_bridge.py`, `multi_audio.py`, config and audio tests |
| Raw recording / normalization / archive | `docs/RAW-ACELP-RECORDER.md` | `raw_recording.py`, `normalize_recordings.py`, Telive patch script and tests |
| Groups, GSSI, REC, TTT files | `docs/GROUPS.md` | `ttt_compat.py`, `dashboard_db.py`, event handling and tests |
| Install, upgrade, systemd, dependencies | `docs/INSTALLATION.md` and `docs/REINSTALL-PRODUCTION.md` | relevant scripts, service units and dependency guide |
| Memory or log retention | `docs/MEMORY-LIMITS.md` | `log_retention.py`, cleanup code, dashboard log endpoint and tests |

The table is a starting map, not proof that a module is the only implementation. Follow concrete imports/calls and test evidence rather than expanding the search speculatively.

## Implementation loop

1. Reproduce or establish the failure from logs, tests, code or a minimal example.
2. Trace the smallest relevant execution path.
3. Write down the expected invariant and the actual violation.
4. Make a focused change.
5. Add or update a regression test at the correct layer.
6. Run the targeted test, then the full CI-equivalent checks when practical.
7. Review `git diff --check` and `git diff`; ensure no secrets, local state or unrelated changes entered the patch.
8. Update the relevant docs if behaviour or operations changed.

Do not read all documentation for every task. Do not repeatedly re-open files already inspected unless they changed or a specific detail needs verification.

## Git and production safeguards

- `main` is the canonical branch. Check the remote state before synchronizing or proposing a merge.
- Never assume a Raspberry Pi deployment is identical to the repository. Verify its actual checkout, commit, service ExecStart, process paths, config paths and data paths before diagnosing production.
- Do not replace the running installation or restart production services as part of a code-only task unless explicitly requested.
- Preserve operator configuration and data. Back up and use a documented migration for database/schema changes.
- Do not merge old branches wholesale or force-push to make history look clean.
- Upstream source revisions are part of the build contract. Inspect the pinned revision and patch anchors before changing upstream build logic.

## Context handoff between sessions

Do not keep a permanently updated diary of every command or conversation in the repository. Such notes become stale and cost tokens to reread.

When a task is unfinished, provide a concise handoff in the session's final response containing:
- current branch and commit;
- exact files changed;
- diagnosis and evidence;
- commands/tests and results;
- remaining next action;
- any production/runtime facts that were actually verified.

Only create or update a committed project-state note when a durable architectural, operational or release fact changes. Never put credentials, personal data, raw recordings, database contents or transient logs in a handoff document.
