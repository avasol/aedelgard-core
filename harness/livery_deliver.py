"""LIVERY L3 — deliver turn cards on a surface (docs/SPEC_convoy7.md L3.1-L3.2).

Opt-in per surface: only the exact value ``cards`` in ``AEDELGARD_LIVERY_<SURFACE>``
turns cards on. Anything else — or unset, or any failure on the way — falls back
to native text, unchanged. ``card_delivery`` NEVER raises; it returns ``None`` so
the caller sends native.
"""
from __future__ import annotations

import base64
import os
import re

from harness import livery
from harness import livery_render

ATTACHMENT_CAP = 10
ALT_TEXT_CAP = 1024
PREVIEW_CAP = 200
PREVIEW_PREFIX = "[MIND · COMPLETE] "


def _env_key(surface) -> str | None:
    if not isinstance(surface, str) or not surface:
        return None
    token = re.sub(r"[^A-Za-z0-9]", "_", surface.upper())
    return "AEDELGARD_LIVERY_" + token


def mode(surface, environ=None) -> str:
    """``"cards"`` only for the exact value ``cards`` (case-insensitive); else native."""
    try:
        key = _env_key(surface)
        if key is None:
            return "native"
        env = os.environ if environ is None else environ
        value = env.get(key)
        if isinstance(value, str) and value.strip().lower() == "cards":
            return "cards"
    except Exception:
        pass
    return "native"


def _cap(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit - 1] + "…"


def preview(text) -> str:
    """A phone-notification line: the reply's first non-empty line, capped."""
    line = ""
    for raw in ("" if text is None else str(text)).splitlines():
        collapsed = " ".join(raw.split())
        if collapsed:
            line = collapsed
            break
    budget = PREVIEW_CAP - len(PREVIEW_PREFIX)
    return PREVIEW_PREFIX + _cap(line, budget)


def card_delivery(text, *, surface, existing=0, renderer=None, environ=None):
    """Build the card payload for ``text``, or ``None`` (send native). Never raises."""
    try:
        if mode(surface, environ) != "cards":
            return None
        if not isinstance(text, str) or not text:
            return None
        if not livery.card_eligible(text):
            return None
        pages = livery.paginate(text)
        if not pages:
            return None
        if existing + len(pages) > ATTACHMENT_CAP:
            return None
        if renderer is None:
            renderer = livery_render.card_png
        n = len(pages)
        attachments = []
        for i, page_text in enumerate(pages, 1):
            page_env = livery.envelope(page_text, "mind", "complete")
            png = renderer(page_env, None, i, n)
            if not png:
                return None
            attachments.append({
                "name": "card-%d.png" % i,
                "data_b64": base64.b64encode(png).decode("ascii"),
                "description": _cap(livery.alt_text(page_env, i, n), ALT_TEXT_CAP),
            })
        return {"text": preview(text), "attachments": attachments}
    except Exception:
        return None
