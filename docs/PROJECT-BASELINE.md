# Project baseline

This document records the repository baseline at the time the AI workflow guidance was added. It describes the checked-in project, not a guarantee that every feature has been validated on every Raspberry Pi deployment.

## Repository baseline

- Canonical branch: `main`
- Package version: `0.3.0`
- Runtime target documented by the project: Raspberry Pi OS / Debian 13, 64-bit recommended
- Python requirement: 3.11 or newer
- Process manager: systemd
- Main Python package: `src/tetra_pi/`
- Automated tests: `tests/`
- GitHub Actions: `.github/workflows/tests.yml`

The root README describes the current release as production dashboard and receiver hardening. Consult `CHANGELOG.md` for the release history and `docs/ROADMAP.md` for planned work.

## Main checked-in capabilities

- Supervised RTL-SDR receiver and TETRA decoder pipeline.
- Managed Telive session and filtered receiver synchronization telemetry.
- CLI validation, diagnostics, service lifecycle and status commands.
- Dashboard for receiver state, calls, groups, radio users, statistics and recordings.
- GSSI discovery, group metadata and TTT-compatible import/export.
- Audio decode/playback bridge with independent local ALSA and optional Icecast output.
- Raw ACELP recording workflow controlled by GSSI allowlist and explicit clear-call status.
- Recording archive and normalization support.
- SQLite-backed dashboard/event data and automated unit tests.

These are repository-level capabilities. Actual runtime availability depends on the deployed commit, installed upstream binaries, codec, configuration, systemd units, hardware and data state.

## Important boundaries and caveats

- The dashboard is optional and is not automatically enabled by installation.
- The sample configuration has receiver and Telive pipelines disabled and contains an authorized-frequency placeholder. It must be configured before starting.
- The ETSI speech codec is installed separately and is not bundled in this repository.
- Upstream receiver, decoder and Telive components are external dependencies. Their revisions and patch compatibility must be checked during build/update work.
- Automated tests and CI do not prove reception on a physical RTL-SDR, actual codec output, ALSA playback, real Icecast delivery or long-duration stability.
- The decoder upstream is described as experimental; treat hardware soak testing as a separate validation requirement.
- Raw recording must remain restricted to explicitly known clear calls and selected GSSI. Do not weaken the fail-closed behaviour.
- SQLite data, recordings, credentials and host-specific configuration are runtime state and must not be committed.

## Production baseline verification

Before describing a particular Raspberry Pi as running this baseline, verify on that host:

```sh
git -C /path/to/Tetra-pi status --short --branch
git -C /path/to/Tetra-pi rev-parse HEAD
systemctl status tetra-pi.service tetra-pi-events.service tetra-pi-dashboard.service
systemctl cat tetra-pi.service
```

Use the actual installed checkout path and service names present on the host. Do not assume all optional units are installed or enabled. Check the active process command lines, configuration path and data directory when the service definition alone is insufficient.

## Updating this document

Update this baseline only when a durable release-level capability, supported platform, dependency boundary or operational requirement changes. Do not append routine commit-by-commit notes. Keep transient task progress in the session handoff instead.
