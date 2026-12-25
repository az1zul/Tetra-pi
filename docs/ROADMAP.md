# Roadmap

## Runtime foundation completed (0.2.0)

- [x] Python CLI, TOML configuration and validation.
- [x] Generic multi-stage subprocess pipeline with process supervision.
- [x] systemd service template and non-destructive installer.
- [x] Telive managed pseudo-terminal and UDP readiness gate.
- [x] ACELP-to-PCM bridge using external `cdecoder` / `sdecoder`.
- [x] Independent ALSA and optional Icecast output workers.
- [x] Diagnostics and unit tests, including a local mock Icecast source test.

## Dashboard and TTT compatibility (in progress)

- [x] Create isolated dashboard development branch.
- [x] Add TTT format parsers/exporters for GSSI, SSI, REC GSSI, MCC, now-playing, status codes and unknown SDS protocol mappings.
- [x] Add MCC country-code lookup reference data.
- [x] Add synthetic tests; do not include uploaded operator-specific sample files.
- [ ] Add SQLite data model for groups, radio users, calls, frames and recordings.
- [x] Add import preview, merge semantics, full TTT text export and ZIP backup.
- [x] Validate every selected TTT file before one atomic SQLite import transaction.
- [ ] Add an optional, explicitly configured TTT-folder replacement workflow with
      backup and stop-state checks; current exports remain non-destructive downloads.
- [ ] Add tabbed web UI: Overview, Decoded Frames, Calls, Groups, Users, Log, Statistics, Recordings.
- [ ] Add local authentication and LAN-admin / Cloudflare-Access remote read-only mode.
- [ ] Add receiver waterfall proxy restricted to localhost.
- [ ] Add log rotation, 3-day automatic retention and manual retention controls.
- [ ] Validate call/SSI/GSSI event mapping against real clear-call logs from the Pi.
- [ ] Verify per-GSSI MP3 call recording end-to-end before enabling REC in production.

## Target hardware validation

- [ ] Build upstream dependencies on the actual Raspberry Pi.
- [ ] Confirm RTL-SDR detection, stable sample stream and CPU usage.
- [ ] Confirm decoder UDP output reaches Telive.
- [ ] Verify ETSI codec output format and live clear-call playback.
- [ ] Test actual ALSA device and audio permissions.
- [ ] Test Icecast 2.4+ authentication, MP3 playback and reconnect behaviour.
- [ ] Long-duration soak test and USB disconnect/reconnect handling.
