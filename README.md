# Tetra-pi

Headless TETRA receiver orchestration and audio distribution for Raspberry Pi.

## Current release: 0.3.0 — production dashboard and receiver hardening

This release includes:

- A supervised RTL-SDR to `tetra-rx` pipeline, managed Telive session and ETSI ACELP playback.
- Filtered, hourly `receiver-sync.log` telemetry with LOCKED, STALE, NO LOCK and UNKNOWN states.
- An operational dashboard for receiver health, waterfall, calls, groups, radio users, statistics and recordings.
- Automatic GSSI discovery and REC enrollment from `D-SETUP`, last-seen tracking, NEW indicators, inline editing and sorting.
- TTT-compatible GSSI, SSI, REC GSSI, MCC, status-code and unknown-protocol import/export.
- Dual-usage stereo playback, normalized recording archives and steady real-time Icecast output pacing.
- Recording archive search, sorting, stars, comments, sizes, older-than-days selection and a bounded 10-file join operation.
- Repeatable Telive raw ACELP recorder integration, bounded stale-lock recovery, dashboard memory protection, bounded logs and automated tests.

## Quick start

```sh
git clone https://github.com/az1zul/Tetra-pi.git
cd Tetra-pi
sudo ./scripts/build-upstreams.sh
# Install ETSI speech codec separately; see docs/INSTALLATION.md
sudo ./scripts/install.sh
sudo nano /etc/tetra-pi/config.toml
sudo tetra-pi validate
sudo tetra-pi doctor
```

The example configuration keeps Telive and receiver pipelines disabled. Replace `<SET_AUTHORIZED_FREQUENCY_HZ>` with a frequency you are legally authorized to monitor, confirm the upstream binaries are installed, then enable both pipelines. The receiver pipeline must remain below Telive in the configuration file.

Enable the receiver and its independent call collector after validation:

```sh
sudo systemctl enable --now tetra-pi.service tetra-pi-events.service
sudo tetra-pi status
sudo tetra-pi logs
```

The call collector stores call lifecycle rows and a single network-context row. It does not store raw decoded frames. The web dashboard is optional and remains disabled after installation; install its dependencies with `pip install '.[dashboard]'` in the dashboard virtual environment before enabling it. A three-hour cleanup timer removes any closed legacy receiver log. A separate recovery watchdog can restart `tetra-pi.service` safely after a sustained STALE lock; see [recovery watchdog](docs/RECOVERY.md).

## Receiver lock status

Set `sync_log_file` on the receiver pipeline to keep only timestamps and the
kinds (`sync` or `lost`) of synchronization events in
`/var/lib/tetra-pi/receiver-sync.log`. The supervisor drains the merged
`tetra-rx` output continuously and discards every other decoder line, so raw CRC
and signalling output is not retained. Repeated events of the same kind are
coalesced to one line per second; a transition to or from `lost` is written
immediately. The example configuration wraps
`tetra-rx` with `stdbuf -oL -eL` so events reach the filter promptly through a
pipe.

The active file rotates on the first event of each new UTC hour. Only one
archive, `receiver-sync.log.1`, is retained and is replaced on the next rotation.
The dashboard reads the bounded tail of these files and shows:

- **LOCKED** when the latest event is a verified sync no older than 15 seconds.
- **STALE** when the last verified sync is older than 15 seconds.
- **NO LOCK** when the receiver reports that synchronization was lost.
- **UNKNOWN** when no synchronization event has been recorded yet.

Receiver lock status never uses RSSI or the receiver service's `active` state as
proof of synchronization.

## CLI

```text
tetra-pi validate
tetra-pi doctor
tetra-pi config
tetra-pi start
tetra-pi stop
tetra-pi restart
tetra-pi status
tetra-pi logs
tetra-pi recovery-status
tetra-pi recovery-reset
tetra-pi daemon   # used by systemd
```

## Architecture and dependencies

- Receiver frontend: [alphafox02/tetra-rtlsdr](https://github.com/alphafox02/tetra-rtlsdr)
- Decoder: [sq5bpf/osmo-tetra-sq5bpf-2](https://github.com/sq5bpf/osmo-tetra-sq5bpf-2)
- Signalling / voice tools: [sq5bpf/telive-2](https://github.com/sq5bpf/telive-2)
- ETSI speech codec installer: [sq5bpf/install-tetra-codec](https://github.com/sq5bpf/install-tetra-codec)

The receive path is `tetra-rtlsdr | tetra-rx`. The decoder sends signalling to Telive over UDP. Telive passes ACELP voice frames to the replacement `tplay` command, which decodes them to PCM and routes audio to ALSA and, optionally, Icecast.

See [installation](docs/INSTALLATION.md), [production reinstall manual](docs/REINSTALL-PRODUCTION.md), [Groups, GSSI discovery and TTT compatibility](docs/GROUPS.md), [dashboard memory protection](docs/MEMORY-LIMITS.md), [raw ACELP recorder](docs/RAW-ACELP-RECORDER.md), [architecture](docs/ARCHITECTURE.md), [dependency evaluation](docs/DEPENDENCIES.md), [audio pipeline](docs/AUDIO-PIPELINE.md), [recovery watchdog](docs/RECOVERY.md), [changelog](CHANGELOG.md), and [roadmap](docs/ROADMAP.md).

## Legal and licensing

Use only for lawful reception of unencrypted communications or systems for which the operator is explicitly authorized. Tetra-pi does not provide key recovery or unauthorized decryption. Third-party tools retain their own licenses; review their upstream terms before installing or redistributing them. The ETSI speech codec is not bundled or redistributed by this repository.
