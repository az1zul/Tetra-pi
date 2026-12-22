# Tetra-pi

Headless TETRA receiver orchestration and audio distribution for Raspberry Pi.

## Current release: 0.1.0 — runtime foundation

The first runtime milestone includes:

- A Python 3.11+ CLI.
- TOML configuration and validation.
- A subprocess pipeline runner that connects command stages through stdin/stdout without invoking a shell.
- Process monitoring, graceful shutdown, and configurable restart policies.
- `systemd` service integration and a non-destructive installer.
- Hardware/dependency diagnostics and unit tests.
- A helper script to build the upstream RTL-SDR frontend and TETRA decoder on Debian-based Pi systems.

**Not implemented yet:** TETRA call/audio decoding, ALSA speaker playback, Icecast streaming, and Telive UI integration. Those require validation of the real voice codec output and the target Raspberry Pi environment.

## Quick start

```sh
git clone https://github.com/az1zul/Tetra-pi.git
cd Tetra-pi
sudo ./scripts/build-upstreams.sh
sudo ./scripts/install.sh
sudo nano /etc/tetra-pi/config.toml
sudo tetra-pi validate
sudo tetra-pi doctor
```

The build helper installs the required Debian development packages, builds upstream tools under `/opt/tetra-pi/upstream`, and installs `tetra-rtlsdr` and `tetra-rx` into `/usr/local/bin`. It records the source revisions used. Upstream source is kept outside this repository.

The example receiver pipeline is disabled by default. Replace `<SET_AUTHORIZED_FREQUENCY_HZ>` with a frequency you are legally authorized to monitor, verify that both binaries are installed, and then set `enabled = true`.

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

The current configured receive path is `tetra-rtlsdr | tetra-rx`. Telive integration and audio routing will be added after verifying the target system's actual runtime interfaces.

See [installation notes](docs/INSTALLATION.md), [architecture](docs/ARCHITECTURE.md), [dependency evaluation](docs/DEPENDENCIES.md), [audio pipeline](docs/AUDIO-PIPELINE.md), and the [roadmap](docs/ROADMAP.md).

## Legal and licensing

Use only for lawful reception of unencrypted communications or systems for which the operator is explicitly authorized. This project does not implement key recovery or unauthorized decryption. Third-party tools retain their own licenses; see their upstream repositories before installing or redistributing them.
