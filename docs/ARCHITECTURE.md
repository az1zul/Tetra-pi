# Architecture

## Principles

- Headless-first; no graphical desktop required.
- systemd manages lifecycle, restart policy and shutdown.
- Receiver, Telive signalling, audio conversion and output sinks remain separate.
- Expose status and useful logs through the CLI and journald.
- Keep third-party tools external and record their checked-out revisions.

## Data flow

```text
RTL-SDR
  -> tetra-rtlsdr demodulator
  -> unpacked TETRA bitstream
  -> tetra-rx decoder
  -> UDP to Telive listener
  -> Telive call/signalling handling
  -> ACELP TRA frames to tplay stdin
       -> single mode: one cdecoder -> sdecoder
       -> stereo2 mode: up to two independent decoder pairs by usage ID
  -> S16_LE PCM (8 kHz mono per decoder)
       -> single mode: mono output
       -> stereo2 mode: Left/Right interleaving to 8 kHz stereo
  -> independent output workers
       -> ALSA speaker
       -> FFmpeg MP3 encoder -> libshout HTTP source -> Icecast
```

## Startup ordering

The sample configuration lists the Telive pseudo-terminal pipeline before the receiver pipeline. The supervisor launches Telive's upstream `rxx` script inside a 203x60 pseudo-terminal and waits for its configured UDP port to be bound before it starts the RTL-SDR pipeline. A dependent pipeline is rejected by config validation if the required pipeline is disabled or listed after it.

## Receiver and decoder

- RTL frontend: https://github.com/alphafox02/tetra-rtlsdr
- Decoder: https://github.com/sq5bpf/osmo-tetra-sq5bpf-2
- GNU Radio 3.10 headless flowgraphs from https://github.com/sq5bpf/telive-2 remain a fallback if the C frontend is unsuitable on the target Pi.
- The current helper builds the C frontend and decoder as external tools and records their source revisions.

## RF Waterfall and shared-tuner controls

The optional dashboard Waterfall is generated inside `tetra-rtlsdr` from the
same pre-demodulation complex IQ blocks that feed the TETRA decoder. It does not
open a second RTL-SDR device or copy the IQ stream into a Python FFT worker.
The web waterfall is a separate branch of the receiver graph.

The Tetra-pi upstream patch changes the FFT to 512 bins, limits updates to
approximately five frames per second at the default 1.8 MS/s capture rate, and
starts with the FFT branch disabled. The dashboard proxies the embedded
receiver API through FastAPI; the embedded HTTP server is bound to loopback and
is not exposed directly to the LAN. The dashboard requires a valid session to
view the waterfall and LAN-admin access to toggle FFT, retune frequency, adjust
gain or change PPM.

Disabling the waterfall skips periodogram/FFT work and stops the browser SSE
stream while leaving the SDR capture, TETRA demodulator, decoder, audio and
Icecast paths running. The small fixed FFT state remains allocated by the
receiver. Frequency and PPM settings apply to the shared tuner and therefore
also affect the decoder; tuning may cause temporary loss of synchronization or
audio while the receiver reacquires the signal. Frequency retuning is blocked
in multi-channel mode.

`scripts/build-upstreams.sh` reverses any previous Tetra-pi waterfall patch,
updates upstream sources, reapplies the current patch and rebuilds
`tetra-rtlsdr`. Rebuild the upstream binary after changing the patch; copying
only the dashboard files does not add runtime FFT or PPM support to an existing
receiver binary.

## TETRA timeslot metadata and Overview

The decoder's `tetra_tdma_time.tn` carries the protocol timeslot number in the
range 1–4. The GSMTAP helper stores the current timeslot in
`tetra_mac_state.tsn` as a zero-based value; the Tetra-pi upstream patch adds
one and exports `TN:1..4` on generic CMCE and decoded call-setup, connection,
transmit-grant and release TETMON events. Telive preserves this metadata in its
signalling log, and the dashboard collector stores it in the Calls
`timeslot` column.

The Overview `/api/slots` endpoint builds four slot cards from the newest
setup/connected/active Calls. Group labels and radio aliases are resolved only
through the imported TTT GSSI/SSI tables. When a group cannot be identified,
the UI retains endpoint IDs rather than inventing a caller/callee assignment.
The usage index (`IDX`) is never treated as a timeslot.

`scripts/build-upstreams.sh` reverses the Tetra-pi timeslot metadata patch before
updating osmo-tetra sources, then applies it after the upstream checkout and
before compiling `tetra-rx`. A receiver rebuild is therefore required before
the four Overview cards can receive live TS1–TS4 information.

## Telive and speech codec

Telive runs inside a managed pseudo-terminal because its upstream interface is ncurses-based. Tetra-pi installs a `tplay` replacement that receives ACELP bytes on stdin and invokes the upstream `cdecoder` / `sdecoder` binaries. The speech codec is installed separately by the operator; it is not bundled here.

## Audio and Icecast

The bridge assumes that each `sdecoder` produces signed 16-bit little-endian PCM at 8 kHz mono, following the upstream Telive playback/recording workflow. In stereo2 mode, two independent decoder outputs are assigned to Left and Right and interleaved. This must still be confirmed using the actual codec binaries on the Pi.

Local ALSA and network Icecast output use separate bounded queues and worker threads. FFmpeg encodes MP3, and libshout handles the HTTP source connection. Icecast credentials come from a restricted systemd environment file, never from command-line arguments. A failed Icecast connection is retried without blocking the local speaker worker.

## Open technical gates

- Confirm the codec output format and timing on the Pi.
- Test ALSA device selection and service-account permissions.
- Test Icecast 2.4+ authentication, playback and reconnect behaviour.
- Run long-duration receive/decoder soak tests; the upstream decoder is experimental.
