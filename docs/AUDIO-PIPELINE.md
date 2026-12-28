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

Telive's playback script invokes `cdecoder` followed by `sdecoder`, then `aplay -fS16_LE`. Its recording/encoding workflow uses SoX with `-r 8k -e signed -b 16` on the speech decoder output. Each decoder therefore produces 8 kHz mono S16_LE PCM. In `single` mode the stream has one channel; in `stereo2` mode two decoded usages are interleaved as Left and Right stereo frames. Other sample rates are rejected.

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
gain_db = 6.0
ffmpeg_path = "ffmpeg"
reconnect_seconds = 5
```

To enable Icecast, set `enabled = true` and put the source password in `/etc/tetra-pi/icecast.env`:

```sh
sudo nano /etc/tetra-pi/icecast.env
sudo chmod 0640 /etc/tetra-pi/icecast.env
sudo chown root:tetra-pi /etc/tetra-pi/icecast.env
```

`gain_db` raises or lowers only the Icecast encoder input. Local ALSA output is
not changed. Values from `-24` to `24` dB are accepted; the default is `+6 dB`.
A peak limiter at approximately `-1 dBFS` follows the gain stage so loud TETRA
bursts do not clip. Change the value and restart `tetra-pi.service` to apply it.

## Failure isolation

- Local speaker and Icecast each have their own bounded queue and worker.
- If an output falls behind, the oldest queued chunks are dropped rather than blocking decoder input.
- Icecast reconnect attempts run independently; an Icecast outage should not stop local ALSA playback.
- The bridge's FFmpeg/libshout integration has both a local HTTP mock-server smoke test and production validation on the Raspberry Pi host.

## Legal and call-selection behaviour

Telive's upstream live-playback selection skips calls marked as encrypted. Tetra-pi does not configure decryption keys or key-recovery mechanisms. Only clear audio that the operator is authorized to receive should be monitored or relayed.
