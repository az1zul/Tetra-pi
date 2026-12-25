#!/usr/bin/env python3
"""Export decoded TETRA timeslot and AACH resource metadata through TETMON."""

from __future__ import annotations

import argparse
from pathlib import Path

PATCHES: dict[str, list[tuple[str, str]]] = {
    "tetra_upper_mac.c": [
        (
            'sprintf(tmpstr,"TETMON_begin FUNC:%s SSI:%8.8i IDX:%3.3i IDT:%i ENCR:%i RX:%i TETMON_end",tetra_get_cmce_pdut_name(req_type, 0),rsd.addr.ssi,rsd.addr.usage_marker,rsd.addr.type,rsd.encryption_mode,tetra_hack_rxid);',
            'sprintf(tmpstr,"TETMON_begin FUNC:%s SSI:%8.8i IDX:%3.3i IDT:%i ENCR:%i TN:%i RX:%i TETMON_end",tetra_get_cmce_pdut_name(req_type, 0),rsd.addr.ssi,rsd.addr.usage_marker,rsd.addr.type,rsd.encryption_mode,tms->tsn+1,tetra_hack_rxid);',
        ),
        (
            'struct tetra_acc_ass_decoded aad;',
            'struct tetra_acc_ass_decoded aad;' + chr(10) + '\tchar aach_event[256];',
        ),
        (
            '\t/* Reset slot stealing flags */',
            '\tsnprintf(aach_event,sizeof(aach_event),"TETMON_begin FUNC:AACH TN:%i DL_USAGE:%i UL_USAGE:%i RX:%i TETMON_end",tms->tsn+1,(aad.pres & TETRA_ACC_ASS_PRES_DL_USAGE)?aad.dl_usage:-1,(aad.pres & TETRA_ACC_ASS_PRES_UL_USAGE)?aad.ul_usage:-1,tetra_hack_rxid);' + chr(10)
            + '\tsendto(tetra_hack_live_socket,aach_event,strlen(aach_event)+1,0,(struct sockaddr *)&tetra_hack_live_sockaddr,tetra_hack_socklen);' + chr(10)
            + '\t/* Reset slot stealing flags */',
        ),
    ],
    "tetra_mle.c": [
        (
            'sprintf(tmpstr2,"TETMON_begin FUNC:DRELEASEDEC SSI:%i CID:%i NID:%i [%s] RX:%i TETMON_end",rsd.addr.ssi,callident, notifindic,nis,tetra_hack_rxid);',
            'sprintf(tmpstr2,"TETMON_begin FUNC:DRELEASEDEC SSI:%i CID:%i NID:%i DCAUSE:%i IDT:%i [%s] TN:%i RX:%i TETMON_end",rsd.addr.ssi,callident,notifindic,disccause,rsd.addr.type,nis,tms->tsn+1,tetra_hack_rxid);',
        ),
        (
            'sprintf(buf,"TETMON_begin FUNC:DCONNECTDEC SSI:%i IDX:%i CID:%i CALLOWN:%i",rsd.addr.ssi,rsd.addr.usage_marker,callident,call_ownership);',
            'sprintf(buf,"TETMON_begin FUNC:DCONNECTDEC SSI:%i IDX:%i CID:%i CALLOWN:%i T310:%i IDT:%i TN:%i",rsd.addr.ssi,rsd.addr.usage_marker,callident,call_ownership,call_timeout,rsd.addr.type,tms->tsn+1);',
        ),
        (
            'sprintf(buf,"TETMON_begin FUNC:DTXGRANTDEC SSI:%i IDX:%i CID:%i TXGRANT:%i TXPERM:%i ENCC:%i",rsd.addr.ssi,rsd.addr.usage_marker,callident,tx_grant,tx_req_permission,enc_control);',
            'sprintf(buf,"TETMON_begin FUNC:DTXGRANTDEC SSI:%i IDX:%i CID:%i TXGRANT:%i TXPERM:%i ENCC:%i IDT:%i TN:%i",rsd.addr.ssi,rsd.addr.usage_marker,callident,tx_grant,tx_req_permission,enc_control,rsd.addr.type,tms->tsn+1);',
        ),
        (
            'sprintf(tmpstr2,"TETMON_begin FUNC:DSETUPDEC IDX:%i SSI:%i SSI2:%i CID:%i NID:%i RX:%i TETMON_end",rsd.addr.usage_marker,rsd.addr.ssi,callingssi,callident,notifindic,tetra_hack_rxid);',
            'sprintf(tmpstr2,"TETMON_begin FUNC:DSETUPDEC IDX:%i SSI:%i SSI2:%i CID:%i NID:%i T310:%i IDT:%i TN:%i RX:%i TETMON_end",rsd.addr.usage_marker,rsd.addr.ssi,callingssi,callident,notifindic,calltimeout,rsd.addr.type,tms->tsn+1,tetra_hack_rxid);',
        ),
    ],
}


def _replace_once(text: str, old: str, new: str, label: str, *, reverse: bool = False) -> str:
    if reverse:
        if new in text:
            if text.count(new) != 1:
                raise ValueError(f"{label}: patched fragment is ambiguous.")
            return text.replace(new, old, 1)
        if old in text:
            return text
        raise ValueError(f"{label}: neither patched nor original fragment was found.")
    if new in text:
        return text
    if text.count(old) != 1:
        raise ValueError(
            f"{label}: expected exactly one upstream source fragment; "
            "source revision may have changed. No partial patch will be written."
        )
    return text.replace(old, new, 1)


def patch_tree(root: Path, *, reverse: bool = False) -> None:
    updates: dict[Path, str] = {}
    for relative, changes in PATCHES.items():
        path = root / relative
        if not path.is_file():
            raise ValueError(f"Required upstream file missing: {path}")
        text = path.read_text(encoding="utf-8")
        ordered = list(reversed(changes)) if reverse else changes
        for index, (old, new) in enumerate(ordered, start=1):
            text = _replace_once(text, old, new, f"{relative} change {index}", reverse=reverse)
        updates[path] = text
    for path, text in updates.items():
        path.write_text(text, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("apply", "reverse"))
    parser.add_argument("source", type=Path, help="path to tetra_upper_mac.c")
    args = parser.parse_args()
    if not args.source.is_file() or args.source.name != "tetra_upper_mac.c":
        parser.error(f"expected an existing tetra_upper_mac.c path: {args.source}")
    try:
        patch_tree(args.source.parent, reverse=args.action == "reverse")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{args.action}: AACH and CMCE metadata patch in {args.source.parent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
