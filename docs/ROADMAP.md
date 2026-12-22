# Roadmap

## Phase 1 — Platform validation
- [ ] Confirm target Pi model and 64-bit OS.
- [ ] Record RTL-SDR chipset and driver versions.
- [ ] Verify licenses and pin upstream revisions.
- [ ] Build and smoke-test receiver and decoder independently.

## Phase 2 — Receive path
- [ ] Establish stable RTL-SDR sample input.
- [ ] Validate demodulator-to-decoder handoff.
- [ ] Test decoder with lawful traffic.
- [ ] Measure CPU, memory, and temperature.

## Phase 3 — Audio
- [ ] Identify exact decoded audio format.
- [ ] Play through ALSA.
- [ ] Add optional Icecast output.
- [ ] Test independent output failure and recovery.

## Phase 4 — Service and CLI
- [x] Add configuration and validation.
- [x] Implement start/stop/restart/status/logs.
- [x] Add systemd unit and graceful shutdown.
- [x] Add diagnostics and unit tests.

## Phase 5 — Hardening
- [ ] Long-duration soak test.
- [ ] Test USB disconnect/reconnect.
- [ ] Test Icecast outage/recovery.
- [ ] Document installation and troubleshooting.

## Runtime foundation completed (0.1.0)
- [x] Python CLI, TOML configuration, and validation.
- [x] Generic multi-stage subprocess pipeline with process supervision.
- [x] systemd service template and non-destructive installer.
- [x] Diagnostics and unit tests.
- [ ] Validate the full receive path on the actual Raspberry Pi and RTL-SDR.
- [ ] Implement TETRA signalling / Telive process integration.
- [ ] Verify voice codec output and implement independent ALSA / Icecast sinks.
