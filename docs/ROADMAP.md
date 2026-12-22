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
- [ ] Add configuration and validation.
- [ ] Implement start/stop/restart/status/logs.
- [ ] Add systemd unit and graceful shutdown.
- [ ] Add health checks and diagnostics.

## Phase 5 — Hardening
- [ ] Long-duration soak test.
- [ ] Test USB disconnect/reconnect.
- [ ] Test Icecast outage/recovery.
- [ ] Document installation and troubleshooting.

Current milestone: planning and upstream evaluation. No runtime code has been committed.
