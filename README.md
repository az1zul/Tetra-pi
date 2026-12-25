# Tetra-pi

Headless TETRA receiver orchestration and audio distribution for Raspberry Pi.

## Current release: 0.2.0 — receive, Telive and audio foundation

This release adds:

- Python 3.11+ CLI and TOML configuration validation.
- A supervised subprocess receive pipeline: RTL-SDR demodulator to TETRA decoder.
- Managed Telive ncurses session in a pseudo-terminal, with UDP readiness gating.
- ACELP playback bridge using external `cdecoder` / `sdecoder`.
- Separate ALSA speaker and optional Icecast MP3 output workers.
- Bounded audio queues, Icecast reconnect handling and systemd integration.
- Installer, upstream build helper, diagnostics and unit tests.

The full chain still needs testing with the target Raspberry Pi, RTL-SDR and actual ETSI codec binaries. No hardware success is claimed by this release.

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

Enable the service only after validation:

```sh
sudo systemctl enable --now tetra-pi.service
sudo tetra-pi status
sudo tetra-pi logs
```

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
tetra-pi daemon   # used by systemd
```

## Architecture and dependencies

- Receiver frontend: [alphafox02/tetra-rtlsdr](https://github.com/alphafox02/tetra-rtlsdr)
- Decoder: [sq5bpf/osmo-tetra-sq5bpf-2](https://github.com/sq5bpf/osmo-tetra-sq5bpf-2)
- Signalling / voice tools: [sq5bpf/telive-2](https://github.com/sq5bpf/telive-2)
- ETSI speech codec installer: [sq5bpf/install-tetra-codec](https://github.com/sq5bpf/install-tetra-codec)

The receive path is `tetra-rtlsdr | tetra-rx`. The decoder sends signalling to Telive over UDP. Telive passes ACELP voice frames to the replacement `tplay` command, which decodes them to PCM and routes audio to ALSA and, optionally, Icecast.

See [installation](docs/INSTALLATION.md), [architecture](docs/ARCHITECTURE.md), [dependency evaluation](docs/DEPENDENCIES.md), [audio pipeline](docs/AUDIO-PIPELINE.md), and [roadmap](docs/ROADMAP.md).

## Legal and licensing

Use only for lawful reception of unencrypted communications or systems for which the operator is explicitly authorized. Tetra-pi does not provide key recovery or unauthorized decryption. Third-party tools retain their own licenses; review their upstream terms before installing or redistributing them. The ETSI speech codec is not bundled or redistributed by this repository.

## Optional monitoring dashboard (development branch)

The tabbed dashboard is being developed separately on
`feature/dashboard-ttt-compatible`. It is optional and does not replace or
restart the receiver service.

After checking out this branch and installing Tetra-pi, install the dashboard
with:

```sh
sudo sh ./scripts/install-dashboard.sh
sudo cat /etc/tetra-pi/dashboard.env
```

Open `http://<raspberry-pi-lan-ip>:8766` from the LAN. The installer creates
a random dashboard password and signing secret if the environment file does
not already exist. Keep that file private.

For remote access, configure Cloudflare Tunnel to send the hostname to
`http://127.0.0.1:8766`, then protect the hostname with a Cloudflare Access
policy. Do not publish the dashboard port directly to the public Internet.
Remote sessions are read-only; editing groups, radio IDs, REC selections,
TTT import/export and log deletion are LAN-only.

### TTT data interchange and privacy

The dashboard supports the documented TTT text formats for GSSI, SSI, selected
recording GSSIs, MCC country names, status codes, unknown SDS protocol
parameters and now-playing status. See
[TTT compatibility](docs/TTT-COMPATIBILITY.md).

Only the MCC country-name reference list is committed under
`data/ttt/TETRA_mcc.txt`. Operator-specific GSSI/SSI lists, selected recording
groups, now-playing files and network-specific configuration remain local and
are ignored by Git.

### Dashboard implementation status

The current branch includes the SQLite identity database, validated multi-file
TTT import with preview, single-file export and full ZIP backup, a responsive
tabbed UI, LAN-only identity and REC editing, dashboard login, remote read-only
sessions, archived-log retention, receiver SYNC/CRC parsing, Telive signalling-
log collection, a dedicated RF Waterfall tab, and four live TS1–TS4 Overview
cards with ISSI/GSSI labels resolved from the TTT identity database.

The Waterfall uses the same RTL-SDR IQ stream as the TETRA decoder. Its FFT
branch is disabled by default and can be enabled from the dashboard; the current
patch targets 512 FFT bins and approximately 5 updates per second at the default
1.8 MS/s sample rate. Frequency, gain and PPM controls are proxied through the
authenticated dashboard to the receiver's loopback-only HTTP API. Changing
frequency or PPM affects the shared receiver and can temporarily interrupt TETRA
synchronization and audio. The full upstream patch is applied when
`scripts/build-upstreams.sh` rebuilds `tetra-rtlsdr`.

The dashboard, waterfall, timeslot metadata and raw ACELP recorder are
development features that must be deployed and verified on the target Pi. The
timeslot number is taken from the decoder's TDMA timestamp (TN 1–4); it is not
derived from the usage index (IDX). The Calls tab intentionally shows raw
SSI/usage fields rather than guessing caller/called roles. REC selections are
persisted in SQLite and synchronized to Telive. The recorder writes raw ACELP
only for explicitly selected GSSIs when signalling explicitly identifies
ENCR:0; completed sessions are decoded offline to MP3 and registered in the
dashboard. See docs/RAW-ACELP-RECORDER.md. Hardware-level recording and MP3
playback still require verification on the target Pi. Cloudflare Tunnel/Access
must be configured separately.
