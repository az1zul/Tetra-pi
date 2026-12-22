# Dependencies and upstream evaluation

| Component | Upstream | Role | Status |
|---|---|---|---|
| Telive | https://github.com/sq5bpf/telive-2 | Signalling, call handling, audio/recording scripts | Candidate; test on target |
| osmo-tetra fork | https://github.com/sq5bpf/osmo-tetra-sq5bpf-2 | TETRA MAC/PHY decoder (`tetra-rx`) | Experimental candidate |
| tetra-rtlsdr | https://github.com/alphafox02/tetra-rtlsdr | RTL-SDR DQPSK demodulator | GPL-3.0-or-later stated in upstream README; external dependency |
| GNU Radio | https://www.gnuradio.org/ | Alternative headless receiver flowgraph runtime | Fallback candidate |
| ALSA | https://www.alsa-project.org/ | Local audio output | Future audio sink |
| Icecast | https://icecast.org/ | Network audio distribution | Target compatibility: 2.4+ |

## Current receive pipeline

The documented single-channel pipeline is:

```sh
tetra-rtlsdr -f FREQUENCY_HZ -g GAIN | tetra-rx -r -s /dev/stdin
```

The exact frequency and gain are configuration values, not defaults. The example TOML is disabled until the operator supplies an authorized frequency. `tetra-rx` expects an unpacked bitstream (one bit per byte) from its input.

## Validation gates

- Confirm ARM64 and Debian 13 package compatibility.
- Build each dependency from a clean checkout.
- Test RTL-SDR detection and sustained sample streaming.
- Validate decoder output with lawful test traffic.
- Confirm audio sample rate, bit depth, signedness, endianness, and channel count.
- Test Icecast source authentication and reconnect behavior.

## Licensing and stability

Third-party components are executed as external dependencies; their source is not copied into this repository. Record the license and pinned revision used on each target installation. The `tetra-rtlsdr` upstream README states GPL-3.0-or-later. Telive states GPLv3. The osmo-tetra fork includes substantial upstream-derived code; review its repository and original copyright/license notices before redistribution.

The osmo-tetra fork explicitly describes itself as work in progress and warns about crashes with real-world traffic. Treat receiver stability as unproven until soak testing succeeds.
