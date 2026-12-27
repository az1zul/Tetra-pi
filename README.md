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

Enable the receiver and its independent call collector after validation:

```sh
sudo systemctl enable --now tetra-pi.service tetra-pi-events.service
sudo tetra-pi status
sudo tetra-pi logs
```

The call collector stores call lifecycle rows and a single network-context row. It does not store raw decoded frames. The web dashboard is optional and remains disabled after installation; install its dependencies with `pip install '.[dashboard]'` in the dashboard virtual environment before enabling it. Receiver console output is discarded by default, and a three-hour cleanup timer removes any closed legacy receiver log.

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

See [installation](docs/INSTALLATION.md), [dashboard memory protection](docs/MEMORY-LIMITS.md), [architecture](docs/ARCHITECTURE.md), [dependency evaluation](docs/DEPENDENCIES.md), [audio pipeline](docs/AUDIO-PIPELINE.md), and [roadmap](docs/ROADMAP.md).

## Legal and licensing

Use only for lawful reception of unencrypted communications or systems for which the operator is explicitly authorized. Tetra-pi does not provide key recovery or unauthorized decryption. Third-party tools retain their own licenses; review their upstream terms before installing or redistributing them. The ETSI speech codec is not bundled or redistributed by this repository.
