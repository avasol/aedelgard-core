#!/usr/bin/env python3
"""Guard files against forbidden private tokens (docs/SPEC_convoy4.md H1.1).

Usage: check_private_names.py <paths...>

For each existing, utf-8-decodable file, every token is hashed and checked
against the guard set in ``packaging/forbidden_strings.txt`` (repo-relative to
this script) or the file named by ``AEDELGARD_FORBIDDEN_FILE``. A hit prints
``<path>: private token sha256:<first 12 hex>`` — never the token itself — and
the process exits 1. Otherwise it exits 0 silently.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path

# Byte-for-byte copy of tests/test_no_private_names.py::_TOKEN_RE (H1.1).
_TOKEN_RE = re.compile(r"/[a-z0-9._-]+/[a-z0-9._-]+|[a-z0-9]+(?:[._-][a-z0-9]+)+|[a-z0-9]+")


def _guard_path() -> Path:
    override = os.environ.get("AEDELGARD_FORBIDDEN_FILE")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / "forbidden_strings.txt"


def _forbidden_hashes() -> set[str]:
    hashes: set[str] = set()
    try:
        text = _guard_path().read_text(encoding="utf-8")
    except OSError:
        return hashes
    for line in text.splitlines():
        line = line.strip().lower()
        if line.startswith("sha256:") and len(line) == 71:
            hashes.add(line[7:])
    return hashes


def _tokens_in(text: str) -> set[str]:
    low = text.lower()
    out = set()
    for m in _TOKEN_RE.finditer(low):
        tok = m.group(0)
        out.add(tok)
        if any(sep in tok for sep in (".", "-", "_", "/")):
            for part in re.split(r"[.\-_/]+", tok):
                if part:
                    out.add(part)
    return out


def main(argv: list[str]) -> int:
    hashes = _forbidden_hashes()
    status = 0
    for raw in argv:
        path = Path(raw)
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for tok in _tokens_in(text):
            digest = hashlib.sha256(tok.encode("utf-8")).hexdigest()
            if digest in hashes:
                print(f"{raw}: private token sha256:{digest[:12]}")
                status = 1
                break
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
