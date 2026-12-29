# Tetra-pi — AI Project Instructions

These instructions apply to the entire repository. Read this file first, then read only the task-relevant documentation linked below. Do not recursively read the repository or unrelated modules by default.

## Source of truth

- The checked-out Git branch and working tree are the code being edited.
- `main` is the canonical integration and release branch.
- The repository README and `docs/` describe intended behaviour; verify implementation in code when changing it.
- A running Raspberry Pi installation may differ from this checkout. Never assume deployed files, services, configuration, database or upstream binaries match GitHub.
- Before implementation, inspect `git status`, current branch, HEAD and relevant recent commits. Preserve uncommitted user changes.
- Do not resurrect old feature branches or merge branches wholesale. Do not force-push or rewrite history.

## Project summary

Tetra-pi is a headless Raspberry Pi TETRA receiver orchestration, event/dashboard, audio distribution and raw ACELP recording project. Python package source is under `src/tetra_pi/`; tests are under `tests/`; systemd units are under `systemd/`; install/build helpers are under `scripts/`.

Current repository version: 0.3.0. See `docs/PROJECT-BASELINE.md` and `CHANGELOG.md`.

## Task-first reading map

Read only the relevant guide before editing:

- Overall component boundaries and startup: `docs/ARCHITECTURE.md`
- Dashboard pages, authentication and LAN/remote access: `docs/DASHBOARD.md`
- SQLite schema, event ingestion, call lifecycle and timeslot limitations: `docs/DATABASE.md`
- Audio decoding, single/stereo2 modes, ALSA, queues, Icecast: `docs/AUDIO-PIPELINE.md`
- Raw ACELP capture and GSSI allowlist: `docs/RAW-ACELP-RECORDER.md`
- Groups, GSSI discovery, REC and TTT import/export: `docs/GROUPS.md`
- Dashboard memory/cgroup protection: `docs/MEMORY-LIMITS.md`
- Build, installation and runtime prerequisites: `docs/INSTALLATION.md`
- Production reinstall procedure: `docs/REINSTALL-PRODUCTION.md`
- Third-party upstreams and dependencies: `docs/DEPENDENCIES.md`
- Planned work: `docs/ROADMAP.md`
- Token-efficient investigation and change workflow: `docs/AI-WORKFLOW.md`

For a focused task, inspect the named module and its direct callers, tests and configuration only. Expand the search when evidence shows the dependency surface is larger.

## Non-negotiable engineering rules

1. Diagnose before editing. State the observed failure, relevant evidence and smallest likely fix.
2. Make the smallest targeted change. Do not rewrite working subsystems, reformat unrelated files or perform opportunistic refactors.
3. Preserve CLI, config, API, database and TTT file compatibility unless the task explicitly requires a change.
4. Treat SQLite schema changes as migrations. Never delete, recreate or casually rewrite a live database.
5. Keep runtime secrets, passwords, tokens, private recordings, live databases and host-specific configuration out of Git. Use example files with placeholders.
6. Do not overwrite `/etc/tetra-pi/config.toml` or other operator configuration during installation or upgrades.
7. Keep service lifecycle and privilege boundaries intact. Do not run the receiver/dashboard as root unless a documented requirement proves it necessary.
8. Keep audio output workers isolated and bounded; an Icecast failure must not stall local playback or decoder input.
9. Raw recording must fail closed: only explicitly known clear calls (`ENCR:0`) and allowlisted GSSI may be recorded. Do not add decryption, key recovery or bypass behaviour.
10. Preserve the Telive patch's source-anchor checks and pinned-upstream compatibility safeguards. Never silently apply a partial patch after upstream source changes.
11. Do not assume README claims prove hardware behaviour. Separate automated test evidence from Raspberry Pi, SDR, codec, ALSA and real Icecast validation.
12. Never claim a test, deployment or service restart succeeded unless its result was observed.

## Validation

Use the narrowest relevant tests first, then run the full repository CI-equivalent suite when practical:

```sh
sh -n scripts/build-upstreams.sh
sh -n scripts/install.sh
PYTHONPATH=src python -m unittest discover -s tests -v
python -m compileall -q src tests
PYTHONPATH=src python -m tetra_pi --config config/config.example.toml validate
```

The GitHub Actions workflow also builds the patched pinned Telive source. Do not claim that this host-side CI validates real SDR reception, the ETSI codec, ALSA hardware or a production Icecast server.

## Required completion report

At the end, report:
- root cause or reason for the change;
- files changed and externally visible behaviour/API/schema impact;
- exact tests/commands run and pass/fail result;
- anything not tested, especially hardware/runtime validation;
- deployment or migration steps, if any.

Update the relevant documentation when behaviour, configuration, operations or architecture changes. Keep this file short and stable; put detailed explanations in the relevant `docs/` file.
