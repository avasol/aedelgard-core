#!/usr/bin/env python3
"""Fail the build if the shipped seed config/ leaks operator identity.

The body ships a BLANK-SLATE mind ("seed, not the statue"): a fresh install must
wake with NO imposed name, no operator paths, no operator infrastructure. A
leftover template once shipped a concrete User Name and a fresh body greeted
the user by a stranger's name — a charter violation. This guard makes that class
of leak a hard build failure.

Run from repo root (CI wires it BEFORE packaging):
    python scripts/check_seed_clean.py
Exit 0 = clean, exit 1 = leak found (prints offenders).

Beyond the identity scan, the shipped config/ is checked with a DEFAULT-DENY
allowlist (ALLOWED_SEED_ENTRIES): runtime state (scheduler_state.json,
corridors.json, .notarize_seals.json, adjudicator.json, local-keyring.enc,
.env, ...) must never ship in the seed.
"""

import hashlib
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

CONFIG = Path(__file__).resolve().parent.parent / "config"

# Default-deny allowlist: the ONLY entries a shipped blank-slate config/ may hold.
# Anything else (scheduler_state.json, corridors.json, .notarize_seals.json,
# adjudicator.json, local-keyring.enc, .env, ...) is runtime state or operator
# secrets that must never ship.
ALLOWED_SEED_ENTRIES = frozenset(
    {
        "CONTEXT.md",
        "MEMORY.md",
        "SOUL.md",
        "TOOLS.md",
        "first_run_demo.txt",
        "principles.json",
        "default_skills",
        "principles",
        "soul_templates",
    }
)

# Non-sensitive structural paths/strings that must not appear in a blank seed:
FORBIDDEN_PLAIN = [
    "/opt/galadriel",
    "/home/ubuntu",
    "galadriel.service",
    "avasol",
]

# Sensitive operator/client/project tokens stored as SHA-256 of lowercase token
# so this script never carries private names or account IDs in plaintext:
FORBIDDEN_SHA256 = {
    "42fa59a5f2708c8f6aa124ea6cf58aa1d8b7d9da80bd4c6f7de247677a3d7300",
    "728837d7e2f42b089e3e7a7c810f8ea481d8ccafff9b163a27ee56248d08c5f1",
    "5ff302ae5cd6b08ef3f83244cb36625401505022006d62005257866319f392f1",
    "bbfd1d2df344d09073a2aab31d1eda7f5efaa77578769ef5fc602fb7841011a2",
    "e96f5b6a588d85ef69220e91eb52443453cc5c6422e2ae0ff7a183acc5964ae0",
    "b054479d7b6fee09407a29dae913dd33d0100f5436ba65d01352100703c00f72",
    "c716ae661bafff1a5455a18f9378ce32be75fc01260bc920a6d717c5c920b326",
    "8665f248c6bc3a9b3f3bd96eebf85ec1feff07efcad2c5a1564bb194ee446c8f",
    "c8258fd28e88b67b1c77a3010622ea02977193de0050e082e01929cdbd7b1483",
    "4422c157b09216ca6e41073620f7f15bc7c0611d189cf1c086723ae0c91cc8aa",
    "a39810c28433849512d840da0098971f1f31083be30b665097016263f61eabd5",
    "5e9610982f5e312714f029da2545f695607325c0e62d872600f6ec2cdc18ffac",
}

_TOKEN_RE = re.compile(r"/[a-z0-9._-]+/[a-z0-9._-]+|[a-z0-9]+(?:[._-][a-z0-9]+)+|[a-z0-9]+")

# A concrete User Name line is a leak UNLESS it's the blank-slate placeholder.
USERNAME_RE = re.compile(r"\*\*User Name:\*\*\s*(.+)", re.IGNORECASE)
PLACEHOLDER_OK = re.compile(r"not yet known|\(.*ask.*\)|_.*_|\[.*\]", re.IGNORECASE)


def _tokens(low_text: str) -> set[str]:
    out = set()
    for m in _TOKEN_RE.finditer(low_text):
        tok = m.group(0)
        out.add(tok)
        if any(sep in tok for sep in (".", "-", "_", "/")):
            for part in re.split(r"[.\-_/]+", tok):
                if part:
                    out.add(part)
    return out


def _check_identity_leaks(f: Path) -> list[str]:
    """Existing markdown identity checks: plaintext, hashed tokens, User Name."""
    found = []
    text = f.read_text(encoding="utf-8", errors="replace")
    low = text.lower()
    for bad in FORBIDDEN_PLAIN:
        if bad in low:
            found.append(f"{f.name}: forbidden token {bad!r}")
    for tok in _tokens(low):
        h = hashlib.sha256(tok.encode("utf-8")).hexdigest()
        if h in FORBIDDEN_SHA256:
            found.append(f"{f.name}: forbidden token sha256:{h[:12]}…")
    for m in USERNAME_RE.finditer(text):
        val = m.group(1).strip()
        if val and not PLACEHOLDER_OK.search(val):
            found.append(f"{f.name}: concrete User Name {val!r} (must be a placeholder)")
    return found


def check_seed(config_dir: Path = CONFIG) -> list[str]:
    """Return offender strings for a seed config dir; empty list == clean.

    Default-deny: every entry directly under ``config_dir`` must be in
    ALLOWED_SEED_ENTRIES — shipped runtime state or operator secrets are
    rejected. Markdown files are additionally scanned for identity leaks.
    """
    if not config_dir.is_dir():
        return [f"no config/ at {config_dir}"]

    offenders: list[str] = []
    for entry in sorted(config_dir.iterdir(), key=lambda p: p.name):
        if entry.name not in ALLOWED_SEED_ENTRIES:
            kind = "directory" if entry.is_dir() else "file"
            offenders.append(
                f"{entry.name}: unexpected {kind} in seed config/ (not on the blank-slate allowlist)"
            )

    for f in sorted(config_dir.glob("*.md")):
        offenders.extend(_check_identity_leaks(f))
    return offenders


def main() -> int:
    if not CONFIG.is_dir():
        print(f"seed-check: no config/ at {CONFIG}", file=sys.stderr)
        return 1

    offenders = check_seed(CONFIG)

    if offenders:
        print("SEED NOT CLEAN — the shipped config/ is not a blank slate:")
        for o in offenders:
            print(f"  ✗ {o}")
        print("\nA blank-slate body must wake with no imposed identity. Scrub these.")
        return 1

    print("seed-check: ✓ config/ is a clean blank slate (no operator identity leaked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
