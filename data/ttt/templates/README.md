# TTT interchange templates

These files are intentionally empty or contain only the documented idle
sentinel. They have the same filenames and field order expected by TETRA Trunk
Tracker, but contain no operator-specific radio IDs, talkgroups, or network
configuration.

The public country-code lookup is stored separately at
`data/ttt/TETRA_mcc.txt`.

| File | Format |
|---|---|
| `TETRA_GSSI.txt` | `GSSI;MCC;MNC;Label;Priority;Lockout skip state` |
| `TETRA_SSI.txt` | `ISSI;GSSI;MCC;MNC;Label;Last seen date/time` |
| `TETRA_rec_gssi.txt` | One GSSI per line |
| `TETRA_nowplaying.txt` | `NO CALL`, group-call or private-call line |
| `TETRA_mnc.txt` | `MCC;MNC;Label` |
| `TETRA_la.txt` | `MCC;MNC;LA;FREQ[Hz];Label` |
| `TETRA_sds_unknown_protocol.txt` | `MCC;MNC;protocolID;binary_parameters` |
| `TETRA_status_codes.txt` | `MCC;MNC;status_code;message` |

Copy only the files needed by the local TTT installation. Populate the
operator-specific files locally; do not commit populated files. TTT rewrites
GSSI and SSI records on exit, so stop TTT before replacing them with an export
from Tetra-pi. The dashboard importer validates the exact documented fields
and merges records into its local SQLite database.
