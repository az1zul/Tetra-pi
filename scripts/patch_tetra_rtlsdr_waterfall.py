#!/usr/bin/env python3
"""Restrict tetra-rtlsdr's optional waterfall HTTP listener to loopback.

Usage:
    python3 patch_tetra_rtlsdr_waterfall.py apply /path/to/tetra-rtlsdr/web_server.c
    python3 patch_tetra_rtlsdr_waterfall.py reverse /path/to/tetra-rtlsdr/web_server.c

The patch is deliberately narrow: it changes only the bind address, leaving
the upstream waterfall and tuning implementation otherwise untouched.
"""

from __future__ import annotations

import argparse
from pathlib import Path

ANY = "addr.sin_addr.s_addr = htonl(INADDR_ANY);"
LOOPBACK = "addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);"


def apply(text: str) -> str:
    if text.count(LOOPBACK) == 1 and ANY not in text:
        return text
    if text.count(ANY) != 1 or LOOPBACK in text:
        raise ValueError(
            "web_server.c does not match the expected upstream bind statement; "
            "refusing to modify it."
        )
    return text.replace(ANY, LOOPBACK, 1)


def reverse(text: str) -> str:
    if text.count(ANY) == 1 and LOOPBACK not in text:
        return text
    if text.count(LOOPBACK) != 1 or ANY in text:
        raise ValueError(
            "web_server.c does not match the expected loopback patch; "
            "refusing to reverse it."
        )
    return text.replace(LOOPBACK, ANY, 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("apply", "reverse"))
    parser.add_argument("source", type=Path)
    args = parser.parse_args()

    source = args.source
    if not source.is_file():
        parser.error(f"source file does not exist: {source}")

    original = source.read_text(encoding="utf-8")
    updated = apply(original) if args.action == "apply" else reverse(original)
    if updated != original:
        source.write_text(updated, encoding="utf-8")
    print(f"{args.action}: {source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
