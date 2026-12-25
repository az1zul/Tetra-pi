"""TETRA Trunk Tracker (TTT) text-file compatibility helpers.

The user-provided TTT data files are private examples and are intentionally not
included in this repository. Only the general MCC country-code reference file
is distributed under data/ttt/TETRA_mcc.txt.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable


class TTTFormatError(ValueError):
    """Raised when a TTT text file does not match its documented format."""


@dataclass(frozen=True)
class GSSIRecord:
    gssi: str
    mcc: str
    mnc: str
    label: str
    priority: int
    lockout_skip: bool


@dataclass(frozen=True)
class SSIRecord:
    issi: str
    gssi: str
    mcc: str
    mnc: str
    label: str
    last_seen: str


@dataclass(frozen=True)
class MCCRecord:
    mcc: str
    label: str


@dataclass(frozen=True)
class StatusCodeRecord:
    mcc: str
    mnc: str
    status_code: str
    message: str


@dataclass(frozen=True)
class UnknownProtocolRecord:
    mcc: str
    mnc: str
    protocol_id: str
    binary_parameters: str


@dataclass(frozen=True)
class NowPlaying:
    state: str
    call_type: str | None = None
    gssi: str | None = None
    issi_a: str | None = None
    issi_b: str | None = None
    label: str | None = None
    priority_call: bool = False
    raw: str = "NO CALL"


_DIGITS = re.compile(r"^[0-9]+$")
_GROUP_NOW_PLAYING = re.compile(r"^GSSI:\s*([0-9]+)(?:\s+(.*))?$", re.IGNORECASE)
_PRIVATE_NOW_PLAYING = re.compile(
    r"^Private:\s*ISSI:\s*([0-9]+)\s*(?:-|–|—)\s*ISSI:\s*([0-9]+)\s*$",
    re.IGNORECASE,
)


def _rows(
    text: str,
    filename: str,
    field_count: int,
    *,
    comments: bool = False,
) -> Iterable[tuple[int, list[str]]]:
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        if not raw_line:
            continue
        if comments and raw_line.lstrip().startswith("#"):
            continue
        fields = raw_line.split(";")
        if len(fields) != field_count:
            raise TTTFormatError(
                f"{filename}:{line_number}: expected {field_count} semicolon-separated "
                f"fields, got {len(fields)}."
            )
        yield line_number, fields


def _require_digits(value: str, filename: str, line_number: int, field_name: str) -> None:
    if not _DIGITS.fullmatch(value):
        raise TTTFormatError(
            f"{filename}:{line_number}: {field_name} must contain decimal digits only."
        )


def _validate_label(label: str, filename: str, line_number: int) -> None:
    if ";" in label or "|" in label:
        raise TTTFormatError(
            f"{filename}:{line_number}: TTT labels cannot contain ';' or '|'."
        )
    if len(label) > 30:
        raise TTTFormatError(
            f"{filename}:{line_number}: TTT labels are limited to 30 characters."
        )


def parse_gssi(text: str) -> list[GSSIRecord]:
    """Parse TETRA_GSSI.txt: GSSI;MCC;MNC;Label;Priority;Lockout skip state."""
    records: list[GSSIRecord] = []
    seen: set[tuple[str, str, str]] = set()
    for line, fields in _rows(text, "TETRA_GSSI.txt", 6):
        gssi, mcc, mnc, label, priority_text, lockout_text = fields
        for value, name in ((gssi, "GSSI"), (mcc, "MCC"), (mnc, "MNC")):
            _require_digits(value, "TETRA_GSSI.txt", line, name)
        _validate_label(label, "TETRA_GSSI.txt", line)
        try:
            priority = int(priority_text, 10)
        except ValueError as exc:
            raise TTTFormatError(
                f"TETRA_GSSI.txt:{line}: Priority must be an integer."
            ) from exc
        if not 0 <= priority <= 9:
            raise TTTFormatError(
                f"TETRA_GSSI.txt:{line}: Priority must be between 0 and 9."
            )
        normalized_lockout = lockout_text.casefold()
        if normalized_lockout not in {"true", "false"}:
            raise TTTFormatError(
                f"TETRA_GSSI.txt:{line}: Lockout skip state must be True or False."
            )
        key = (gssi, mcc, mnc)
        if key in seen:
            raise TTTFormatError(
                f"TETRA_GSSI.txt:{line}: duplicate GSSI/MCC/MNC record {key}."
            )
        seen.add(key)
        records.append(
            GSSIRecord(gssi, mcc, mnc, label, priority, normalized_lockout == "true")
        )
    return records


def parse_ssi(text: str) -> list[SSIRecord]:
    """Parse TETRA_SSI.txt: ISSI;GSSI;MCC;MNC;Label;Last seen date/time."""
    records: list[SSIRecord] = []
    seen: set[tuple[str, str, str, str]] = set()
    for line, fields in _rows(text, "TETRA_SSI.txt", 6):
        issi, gssi, mcc, mnc, label, last_seen = fields
        for value, name in (
            (issi, "ISSI"),
            (gssi, "GSSI"),
            (mcc, "MCC"),
            (mnc, "MNC"),
        ):
            _require_digits(value, "TETRA_SSI.txt", line, name)
        _validate_label(label, "TETRA_SSI.txt", line)
        key = (issi, gssi, mcc, mnc)
        if key in seen:
            raise TTTFormatError(
                f"TETRA_SSI.txt:{line}: duplicate ISSI/GSSI/MCC/MNC record {key}."
            )
        seen.add(key)
        records.append(SSIRecord(issi, gssi, mcc, mnc, label, last_seen))
    return records


def parse_mcc(text: str) -> list[MCCRecord]:
    """Parse TETRA_mcc.txt while preserving repeated MCC codes as supplied."""
    records: list[MCCRecord] = []
    for line, fields in _rows(text, "TETRA_mcc.txt", 2):
        mcc, label = fields
        _require_digits(mcc, "TETRA_mcc.txt", line, "MCC")
        if not label:
            raise TTTFormatError(f"TETRA_mcc.txt:{line}: country label cannot be empty.")
        if "|" in label:
            raise TTTFormatError(
                f"TETRA_mcc.txt:{line}: TTT country labels cannot contain '|'."
            )
        records.append(MCCRecord(mcc, label))
    return records


def parse_rec_gssi(text: str) -> list[str]:
    """Parse TETRA_rec_gssi.txt; it contains exactly one GSSI per line."""
    selected: list[str] = []
    seen: set[str] = set()
    for line, fields in _rows(text, "TETRA_rec_gssi.txt", 1):
        gssi = fields[0]
        _require_digits(gssi, "TETRA_rec_gssi.txt", line, "GSSI")
        if gssi in seen:
            raise TTTFormatError(f"TETRA_rec_gssi.txt:{line}: duplicate GSSI {gssi}.")
        seen.add(gssi)
        selected.append(gssi)
    return selected


def parse_status_codes(text: str) -> list[StatusCodeRecord]:
    """Parse TETRA_status_codes.txt: MCC;MNC;status_code;message."""
    records: list[StatusCodeRecord] = []
    for line, fields in _rows(text, "TETRA_status_codes.txt", 4, comments=True):
        mcc, mnc, status_code, message = fields
        for value, name in (
            (mcc, "MCC"),
            (mnc, "MNC"),
            (status_code, "status_code"),
        ):
            _require_digits(value, "TETRA_status_codes.txt", line, name)
        if not message:
            raise TTTFormatError(
                f"TETRA_status_codes.txt:{line}: message cannot be empty."
            )
        records.append(StatusCodeRecord(mcc, mnc, status_code, message))
    return records


def parse_unknown_protocols(text: str) -> list[UnknownProtocolRecord]:
    """Parse TETRA_sds_unknown_protocol.txt, allowing its documented comments."""
    records: list[UnknownProtocolRecord] = []
    for line, fields in _rows(
        text, "TETRA_sds_unknown_protocol.txt", 4, comments=True
    ):
        mcc, mnc, protocol_id, binary_parameters = fields
        _require_digits(mcc, "TETRA_sds_unknown_protocol.txt", line, "MCC")
        _require_digits(mnc, "TETRA_sds_unknown_protocol.txt", line, "MNC")
        if not protocol_id or not binary_parameters:
            raise TTTFormatError(
                f"TETRA_sds_unknown_protocol.txt:{line}: protocol and parameters are required."
            )
        records.append(
            UnknownProtocolRecord(mcc, mnc, protocol_id, binary_parameters)
        )
    return records


def parse_nowplaying(text: str) -> NowPlaying:
    """Parse the documented TETRA_nowplaying.txt single-line status."""
    raw = text.strip()
    if not raw or raw.casefold() == "no call":
        return NowPlaying(state="idle", raw="NO CALL")

    priority_call = False
    body = raw
    if body.startswith("[P]"):
        priority_call = True
        body = body[3:].strip()

    group_match = _GROUP_NOW_PLAYING.fullmatch(body)
    if group_match:
        return NowPlaying(
            state="active",
            call_type="group",
            gssi=group_match.group(1),
            label=(group_match.group(2) or "").strip() or None,
            priority_call=priority_call,
            raw=raw,
        )

    private_match = _PRIVATE_NOW_PLAYING.fullmatch(body)
    if private_match:
        return NowPlaying(
            state="active",
            call_type="private",
            issi_a=private_match.group(1),
            issi_b=private_match.group(2),
            priority_call=priority_call,
            raw=raw,
        )

    raise TTTFormatError("TETRA_nowplaying.txt: unrecognized documented call format.")


def export_gssi(records: Iterable[GSSIRecord]) -> str:
    """Serialize GSSI records in the exact TTT six-column format."""
    rows = []
    for record in sorted(records, key=lambda item: (int(item.gssi), int(item.mcc), int(item.mnc))):
        _validate_label(record.label, "TETRA_GSSI.txt", 0)
        if not 0 <= record.priority <= 9:
            raise TTTFormatError("TETRA_GSSI.txt: Priority must be between 0 and 9.")
        rows.append(
            f"{record.gssi};{record.mcc};{record.mnc};{record.label};"
            f"{record.priority};{'True' if record.lockout_skip else 'False'}"
        )
    return "\n".join(rows) + ("\n" if rows else "")


def export_ssi(records: Iterable[SSIRecord]) -> str:
    """Serialize ISSI records in the exact TTT six-column format."""
    rows = []
    for record in sorted(
        records, key=lambda item: (int(item.issi), int(item.gssi), int(item.mcc), int(item.mnc))
    ):
        _validate_label(record.label, "TETRA_SSI.txt", 0)
        rows.append(
            f"{record.issi};{record.gssi};{record.mcc};{record.mnc};"
            f"{record.label};{record.last_seen}"
        )
    return "\n".join(rows) + ("\n" if rows else "")


def export_rec_gssi(gssis: Iterable[str]) -> str:
    """Serialize unique selected GSSIs, one decimal ID per line."""
    unique = set(gssis)
    for gssi in unique:
        if not _DIGITS.fullmatch(gssi):
            raise TTTFormatError("TETRA_rec_gssi.txt: GSSI must contain decimal digits only.")
    rows = sorted(unique, key=int)
    return "\n".join(rows) + ("\n" if rows else "")


def export_mcc(records: Iterable[MCCRecord]) -> str:
    """Serialize MCC country records, preserving repeated MCCs and input order."""
    rows: list[str] = []
    for record in records:
        _require_digits(record.mcc, "TETRA_mcc.txt", 0, "MCC")
        if not record.label or ";" in record.label or "|" in record.label:
            raise TTTFormatError("TETRA_mcc.txt: country label is empty or contains an invalid delimiter.")
        rows.append(f"{record.mcc};{record.label}")
    return "\n".join(rows) + ("\n" if rows else "")


def export_status_codes(records: Iterable[StatusCodeRecord]) -> str:
    """Serialize status-code mappings using the exact four-column TTT format."""
    rows: list[str] = []
    for record in records:
        for value, name in (
            (record.mcc, "MCC"),
            (record.mnc, "MNC"),
            (record.status_code, "status_code"),
        ):
            _require_digits(value, "TETRA_status_codes.txt", 0, name)
        if not record.message or ";" in record.message or "\n" in record.message or "\r" in record.message:
            raise TTTFormatError("TETRA_status_codes.txt: message is empty or contains an invalid delimiter.")
        rows.append(f"{record.mcc};{record.mnc};{record.status_code};{record.message}")
    header = (
        "# Define a message for status codes\n"
        "#\n"
        "#  MCC;MNC;status_code;message\n"
        "#\n"
    )
    return header + "\n".join(rows) + ("\n" if rows else "")


def export_unknown_protocols(records: Iterable[UnknownProtocolRecord]) -> str:
    """Serialize unknown SDS protocol mappings with their four TTT columns."""
    rows: list[str] = []
    for record in records:
        _require_digits(record.mcc, "TETRA_sds_unknown_protocol.txt", 0, "MCC")
        _require_digits(record.mnc, "TETRA_sds_unknown_protocol.txt", 0, "MNC")
        for value, name in (
            (record.protocol_id, "protocolID"),
            (record.binary_parameters, "binary_parameters"),
        ):
            if not value or ";" in value or "\n" in value or "\r" in value:
                raise TTTFormatError(
                    f"TETRA_sds_unknown_protocol.txt: {name} is empty or contains an invalid delimiter."
                )
        rows.append(
            f"{record.mcc};{record.mnc};{record.protocol_id};{record.binary_parameters}"
        )
    header = (
        "# Define a offset to start converting to text\n"
        "#\n"
        "#  For unknown SDS UDT-4 protocols (e.g.User_Defined_xxx or Reserved_xxx)\n"
        "#\n"
        "#  MCC;MNC;procotolID;bin_parameters\n"
        "#\n"
    )
    return header + "\n".join(rows) + ("\n" if rows else "")
