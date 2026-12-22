# Architecture

## Principles
- Headless-first; no graphical desktop required.
- systemd manages lifecycle, restart policy, and shutdown.
- Receiver, decoder, signalling, audio, and management remain separate.
- Expose status and useful logs.
- Validate actual decoder output before fixing interfaces.

## Data flow
```text
RTL-SDR
  -> receiver / demodulator
  -> TETRA bitstream
  -> tetra-rx decoder
  -> signalling / call handling (Telive)
  -> decoded voice audio (format to be verified)
  -> audio fan-out
       -> ALSA speaker
       -> encoder / Icecast source client -> Icecast
```

## Receiver choices

### tetra-rtlsdr
https://github.com/alphafox02/tetra-rtlsdr

Evaluate as a lightweight C frontend for RTL-SDR. Its license was not established in the initial review; treat it as an external optional dependency only. Do not vendor its source until licensing is confirmed.

### GNU Radio fallback
Use the GNU Radio 3.10 headless flowgraphs in https://github.com/sq5bpf/telive-2 as the documented fallback, subject to ARM64 build and runtime testing.

## Decoder and Telive
- Decoder candidate: https://github.com/sq5bpf/osmo-tetra-sq5bpf-2
- Telive candidate: https://github.com/sq5bpf/telive-2
- Confirm process interfaces, UDP ports, output paths, and runtime dependencies on the target Pi.
- Do not use Telive's terminal UI as the service supervisor.

## Open decisions
- Exact decoded PCM format and framing.
- Audio fan-out mechanism.
- Whether recording is opt-in.
- Preferred receiver frontend after ARM64 stability tests.
