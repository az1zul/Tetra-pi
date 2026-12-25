# Installation and first run

Release 0.2.0 includes a CLI, TOML configuration, process supervision, a managed Telive pseudo-terminal, and an ACELP-to-PCM audio bridge. The full receive and audio chain still needs target Raspberry Pi validation.

## Requirements

- Raspberry Pi OS / Debian 13; 64-bit recommended.
- Python 3.11 or newer and systemd.
- RTL-SDR hardware and a suitable udev access rule.
- Icecast 2.4+ only when network streaming is enabled.

## Build receiver, decoder and Telive

```sh
git clone https://github.com/az1zul/Tetra-pi.git
cd Tetra-pi
sudo ./scripts/build-upstreams.sh
```

The helper installs Debian development dependencies, builds `tetra-rtlsdr`, `tetra-rx` and Telive under `/opt/tetra-pi/upstream`, and installs the receiver and decoder binaries to `/usr/local/bin`. It applies Tetra-pi's maintained RF waterfall patch to `tetra-rtlsdr` and the TN timeslot metadata patch to `osmo-tetra` before compiling. It records the checked-out commit hashes and patch state in `UPSTREAM-VERSIONS.txt`. The upstream source remains outside this repository.

### Rebuild the receiver after Waterfall or timeslot changes

The dedicated dashboard Waterfall uses the embedded HTTP endpoint in
`tetra-rtlsdr` on loopback port 8765. Its FFT starts disabled; the dashboard
can enable/disable it and adjust frequency, tuner gain and PPM at runtime.
The Overview TS1–TS4 cards also require the patched `tetra-rx`, which adds
`TN:1..4` metadata to Telive signalling events. Both patches are applied by
`scripts/build-upstreams.sh`; rebuild is required before these features work
on an existing receiver binary.

For an existing installation, stop the receiver pipeline before rebuilding so
the RTL-SDR is released:

```sh
sudo systemctl stop tetra-pi.service
cd /tmp/Tetra-pi
git pull --ff-only origin feature/dashboard-ttt-compatible
sudo BUILD_JOBS=2 ./scripts/build-upstreams.sh
sudo systemctl start tetra-pi.service
```

Then update the dashboard source and static assets as described in the
dashboard installation section. Restart only `tetra-pi-dashboard.service`
after copying the dashboard files. The dashboard control API proxies to
`127.0.0.1:8765`; do not expose the upstream port directly on the LAN or
Internet. The receiver must use the single-channel `-w 8765` option for this
dashboard integration. Frequency and PPM changes affect the same tuner as the
decoder and can interrupt synchronization and audio briefly.

## Install the ETSI speech codec separately

Telive requires the TETRA ACELP speech codec (`cdecoder` and `sdecoder`) for live voice playback. The upstream codec installer downloads the ETSI reference package, checks its checksum, applies patches and compiles it. Read the installer and review the ETSI terms before running it; its documentation warns that redistribution may be restricted.

```sh
git clone https://github.com/sq5bpf/install-tetra-codec.git
cd install-tetra-codec
less install.sh
./install.sh
```

The upstream installer normally places executables in `/tetra/bin`. The example config expects `/tetra/bin/cdecoder` and `/tetra/bin/sdecoder`.

## Install Tetra-pi

From the Tetra-pi checkout:

```sh
sudo ./scripts/install.sh
```

The installer creates an unprivileged `tetra-pi` service account, installs the CLI and Telive/audio wrappers, and creates `/etc/tetra-pi/config.toml`. It never overwrites an existing config. For an existing installation it writes a fresh `config.toml.example` alongside the live config so new settings can be merged deliberately. It does not enable or start the service automatically.

## Configure the receiver and Telive

Edit:

```sh
sudo nano /etc/tetra-pi/config.toml
```

The example defines two disabled pipelines. Enable both only after the upstream builds and speech codec installation succeed:

- `telive`: starts `rxx` inside a managed pseudo-terminal and waits for its configured UDP port to be bound.
- `rtl-single-channel`: runs `tetra-rtlsdr` and pipes its unpacked bitstream into `tetra-rx`.

Keep Telive listed before the RTL pipeline. The receiver pipeline declares `requires = ["telive"]`; validation rejects it if Telive is disabled or listed after it.

Replace `<SET_AUTHORIZED_FREQUENCY_HZ>` with a frequency you are legally authorized to monitor, then enable both pipeline entries. Do not start the example with its placeholder frequency. The process arguments are executed directly without a shell.

Validate and inspect dependencies:

```sh
sudo tetra-pi validate
sudo tetra-pi doctor
```

The installer adds the service account to the `audio` group. Configure the correct ALSA output and a device-specific udev rule for the RTL-SDR. Do not use broad world-writable USB permissions.

## Two simultaneous calls on Left/Right (stereo2)

To route up to two separate, unencrypted TETRA usage streams to a stereo speaker:

1. Set `[audio]` to `mode = "stereo2"` and `channels = 2`. Keep the sample rate at 8000.
2. Keep `local_enabled = true` for the speaker. Icecast can remain disabled.
3. Re-run `sudo ./scripts/build-upstreams.sh` from this Tetra-pi checkout. The helper applies the maintained stereo2 patch to upstream `telive.c` before compiling Telive.
4. Re-run `sudo ./scripts/install.sh` to install the updated Python bridge and PTY launcher while preserving the existing `/etc/tetra-pi/config.toml`.
5. Restart with `sudo systemctl restart tetra-pi.service`.

The first active usage ID is sent to Left and the second to Right. A third usage is ignored while both sides are occupied. A usage slot is released after `stream_idle_timeout_seconds` without another traffic frame (default 8 seconds). This feature works across time slots/usage IDs carried by the one tuned RF carrier; it does not frequency-scan.

The Telive source patch is deliberately version-checked. If upstream `telive.c` changes around the patched functions, the build stops rather than applying a potentially incorrect edit. The build helper reverses its own patch before pulling upstream and reapplies it before compilation.

## Optional Icecast output

The example port is set to 18080. Change it to match the Icecast listener you intend to use.

1. Edit `[icecast]` and set `enabled = true`.
2. Set host, port, mount, source username and TLS setting.
3. Put the source password in `/etc/tetra-pi/icecast.env` as `TETRA_PI_ICECAST_PASSWORD=...`.
4. Keep owner `root:tetra-pi` and mode `0640`.

The bridge encodes MP3 using FFmpeg and sends it using libshout. Icecast errors are retried independently from local speaker output.

## Enable the systemd service

```sh
sudo systemctl enable --now tetra-pi.service
sudo tetra-pi status
sudo tetra-pi logs
```

## Current limitations

- The build scripts have not been executed on the target Pi in this development environment.
- The TETRA decoder upstream describes itself as experimental and warns about crashes with real-world traffic.
- The assumed audio format is mono S16_LE at 8 kHz based on Telive's scripts; verify it with the actual codec binaries.
- Local tests used pass-through stand-in decoder programs and a mock Icecast HTTP server. They did not test the ETSI codec, actual ALSA hardware, real Icecast or RTL-SDR reception.
- Only clear voice calls that the operator is authorized to receive should be monitored or relayed. Tetra-pi provides no key recovery or decryption facility.
