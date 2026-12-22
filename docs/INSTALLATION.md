# Installation and first run

The first code milestone provides configuration validation, hardware/tool diagnostics, a CLI, and a systemd-managed command pipeline. It does not yet implement speech decoding, speaker playback, or Icecast output.

## Requirements

- Raspberry Pi OS / Debian 13, 64-bit recommended.
- Python 3.11 or newer.
- systemd.
- Built upstream binaries: `tetra-rtlsdr` and `tetra-rx` for the RTL-SDR single-channel pipeline.

The upstream receiver frontend documents this pipeline shape:

```sh
tetra-rtlsdr -f FREQUENCY_HZ -g GAIN | tetra-rx -r -s /dev/stdin
```

The example configuration deliberately leaves the pipeline disabled and contains a frequency placeholder. Replace it only with a frequency that you are legally authorized to monitor.

## Install Tetra-pi

```sh
git clone https://github.com/az1zul/Tetra-pi.git
cd Tetra-pi
sudo ./scripts/install.sh
```

The installer does not overwrite an existing `/etc/tetra-pi/config.toml`, and it does not enable or start the service automatically.

## Build upstream receive tools

```sh
sudo ./scripts/build-upstreams.sh
```

The helper installs Debian build dependencies, checks out the upstream projects under `/opt/tetra-pi/upstream`, builds them, installs `tetra-rtlsdr` and `tetra-rx` into `/usr/local/bin`, and records the checked-out revisions in `UPSTREAM-VERSIONS.txt`. It does not copy upstream source into this repository. Review the upstream licenses before redistribution.

## Configure and validate

```sh
sudo nano /etc/tetra-pi/config.toml
sudo tetra-pi validate
sudo tetra-pi doctor
```

Set `enabled = true` only after replacing `<SET_AUTHORIZED_FREQUENCY_HZ>` and confirming the binaries are installed. The configured command is executed directly without a shell; command stages are connected through stdin/stdout.

## USB and audio permissions

The service runs as the unprivileged `tetra-pi` system account. Grant that account access to the specific RTL-SDR USB device with a udev rule based on the actual vendor/product IDs reported by `lsusb`. Do not use broad world-writable USB permissions. Add `tetra-pi` to the audio group only when audio playback is implemented and required.

## Enable the service

```sh
sudo systemctl enable --now tetra-pi.service
sudo tetra-pi status
sudo tetra-pi logs
```

## Current limitations

- The current milestone supervises configured command pipelines; it does not yet interpret TETRA signalling or call events.
- Audio decoding/playback and Icecast fan-out are not implemented pending verification of the real codec output format and interface.
- The upstream decoder describes itself as experimental. Run an extended stability test before unattended operation.
