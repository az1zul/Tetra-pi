# Audio pipeline

## Current implementation

Telive passes ACELP frames to a program named `tplay` through stdin. Tetra-pi installs a replacement `tplay` entry point that:

1. Feeds ACELP bytes to upstream `cdecoder` and `sdecoder`.
2. Treats the resulting stream as signed 16-bit little-endian PCM.
3. Fans PCM out through bounded queues to independent output workers.
4. Plays locally through ALSA (`aplay`) when enabled.
5. Optionally encodes MP3 with FFmpeg and sends it to Icecast using libshout's HTTP source protocol.

The bridge does not put Icecast credentials in command-line arguments. The source password is read from an environment variable loaded by systemd from `/etc/tetra-pi/icecast.env`.

## Format assumptions

Telive's playback script invokes `cdecoder` followed by `sdecoder`, then `aplay -fS16_LE`. Its recording/encoding workflow uses SoX with `-r 8k -e signed -b 16` on the speech decoder output. The current implementation therefore accepts only 8 kHz mono PCM; it rejects other sample rates/channel counts rather than silently misplaying audio.

This is based on upstream scripts and still needs verification with the actual built codec on the target Pi.

## Example configuration

```toml
[audio]
enabled = true
sample_rate = 8000
channels = 1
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

## Legal and call-selection behaviour

Telive's upstream live-playback selection skips calls marked as encrypted. Tetra-pi does not configure decryption keys or key-recovery mechanisms. Only clear audio that the operator is authorized to receive should be monitored or relayed.
