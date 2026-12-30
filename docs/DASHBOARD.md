# Dashboard

## Runtime model

The dashboard is an optional FastAPI application, separate from the receiver
supervisor and Telive event collector.

- Routes: src/tetra_pi/dashboard_app.py
- Browser assets: src/tetra_pi/dashboard_static/
- systemd unit: systemd/tetra-pi-dashboard.service
- Listen address: 0.0.0.0:8766
- Runtime account: tetra-pi
- Environment file: /etc/tetra-pi/dashboard.env
- Production virtual environment: /opt/tetra-pi/venv

Install optional dependencies in the dashboard environment:

    pip install '.[dashboard]'

The event collector runs independently and writes to the same SQLite database.
Dashboard startup initializes the database and seeds MCC reference data from
the configured MCC file only when that table is empty.

## Browser sections

| Tab | Main function |
|---|---|
| Overview | Service/process probes, receiver synchronization, network context, identity counts and recording storage summary |
| Waterfall | Live spectrum stream and receiver waterfall controls |
| Calls | Recent call lifecycle records and four traffic-timeslot cards |
| Groups | GSSI metadata, discovery timestamps, aliases, priority, lockout metadata and REC selection |
| Users | Radio/ISSI identity metadata |
| Statistics | Counters derived from stored dashboard records |
| Recordings | MP3 playback, age-based selection, ZIP download, join and deletion |

Overview probes fixed service names tetra-pi.service, tetra-pi-events.service
and icecast25.service, plus selected processes. The Icecast indicator is
specifically tied to icecast25.service and is not a generic Icecast discovery.

Receiver lock state is derived from filtered synchronization events, not RSSI
and not merely from a running process. LOCKED means the latest verified sync is
no older than 15 seconds; STALE means it is older; NO LOCK follows a lost-sync
event; UNKNOWN means no usable sync event is available. The sync reader uses
a bounded tail of up to 64 KiB per log file.

The Calls view and four-slot snapshot are derived from stored call lifecycle
rows. They are not independent RF measurements. The collector currently has
no age-based stale-call expiry; see DATABASE.md.

The Waterfall view proxies the receiver's loopback API and Server-Sent Events
stream. Runtime changes to waterfall enablement, frequency, gain and PPM
require LAN Admin access. Frequency retuning is rejected in multi-channel mode.
Turning the waterfall display OFF does not stop the decoder or audio pipeline.

The Recordings tab supports MP3 playback, GSSI/ISSI search, date/size sorting,
a Reset button that clears search and restores newest-first Time sorting, stars,
comments up to 500 characters, age-based selection, ZIP download, joining and
deletion. Starred recordings can be selected and downloaded, but
**Delete selected** preserves them and reports how many were kept. Age selection
selects completed recordings; it does not delete them. Joining is limited to 10
files and requires FFmpeg.
Playback, download and joining require login. Metadata changes and deletion
require LAN Admin. Recording paths are resolved and checked to remain under the
configured recordings directory; playback/download/join accept MP3 files only.
The API list limit is 5,000 rows.

The Recordings tab attaches each audio source only when Play is clicked, so
opening the tab does not create hundreds of concurrent media preload requests.

## Authentication and roles

The dashboard requires these environment variables:

- TETRA_PI_DASHBOARD_PASSWORD: login password.
- TETRA_PI_DASHBOARD_SECRET: HMAC signing secret for session cookies.

A session cookie expires after 12 hours. It is HTTP-only and uses SameSite
Strict. Secure-cookie behaviour is controlled by
TETRA_PI_DASHBOARD_COOKIE_SECURE; the default auto mode enables Secure when
the request is HTTPS or the trusted forwarded protocol is HTTPS.

Role detection is based on the effective client IP:

- LAN Admin: authenticated private, non-loopback address.
- Remote Read Only: authenticated public or loopback address.

Write operations require login and LAN Admin. These include group/user edits,
REC changes, TTT validation/import/export, waterfall controls and recording
deletion. Remote Read Only can inspect dashboard data and play, download or
join recordings, but cannot change settings or delete recordings.

## Reverse proxy

The production Uvicorn command enables proxy headers but trusts them only from
127.0.0.1. A loopback-origin connection is deliberately classified as Remote
Read Only.

For a Cloudflare Tunnel running on the Pi, configure the origin to
127.0.0.1:8766. Do not point the tunnel origin at the Pi's private LAN address:
the application classifies private non-loopback addresses as LAN Admin.
Cloudflare Access does not replace the dashboard password login.

Do not expose the dashboard directly to the public Internet without a
correctly configured trusted proxy and access policy.

## Runtime paths

The application supports these environment overrides:

| Variable | Default |
|---|---|
| TETRA_PI_DATA_DIR | /var/lib/tetra-pi |
| TETRA_PI_DASHBOARD_DB | <data-dir>/dashboard.sqlite3 |
| TETRA_PI_RECORDINGS_DIR | <data-dir>/recordings |
| TETRA_PI_RECEIVER_SYNC_LOG | <data-dir>/receiver-sync.log |
| TETRA_PI_WATERFALL_URL | http://127.0.0.1:8765 |
| TETRA_PI_MCC_FILE | application-root data/ttt/TETRA_mcc.txt |

Keep dashboard.env, passwords, signing secrets and private TTT datasets out of
Git. Back them up separately from the repository.

## Test coverage

The current test tree does not contain a dedicated dashboard API/authentication
test module. CI success does not establish browser behaviour, reverse-proxy
role classification or production deployment security. Validate LAN and
tunnel access paths on the Pi after changing proxy or authentication settings.
