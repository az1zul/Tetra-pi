# Roadmap

## Current baseline: 0.3.0

Release 0.3.0 is the operational Raspberry Pi baseline. The checklist below
distinguishes code already integrated and deployed from work that still needs
hardware validation or an operational policy.

## Completed in 0.3.0

### Receiver and audio

- [x] Python CLI, TOML configuration, validation and diagnostics.
- [x] Supervised RTL-SDR to `tetra-rx` pipeline with production systemd units.
- [x] Managed Telive pseudo-terminal and UDP readiness gate.
- [x] ETSI ACELP playback through `cdecoder` and `sdecoder`.
- [x] Independent ALSA and Icecast output paths with reconnect handling.
- [x] Dual-usage stereo TETRA playback with bounded decoder queues.
- [x] Steady 20 ms PCM pacing into FFmpeg for Icecast output, with configurable stream-only gain (+6.0 dB) and a -1 dBFS peak limiter.
- [x] Archived recording regeneration with loudness normalization.
- [x] Fail-closed raw ACELP recorder patch with repeatable build and CI checks.
- [x] Separate stale-lock recovery watchdog with five-minute continuity, post-restart grace, exponential cooldown, service restart on attempt one, RTL-SDR hardware reset escalation on later attempts, three-attempt lockout, NO LOCK/UNKNOWN suppression and CLI status/reset.

### Dashboard and data

- [x] Receiver health, waterfall, calls, groups, users, statistics and recordings tabs, including live lock/stale, downlink/uplink frequency, encryption telemetry, and a side-by-side service/database summary with recording count and archive size.
- [x] Filtered hourly receiver lock telemetry for LOCKED, STALE, NO LOCK and UNKNOWN.
- [x] Call lifecycle storage without retaining raw decoded frames.
- [x] Recording playback with on-demand audio loading, seeking, normalization, GSSI/ISSI search with view reset, date/size sorting, stars, 500-character comments, star-protected batch deletion, per-file/total size, custom older-than-days selection and a 10-file join limit.
- [x] Automatic GSSI discovery from `D-SETUP` with first/last seen tracking.
- [x] Same-day NEW indicator, alias display, global ISSI aliases across TTT GSSI mappings, sorting, inline group editing and automatic REC enrollment for newly discovered GSSIs.
- [x] REC selection remains editable in the group editor and feeds TTT export and the raw-recorder allowlist; atomic batch API support is retained.
- [x] TTT-compatible GSSI, SSI, REC GSSI, MCC, status and SDS protocol files.
- [x] Dashboard authentication, LAN editing and remote read-only access.
- [x] Dashboard memory limits, cgroup DTB setup and bounded/rotated logs.
- [x] Production reinstall and Groups/GSSI operator documentation.

## Validated on production Raspberry Pi

- [x] Upstream dependencies built on the target Raspberry Pi.
- [x] RTL-SDR reception produces a stable receiver stream and real TETRA calls.
- [x] Telive signalling reaches the call collector and dashboard.
- [x] ETSI codecs decode clear calls for production playback.
- [x] ALSA and Icecast paths operate on the production host; web player and VLC playback confirmed smooth after the pacing correction.
- [x] Dashboard memory protection is enforced by the kernel cgroup controller.
- [x] Receiver lock status uses the filtered sync log instead of `receiver.log`.

## Validation and retention still required

- [ ] Tune and monitor the current +6.0 dB Icecast gain during sustained
  single-channel and dual-channel peaks; confirm the limiter prevents clipping
  without making speech sound over-compressed.
- [ ] Validate the integrated raw ACELP recorder end-to-end on real clear traffic:
  dashboard REC allowlist, Telive `.raw.ready`, decoder output, MP3 playback and
  database registration.
- [ ] Confirm fail-closed behaviour on production traffic for encrypted calls,
  unknown encryption state, removed REC groups and incomplete `.raw.tmp` files.
- [ ] Design and enforce retention for MP3 and raw archives by age and total
  disk budget, including recovery guidance for interrupted recordings.
- [ ] Run a multi-day soak test covering continuous reception, dashboard clients,
  log rotation, backup and disk usage.
- [ ] Exercise RTL-SDR USB disconnect/reconnect and power-loss recovery on the
  target Pi hardware.
- [ ] Soak-test the recovery watchdog against genuine RTL-SDR or decoder hangs
  and confirm that systemd restart, cooldown and lockout behave on the Pi.
- [ ] Rehearse a full production restore from backup and record recovery time.

## Candidate work for the next release

- [ ] Add audio pipeline metrics such as queue pressure, dropped frames, encoder
  restarts and Icecast buffer activity.
- [ ] Add automatic disk-space guards that pause or prune recordings before the
  root filesystem is exhausted.
- [ ] Add configurable recording retention and archive export workflows.
- [ ] Add dashboard views for audio quality and raw-recorder health.
- [ ] Add multi-channel receiver configuration after the single-channel pipeline
  and retention policy are fully proven.

## Release discipline

- [x] Keep GitHub `main` as the canonical branch.
- [x] Version Python package metadata and CLI output together.
- [x] Tag production baselines such as `v0.3.0`.
- [ ] Publish release notes and upgrade/rollback steps for every tagged release.
- [ ] Keep the production reinstall manual verified against each release.
