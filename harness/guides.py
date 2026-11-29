"""SPEC_guides.md §1–§2: the guide snapshot that ships inside the Mind.

The website repo holds the canonical records; the body carries a verbatim
snapshot in ``tower/guides/``. This module only reads that snapshot — it never
fetches anything from the network, because a guide holds links where people
create secrets.

Pure stdlib.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

GUIDES_DIR = Path(__file__).resolve().parent.parent / "tower" / "guides"

_KINDS = ("channels", "providers")
_LOGO_RE = re.compile(r"^[a-z0-9-]+\.svg$")
_WEB_PREFIX = "https://aedelgard.com/"
_OK_URL_PREFIXES = ("https://", "http://127.0.0.1")


def load(kind: str) -> dict:
    """Read the snapshot for ``kind`` ('channels' or 'providers')."""
    if kind not in _KINDS:
        raise ValueError(f"unknown guide kind: {kind!r}")
    path = GUIDES_DIR / f"{kind}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def get(kind: str, gid: str):
    """The guide dict with id ``gid``, or None (also None for an unknown kind)."""
    if kind not in _KINDS:
        return None
    try:
        doc = load(kind)
    except (OSError, ValueError):
        return None
    for guide in doc.get("guides", []):
        if guide.get("id") == gid:
            return guide
    return None


def validate(doc: dict) -> list[str]:
    """Return a list of human-readable problems; empty means well formed."""
    errors: list[str] = []
    for guide in doc.get("guides", []):
        gid = guide.get("id") or "?"
        logo = guide.get("logo")
        if not isinstance(logo, str) or not _LOGO_RE.fullmatch(logo):
            errors.append(f"{gid}: bad logo name {logo!r}")
        elif not (GUIDES_DIR / "logos" / logo).is_file():
            errors.append(f"{gid}: logo file missing: {logo}")
        web = guide.get("web")
        if not isinstance(web, str) or not web.startswith(_WEB_PREFIX):
            errors.append(f"{gid}: bad web url {web!r}")
        for step in guide.get("steps", []):
            sid = step.get("id") or "?"
            for col in ("new", "daily", "how"):
                value = step.get(col)
                if not isinstance(value, str) or not value.strip():
                    errors.append(f"{gid}/{sid}: empty {col}")
            link = step.get("link") or {}
            url = link.get("url") if isinstance(link, dict) else None
            if url and not str(url).startswith(_OK_URL_PREFIXES):
                errors.append(f"{gid}/{sid}: bad link url {url!r}")
    return errors
