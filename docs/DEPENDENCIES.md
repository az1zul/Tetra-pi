# Dependencies and upstream evaluation

| Component | Upstream | Role | Status |
|---|---|---|---|
| RTL-SDR frontend | https://github.com/alphafox02/tetra-rtlsdr | DQPSK demodulator | Built by helper; external dependency |
| TETRA decoder | https://github.com/sq5bpf/osmo-tetra-sq5bpf-2 | `tetra-rx` PHY/MAC decoder and UDP output | Experimental upstream; build from source |
| Telive | https://github.com/sq5bpf/telive-2 | Signalling, call handling and clear-call playback | Built by helper; ncurses UI managed in a pseudo-terminal |
| ETSI ACELP codec | https://github.com/sq5bpf/install-tetra-codec | `cdecoder` / `sdecoder` speech conversion | Installed separately by operator; not bundled |
| ALSA | https://www.alsa-project.org/ | Local speaker output | Uses `aplay` |
| FFmpeg | https://ffmpeg.org/ | Encode raw PCM to MP3 | Debian package dependency for Icecast output |
| libshout | https://github.com/xiph/Icecast-libshout | Icecast source protocol | HTTP source with MP3 format |
| Icecast | https://icecast.org/ | Network audio distribution | Target compatibility: 2.4+ |

## Receive pipeline

```sh
tetra-rtlsdr -f FREQUENCY_HZ -g 0 | tetra-rx -r -s /dev/stdin
```

The frontend emits the unpacked bitstream expected by `tetra-rx`. The decoder sends decoded signalling to Telive using `TETRA_HACK_IP`, `TETRA_HACK_PORT` and `TETRA_HACK_RXID`; the sample uses loopback UDP port 7379.

## Speech codec installation

Telive's live `tplay` path sends ACELP frames through `cdecoder` and `sdecoder`. Install those executables separately using the upstream codec installer. Read that installer and review the ETSI terms before running it. Its documentation warns against redistributing the reference codec source or precompiled binaries without confirming the licensing position.

The example configuration expects `/tetra/bin/cdecoder` and `/tetra/bin/sdecoder`.

## Build helper

`scripts/build-upstreams.sh` installs Debian development dependencies, checks out the RTL frontend, decoder and Telive into `/opt/tetra-pi/upstream`, builds the binaries and records commit hashes in `UPSTREAM-VERSIONS.txt`. Upstream source remains outside this repository.

## Licensing and stability

Third-party components retain their own licenses. The RTL frontend states GPL-3.0-or-later; Telive states GPLv3. Review the osmo-tetra fork and inherited notices before redistribution. The ETSI speech codec is not bundled or redistributed here.

The decoder fork describes itself as work in progress and warns about crashes with real-world traffic. Treat stability as unproven until soak testing succeeds. Telive's upstream live-playback selection skips calls marked as encrypted; Tetra-pi does not configure `TETRA_KEYS` or provide key recovery/decryption controls. Only receive and relay communications the operator is authorized to receive.
