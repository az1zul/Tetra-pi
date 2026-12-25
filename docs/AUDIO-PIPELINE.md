# Audio pipeline

## Current implementation

Telive passes ACELP frames to a program named `tplay` through stdin. Tetra-pi installs a replacement `tplay` entry point that:

1. Feeds ACELP bytes to upstream `cdecoder` and `sdecoder`.
2. Treats the resulting stream as signed 16-bit little-endian PCM.
3. Fans PCM out through bounded queues to independent output workers.
4. Plays locally through ALSA (`aplay`) when enabled.
5. Optionally encodes MP3 with FFmpeg and sends it to Icecast using libshout's HTTP source protocol.

The bridge does not put Icecast credentials in command-line arguments. The source password is read from an environment variable loaded by systemd from `/etc/tetra-pi/icecast.env`.

When Icecast is enabled, its encoder input worker writes a 20 ms frame of digital silence whenever the Icecast PCM queue is empty. This starts the FFmpeg encoder and opens the Icecast source mount as the Tetra-pi service starts, even before the first decoded call. Silence is injected only into the Icecast sink; it is not sent to the local ALSA speaker. Real decoded PCM is forwarded through the same queue as soon as it arrives. On service shutdown, the keep-alive loop stops and the encoder is closed cleanly.

## Single and stereo2 playback modes

The default `single` mode preserves upstream Telive's original selection behaviour: Telive selects one active usage identifier and sends its ACELP frames to one decoder pair.

The optional `stereo2` mode removes that single-`curplayingidx` playback bottleneck:

1. Telive forwards each eligible, unencrypted `TRA` frame in a `TPA1` record containing its usage ID and 1380-byte payload.
2. Tetra-pi allocates an independent `cdecoder` + `sdecoder` process pair to each of at most two active usage IDs.
3. The first usage is routed to Left; the second is routed to Right.
4. The two 8 kHz mono S16_LE decoder outputs are interleaved into 8 kHz stereo PCM for ALSA and, when enabled, Icecast.
5. A decoder slot is released after no frame for that usage has arrived for `stream_idle_timeout_seconds` (default 8 seconds). A third simultaneous usage is not played until one of the two slots becomes free.

This is dual-usage playback on one received RF carrier. It does not scan RF frequencies and does not combine more than two calls. Each codec remains mono; stereo is created by routing each independent decoded call to a separate speaker channel.

## Format assumptions

Each upstream speech decoder produces signed 16-bit little-endian PCM at 8 kHz mono. Stereo2 interleaves two such streams into 8 kHz, two-channel S16_LE PCM. The actual codec binaries still need validation on the target Pi.

## Example configuration

```toml
[audio]
enabled = true
mode = "stereo2"
sample_rate = 8000
channels = 2
stream_idle_timeout_seconds = 8
local_enabled = true
alsa_device = "default"
cdecoder_path = "/tetra/bin/cdecoder"
sdecoder_path = "/tetra/bin/sdecoder"
queue_chunks = 24

[icecast]
enabled = false
tls = false
host = "127.0.0.1"
port = 18080
mount = "/tetra.mp3"
username = "source"
password_env = "TETRA_PI_ICECAST_PASSWORD"
bitrate_kbps = 24
ffmpeg_path = "ffmpeg"
reconnect_seconds = 5
```

To enable Icecast, set `enabled = true` and put the source password in `/etc/tetra-pi/icecast.env`:

```sh
sudo nano /etc/tetra-pi/icecast.env
sudo chmod 0640 /etc/tetra-pi/icecast.env
sudo chown root:tetra-pi /etc/tetra-pi/icecast.env
```

## Failure isolation

- Local speaker and Icecast each have their own bounded queue and worker.
- If an output falls behind, the oldest queued chunks are dropped rather than blocking decoder input.
- Icecast reconnect attempts run independently; an Icecast outage should not stop local ALSA playback.
- The bridge's FFmpeg/libshout integration has a local HTTP mock-server smoke test; it has not yet been tested against the actual Icecast service or Pi audio hardware.

## Automatic group-call recording

The dashboard REC checkbox is a group selection list stored in SQLite. Tetra-pi
publishes that list atomically as `TETRA_rec_gssi.txt`; the patched Telive
process refreshes it while running. The Telive raw-TRA writer checks the three
SSI identities associated with each usage and records only when one matches a
selected GSSI. Its existing clear-TRA gate remains in force: encrypted TRA is
not written and no decryption keys or recovery mechanisms are configured.

Raw traffic is written to the Telive input directory as `.tmp` files. Telive
finalises them after the configured idle fallback (180 seconds by default), or
when a new call identifier / selected group reuses a usage. The fallback is an
inactivity threshold, not a maximum call length: each valid TRA frame refreshes
the timestamp, so a continuing transmission is never cut just because it
passes three minutes. A restart recovery pass converts non-empty old `.tmp`
files to completed raw `.out` files when their metadata still matches a
selected GSSI.

The dashboard service runs an independent recording worker. It converts each
completed ACELP `.out` file with the same `cdecoder` and `sdecoder` binaries,
then encodes 8 kHz mono S16_LE PCM to MP3 with FFmpeg. Recording does not share
the single/stereo2 playback selection or its two-usage limit. The MP3 and its
metadata are stored in `/var/lib/tetra-pi/recordings` and the SQLite
`recordings` table. A source `.out` file is deleted only after successful
decode, encode and database insertion; failed files remain for diagnosis.

The call end reason is recorded as `d-release` only when the signalling
collector has an unambiguous matching release. Otherwise the archive records
`uncertain-timeout`; this is intentional because CRC loss can hide release
signalling. D-TX CEASED is treated as a talkspurt end and never closes the
logical recording on its own.

## Legal and call-selection behaviour

Telive's upstream live-playback selection skips calls marked as encrypted. Tetra-pi does not configure decryption keys or key-recovery mechanisms. Only clear audio that the operator is authorized to receive should be monitored or relayed.
