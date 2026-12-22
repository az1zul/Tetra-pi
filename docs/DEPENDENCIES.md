# Dependencies and upstream evaluation

| Component | Upstream | Role | Status |
|---|---|---|---|
| Telive | https://github.com/sq5bpf/telive-2 | Signalling, call handling, recording integration | Candidate; test on target |
| osmo-tetra fork | https://github.com/sq5bpf/osmo-tetra-sq5bpf-2 | TETRA decoder | Experimental candidate |
| tetra-rtlsdr | https://github.com/alphafox02/tetra-rtlsdr | RTL-SDR demodulator | Evaluate; license confirmation required |
| GNU Radio | https://www.gnuradio.org/ | Headless receiver fallback | Candidate |
| ALSA | https://www.alsa-project.org/ | Local audio output | Platform audio layer |
| Icecast | https://icecast.org/ | Network audio | Target 2.4+ |

## Validation gates
- Confirm ARM64 and Debian 13 package compatibility.
- Build each dependency from a clean checkout.
- Test RTL-SDR detection and sustained sample streaming.
- Validate decoder output with lawful test traffic.
- Confirm audio sample rate, bit depth, signedness, endianness, and channel count.
- Test Icecast authentication and reconnect behavior.

## Licensing
Record license and pinned revision for every dependency. Keep third-party components separately installed unless redistribution is clearly permitted. Preserve license notices. Do not vendor tetra-rtlsdr until its license is confirmed.

## Caveats
The Telive and osmo-tetra projects describe parts of the stack as experimental. Reliability must be established by testing, not assumed.
