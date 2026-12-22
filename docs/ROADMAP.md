# Roadmap

## Runtime foundation completed (0.2.0)

- [x] Python CLI, TOML configuration and validation.
- [x] Generic multi-stage subprocess pipeline with process supervision.
- [x] systemd service template and non-destructive installer.
- [x] Telive managed pseudo-terminal and UDP readiness gate.
- [x] ACELP-to-PCM bridge using external `cdecoder` / `sdecoder`.
- [x] Independent ALSA and optional Icecast output workers.
- [x] Diagnostics and unit tests, including a local mock Icecast source test.

## Next: target hardware validation

- [ ] Build upstream dependencies on the actual Raspberry Pi.
- [ ] Confirm RTL-SDR detection, stable sample stream and CPU usage.
- [ ] Confirm decoder UDP output reaches Telive.
- [ ] Verify ETSI codec output format and live clear-call playback.
- [ ] Test actual ALSA device and audio permissions.
- [ ] Test Icecast 2.4+ authentication, MP3 playback and reconnect behaviour.
- [ ] Long-duration soak test and USB disconnect/reconnect handling.

## Later improvements

- [ ] Add structured runtime state for active calls and audio statistics.
- [ ] Add optional recording rotation and retention policy.
- [ ] Add multi-channel receiver configuration after single-channel stability is proven.
