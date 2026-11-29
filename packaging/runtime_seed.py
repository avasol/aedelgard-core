#!/usr/bin/env python3
"""
runtime_seed.py — stage the runtime seed into a build dir (SPEC_runtime_seed.md §4).

The pinned CPython archive and the drone-tool wheels ship INSIDE the installer as
data-only bytes. This tool writes them into ``build/runtime_seed/`` under their
unquoted filenames, verifying every byte against ``harness/runtime_pins.json``.
A file already present with the right sha256 is not fetched again.

Usage:
    python3 packaging/runtime_seed.py                      # this platform's key
    python3 packaging/runtime_seed.py --key linux-x86_64 --out build/runtime_seed

Stdlib only.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
DEFAULT_OUT = "build/runtime_seed"
DOWNLOAD_TIMEOUT = 600

sys.path.insert(0, str(REPO_ROOT))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _default_fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT) as resp:
        return resp.read()


def _filename_for(pin) -> str:
    """The on-disk filename: an explicit pin ``filename``, else the unquoted
    basename of the pin's ``url`` (python-build-standalone encodes ``+`` as ``%2B``)."""
    name = pin.get("filename")
    if name:
        return name
    return urllib.parse.unquote(str(pin.get("url", "")).rsplit("/", 1)[-1])


def _entries(pins, key):
    """[(filename, url, sha256)] — the runtime archive for ``key`` then the tools."""
    pin = (pins.get("platforms") or {}).get(key)
    if not pin:
        raise SystemExit(f"No checked Python for {key} yet.")
    entries = [(_filename_for(pin), pin["url"], pin["sha256"])]
    for tool in pins.get("tools") or []:
        entries.append((_filename_for(tool), tool["url"], tool["sha256"]))
    return entries


def stage(key, out_dir=DEFAULT_OUT, pins=None, fetch=None, sealed=False) -> list:
    """Write the runtime archive for ``key`` plus every tool wheel into ``out_dir``.

    Each file is verified against the pins; a mismatch raises ``SystemExit``
    naming the file. Returns the list of written paths. When ``sealed`` is true,
    every entry is written as ``<filename>.sealed`` (SEAL_HEADER + the pinned
    bytes) and no plain files.
    """
    from harness.runtime import SEAL_HEADER, SEALED_SUFFIX

    if pins is None:
        from harness import runtime

        pins = runtime.load_pins()
    fetch = fetch if fetch is not None else _default_fetch

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    header = SEAL_HEADER if sealed else b""
    for filename, url, expected in _entries(pins, key):
        dest = out / (filename + SEALED_SUFFIX) if sealed else out / filename
        if not _staged(dest, expected, header):
            blob = fetch(url)
            got = hashlib.sha256(blob).hexdigest()
            if got != expected:
                raise SystemExit(
                    f"{filename} did not match its checksum "
                    f"(expected {expected[:12]}, got {got[:12]})."
                )
            with open(dest, "wb") as fh:
                fh.write(header + blob)
        written.append(dest)
    return written


def _staged(dest: Path, expected: str, header: bytes) -> bool:
    """True when ``dest`` already holds ``expected``: for a sealed stage,
    ``header`` + the pinned bytes with the header intact."""
    try:
        if not dest.is_file():
            return False
        if not header:
            return _sha256_file(dest) == expected
        with open(dest, "rb") as fh:
            raw = fh.read()
    except OSError:
        return False
    if not raw.startswith(header):
        return False
    return hashlib.sha256(raw[len(header):]).hexdigest() == expected


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Stage the runtime seed for a build.")
    ap.add_argument("--key", default=None,
                    help="platform key (default: this machine's key)")
    ap.add_argument("--out", default=DEFAULT_OUT, help="output dir")
    ap.add_argument("--sealed", action="store_true",
                    help="write <filename>.sealed files (macOS notary) instead of plain files")
    args = ap.parse_args(argv)

    from harness import runtime

    key = args.key or runtime.platform_key()
    if not key:
        raise SystemExit("This platform has no pinned Python.")

    for path in stage(key, Path(args.out), sealed=args.sealed):
        print(f"staged {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
