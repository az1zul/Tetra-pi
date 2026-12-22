# Audio pipeline

## Requirement
One decoded voice stream should feed:
1. A local Raspberry Pi audio device via ALSA.
2. An optional Icecast 2.4+ mount.

Each output must be independently switchable.

## Proposed flow
```text
voice decoder
  -> PCM validation / normalization
  -> audio fan-out
       -> ALSA
       -> encoder + Icecast source client
```

## Format is not finalized
Telive scripts indicate signed 16-bit little-endian PCM in parts of the playback workflow, and an 8 kHz SoX conversion path in recording. This does not prove that all decoder output is raw S16_LE at 8 kHz.

Inspect actual output and verify:
- Raw PCM or framed/container output.
- Sample rate and bit depth.
- Signedness and endianness.
- Mono/stereo channel count.
- Call boundaries, silence, and discontinuity handling.

## Design requirements
- Icecast outage must not stop local playback.
- Local audio device failure must not stop Icecast output.
- Reconnect Icecast automatically.
- Avoid duplicate encoding and unnecessary resampling.
- Keep credentials out of logs and example configs.

Validate against the user's Icecast 2.5.0 installation before declaring compatibility.
