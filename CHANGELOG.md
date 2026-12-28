# Changelog

## 0.3.0 — 2026-12-28

### Added

- Production dashboard for receiver health, waterfall, calls, groups, radio users, statistics and recordings.
- Filtered hourly `receiver-sync.log` telemetry with LOCKED, STALE, NO LOCK and UNKNOWN states.
- Automatic GSSI discovery from Telive `D-SETUP` events, including `first_seen`, `last_seen` and same-day NEW indicators.
- TTT-compatible import/export for GSSI, SSI, REC GSSI, MCC, status codes and unknown SDS protocols.
- Group search, numeric/date/name sorting, automatic REC enrollment for newly discovered GSSIs and inline group editing.
- Fail-closed Telive raw ACELP recorder patch, pinned build checks and patch reverse/re-apply coverage.
- Dashboard memory cgroup protection and Raspberry Pi 4 DTB setup helper.
- Production reinstall and Groups/GSSI operator documentation.

### Changed

- Group Priority and Lockout skip are documented as TTT metadata and are directly editable without changing runtime audio selection.
- Group alias display no longer mixes MCC country names into the alias column.
- Icecast PCM input is paced at one 20 ms frame per real-time tick to avoid choppy burst output.

### Fixed

- Receiver synchronization status no longer depends on the retired multi-gigabyte receiver log.
- Raw recorder errors during failed transcodes preserve the raw source without masking the original decoder error.
- TTT group imports preserve runtime observation fields such as `last_seen` and `first_seen`.

### Removed

- Retired Decoded Frames and Log dashboard tabs, together with the unused dashboard API routes.
- Raw decoded-frame storage from the dashboard database.

### Operational notes

- The raw ACELP recorder requires explicit clear-call signalling and a configured GSSI allowlist.
- Raw archives and MP3 recordings do not yet have automatic retention; monitor disk capacity.
- Hardware end-to-end raw recorder validation and archive-retention policy remain deployment checks even though the code is integrated on `main`.

## 0.2.0

- Initial CLI, TOML configuration, supervised receive pipeline, managed Telive session and ALSA/Icecast audio foundation.
