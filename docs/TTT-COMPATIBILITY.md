# TETRA Trunk Tracker compatibility

Tetra-pi uses the TTT text-file formats as an interchange format for network
labels, GSSI groups, ISSI radio identities, and the selected recording groups.

The operator's uploaded sample files are used as development references only.
They are **not** copied into this repository. The sole supplied reference data
file committed here is `data/ttt/TETRA_mcc.txt`, a country-code/name lookup list.

## Supported TTT files

| Filename | TTT format | Tetra-pi use |
|---|---|---|
| `TETRA_GSSI.txt` | `GSSI;MCC;MNC;Label;Priority;Lockout skip state` | Group labels, priority and skip state |
| `TETRA_SSI.txt` | `ISSI;GSSI;MCC;MNC;Label;Last seen date/time` | Radio ID labels and last-seen metadata |
| `TETRA_mcc.txt` | `MCC;Label` | Country lookup |
| `TETRA_rec_gssi.txt` | One GSSI per line | Selected talkgroups for call recording |
| `TETRA_nowplaying.txt` | `NO CALL`, group-call or private-call status | Read-only current-call indicator |
| `TETRA_status_codes.txt` | `MCC;MNC;status_code;message` | Status-code descriptions |
| `TETRA_sds_unknown_protocol.txt` | `MCC;MNC;protocolID;binary_parameters` | Optional SDS protocol conversion metadata |

The Python helpers in `tetra_pi.ttt_compat` parse and export the documented
formats. They validate column counts, numeric identifiers, priorities, boolean
fields, and TTT label restrictions. Repeated MCC values are preserved rather
than silently collapsed; the supplied list contains a repeated code.

## Import/export safety

TTT documentation warns that GSSI/SSI records can be written again when TTT
exits and advises against editing those files while TTT is running. Therefore:

1. Tetra-pi's SQLite database is the dashboard's working source of truth.
2. The dashboard provides a validation preview before import. It validates every
   selected file first, then applies the complete import in one SQLite
   transaction. If any selected file is invalid, no selected data is imported.
3. GSSI and SSI imports merge/update records; records absent from those files
   are retained. REC GSSI, MCC, status-code and unknown-SDS dictionaries replace
   their corresponding list only when that file is selected.
4. Export supports an individual text file or a ZIP containing all six managed
   files. Export is a download/backup and never overwrites the live TTT folder.
5. Stop TTT before manually replacing its GSSI/SSI/REC files with exported
   copies. TTT may rewrite its GSSI/SSI records on exit.
6. `TETRA_nowplaying.txt` is a runtime status file and remains read-only; it is
   parsed by a helper but is not imported into SQLite or included in exports.
   The parser accepts the documented `NO CALL`, group-call and private-call
   representations.

Never commit operator-specific `TETRA_GSSI.txt`, `TETRA_SSI.txt`,
`TETRA_rec_gssi.txt`, `TETRA_nowplaying.txt`, custom status-code files,
custom SDS protocol files, or network-specific MNC/LA files. These can reveal
private radio IDs, talkgroup plans, or network configuration. They are
explicitly ignored by `.gitignore`.

## Recording selection

The dashboard's REC switch is stored per GSSI and exported to
`TETRA_rec_gssi.txt` (one selected GSSI per line). The import panel can load
one file or any combination of the six managed files; the export selector
downloads an individual file, while Export All creates a ZIP backup. This file is a selection
list, not an audio format or a recording itself. Recorded call audio remains
managed by Tetra-pi and is stored separately as MP3.

The underlying Telive pipeline currently writes ACELP traffic by usage
identifier and associates signalling/SSI information with those usages. The
final per-GSSI recording gate must be verified against real clear-call
signalling on the Raspberry Pi before we claim recording parity with TTT.
Encrypted traffic is not decrypted or recorded by a new key-recovery feature.

## Sources and format notes

The TTT field definitions and behavior are based on the supplied
*TTT_Features_and_Usage.pdf*, especially pages 8, 22–24. That document states
that GSSI records include priority and lockout state, SSI records include
last-seen time, the recording selection file contains one GSSI per line, and
the now-playing file reports `NO CALL`, group calls or private calls.
