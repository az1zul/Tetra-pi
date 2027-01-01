# Database and event ingestion

## Storage model

Tetra-pi uses SQLite internally. The default database is:

    /var/lib/tetra-pi/dashboard.sqlite3

The path can be overridden with TETRA_PI_DASHBOARD_DB. The dashboard, Telive
event collector and raw-recording worker must use the same database path.

SQLite stores identity metadata, call lifecycle rows, network context,
recording metadata and collector checkpoints. It does not store every decoded
TETRA frame or raw ACELP payload. Raw ACELP archives and MP3 files are stored
separately under the data directory.

## Tables

| Table | Purpose |
|---|---|
| groups | GSSI + MCC + MNC identities, alias, priority, lockout, first_seen and last_seen |
| radio_users | Radio/ISSI identities and group/network mapping |
| recording_groups | REC allowlist keyed by GSSI only |
| mcc_reference | MCC names/reference data |
| status_code_reference | TTT status-code reference data |
| unknown_sds_protocol_reference | TTT unknown-SDS-protocol reference data |
| calls | Call lifecycle and decoded identity/network metadata; unique on source_call_id + started_at |
| telive_network_context | Singleton network context: MCC, MNC, DLF, ULF and encryption option |
| recordings | MP3 archive metadata, file path, star flag and comment; nullable call_id references calls.id |
| telive_collector_state | Telive log inode and byte offset for incremental resume |
| telive_recent_releases | Short-lived deduplication keys for repeated D-RELEASE events |

The calls table also contains receiver_id, usage_id, address_type, raw_ssi_1/2,
timeslot, gssi, from_issi, to_issi, mcc, mnc, main_carrier, started_at,
ended_at, priority, encrypted and state fields. The REC table is keyed by GSSI
alone, not MCC/MNC.

## Schema initialization and migrations

dashboard_db.initialize_database() creates known tables and indexes if absent.
It checks for selected older columns and adds missing columns with additive
ALTER TABLE ADD COLUMN statements. The event collector separately ensures its
checkpoint, network-context and release-deduplication tables exist.

There is no general migration framework or schema-version table in the current
implementation. Do not drop/recreate the database to apply an application
update.

Before changing a schema:

1. Back up SQLite with services stopped or use a SQLite-consistent backup method.
2. Add an explicit, repeatable migration for existing installations.
3. Preserve existing user, call and recording rows.
4. Add regression tests for a fresh database and an older database.
5. Verify the migration against a copy of production data before deployment.

The dashboard seeds mcc_reference from the configured MCC file only when the
table is empty. Changing the file does not automatically replace a populated
reference table.

## Telive event ingestion

tetra-pi-events.service runs TeliveLogCollector independently of the dashboard.
The default Telive log is /var/lib/tetra-pi/telive.log and the default database
is /var/lib/tetra-pi/dashboard.sqlite3. Polling defaults to one second and can
be changed with TETRA_PI_EVENT_POLL_SECONDS (minimum 0.25 seconds).

The collector waits for complete newline-terminated records, resumes from its
saved byte offset when the log inode is unchanged, and starts from offset zero
when the file is replaced/rotated or truncated below the saved offset. It
processes network context and call lifecycle events only, not raw decoded
frames. Repeated D-RELEASE records are deduplicated; keys older than two
minutes are pruned.

## Call keys and states

The collector prioritizes a receiver-local key made from RX + IDX when both
are available; otherwise it uses a positive CID when possible. D-RELEASE
commonly carries IDX 000 and may have no CID, so it cannot always be joined
directly to one call key. The fallback release matcher uses receiver, SSI,
available network context and a start-time look-back window of up to 120 seconds.

| Telive event | Stored state |
|---|---|
| D-SETUP / DSETUPDEC | setup |
| D-CONNECT / DCONNECTDEC | connected |
| D-TX GRANTED / D-TX CEASED | active |
| D-RELEASE | released |

D-TX CEASED is currently mapped to active; it is not treated as a release.
A matching D-RELEASE normally changes the call state to released.

D-SETUP and D-CONNECT commonly appear on the control channel and may carry
TN 1; that does not identify the allocated traffic slot. The collector attaches
the traffic slot from D-TX GRANTED/CEASED using TN 1–4, receiver ID and a
matching active call identity. D-RELEASE can also supply a valid timeslot
while closing the call.

### Known timeslot lifecycle limitation

The current implementation has no age-based expiration for active call rows.
The four-slot dashboard snapshot selects the newest stored call per slot in
setup, connected or active state, with no independent stale-age cutoff.

If a D-RELEASE is missing, cannot be correlated, or is lost after an
unrecoverable log gap, an old call may continue to occupy a dashboard timeslot.
Treat this as a known lifecycle limitation, not proof of current RF activity.
A future fix should introduce a validated stale-call policy and regression
tests. Do not add an arbitrary timeout without considering long calls and
event timing.

## Group and radio identity behaviour

Only D-SETUP is used for automatic GSSI discovery. D-CONNECT commonly carries
an individual radio ISSI and must not be inserted as a talkgroup. A newly
discovered group receives first_seen and last_seen timestamps and is
automatically selected for REC on first discovery. Existing groups have
last_seen updated without overwriting operator-maintained alias, priority or
lockout settings.

The Users table is maintained through dashboard edits and TTT SSI imports.
The event collector does not automatically create radio_users rows from every
call event. radio_users stores TTT ISSI-to-GSSI/MCC/MNC mappings, while the
alias is synchronized globally by ISSI across every mapping row. Initialization
repairs older conflicting aliases deterministically without changing the schema;
call and recording alias lookup uses ISSI alone.

## Recording metadata and files

The raw recorder writes completed MP3 metadata to recordings and stores the
file under the recordings directory. Raw sources are stored separately under
raw-recordings and are not rows in the recordings table. Each recording row
also stores starred (0/1) and comment (TEXT, dashboard limit 500 characters).
Migration adds these columns without rewriting existing recording rows.

The current worker inserts new recording rows with call_id set to NULL. The
dashboard makes a best-effort association to a call using GSSI and a matching
start timestamp to the second. That association may be absent when timestamps
do not match; do not assume every recording has a foreign-key link to a call.

The application does not impose automatic retention on call rows, raw archives
or MP3 recordings. Monitor disk use and define an operator-controlled
retention and backup policy.

## TTT import/export semantics

The dashboard validates selected TTT inputs before writing and applies a
multi-file import in one database transaction. See GROUPS.md for file formats.

- GSSI and SSI imports upsert matching records. Existing rows absent from the
  files are not globally deleted.
- A supplied REC GSSI file replaces the current recording_groups set.
- Supplied MCC, status-code and unknown-protocol files replace their respective
  reference tables.
- Files omitted from an import request are left unchanged.

Importing REC GSSI is a full allowlist replacement, not an additive merge.
Export the current REC list before importing if existing selections must be
preserved.

## Database compaction utility

tetra_pi.db_maintenance can rebuild a database using an allowlist of current
tables. It preserves groups, radio users, REC selections, reference data, calls,
recording metadata and collector state, while removing legacy raw-frame/event
tables listed by the utility. It runs PRAGMA quick_check before replacing the
live file.

It is not an automatic retention scheduler. The utility creates a temporary
pre-compaction backup but removes that backup after successful replacement.
Make a separate backup before running:

    PYTHONPATH=src python -m tetra_pi.db_maintenance --database /path/to/dashboard.sqlite3

Run it with the correct project Python path and database. Do not run database
maintenance while deployment or schema migration is in progress.
