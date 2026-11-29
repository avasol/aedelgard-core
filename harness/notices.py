"""THE QUIET WINDOW — the only popup source (docs/SPEC_quiet_window.md).

Internal release logs are masked from every surface. A popup appears ONLY for
three things: a major malfunction, a major bug that needs an immediate update,
or a proposal from the mind. Notices live in ``<data root>/notices.json``
(per machine; ``data_root`` = the parent of the config dir) so they never
travel with the mind via identity sync.

Deliberately defensive: a broken or tampered file yields no notices rather
than crashing a boot or a request.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Optional

log = logging.getLogger("aedelgard.notices")

KINDS = ("malfunction", "urgent_update", "proposal")
FILE_NAME = "notices.json"
TITLE_MAX = 120
TEXT_MAX = 600

_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def _path(data_root) -> Path:
    return Path(data_root) / FILE_NAME


def _read_raw(data_root) -> list:
    """The raw stored list, parsed defensively. A broken/tampered file → []."""
    try:
        d = json.loads(_path(data_root).read_text(encoding="utf-8"))
    except Exception:
        return []
    return d if isinstance(d, list) else []


def _valid(n) -> bool:
    """A notice we are willing to show: well-formed, known kind, not dismissed."""
    return (isinstance(n, dict)
            and bool(_ID_RE.match(str(n.get("id") or "")))
            and n.get("kind") in KINDS
            and not n.get("dismissed"))


def pending(data_root) -> list:
    """Undismissed notices of known kinds, newest first. Never raises."""
    try:
        out = [n for n in _read_raw(data_root) if _valid(n)]
        out.reverse()  # appended oldest-first → reversed is newest-first
        return out
    except Exception:
        return []


def raise_notice(data_root, kind, title, text="", key=None) -> Optional[dict]:
    """Record a notice and return it; a pending notice with the same non-empty
    ``key`` is returned instead of creating a duplicate. Unknown kind or empty
    title → ``ValueError``. An IO failure → logged, returns None."""
    if kind not in KINDS:
        raise ValueError(f"unknown notice kind: {kind!r}")
    title = str(title or "").strip()
    if not title:
        raise ValueError("notice title must not be empty")
    title = title[:TITLE_MAX]
    text = str(text or "")[:TEXT_MAX]
    key = (str(key) if key is not None else None) or None
    try:
        path = _path(data_root)
        items = _read_raw(data_root)
        if key:
            for n in items:
                if _valid(n) and n.get("key") == key:
                    return n
        notice = {
            "id": secrets.token_hex(6),  # 12 hex chars
            "kind": kind,
            "title": title,
            "text": text,
            "key": key,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "dismissed": False,
        }
        items.append(notice)
        path.write_text(json.dumps(items, indent=2), encoding="utf-8")
        return notice
    except Exception:
        log.warning("notices: could not raise notice", exc_info=True)
        return None


def dismiss(data_root, notice_id) -> bool:
    """Mark a notice dismissed. A malformed id or an unknown notice → False."""
    try:
        nid = str(notice_id or "")
        if not _ID_RE.match(nid):
            return False
        items = _read_raw(data_root)
        found = False
        for n in items:
            if (isinstance(n, dict) and str(n.get("id")) == nid
                    and n.get("kind") in KINDS and not n.get("dismissed")):
                n["dismissed"] = True
                found = True
        if not found:
            return False
        _path(data_root).write_text(json.dumps(items, indent=2), encoding="utf-8")
        return True
    except Exception:
        log.warning("notices: could not dismiss notice", exc_info=True)
        return False
