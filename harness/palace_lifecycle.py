"""Readable history: what a stale drawer says about itself when recalled.

LIVING-MEMORY keeps a superseded or retired drawer instead of deleting it, and
stamps why and when into its metadata. Until 2026-12-11 no read path rendered
that stamp: `palace_search(include_stale=True)` returned old and current text
side by side with nothing to tell them apart, and `retired_reason` was
write-only. History that cannot be read is not history.

This module turns a drawer's lifecycle metadata into one visible line under its
text. Active drawers get nothing, so default recall renders exactly as before.
It lives apart from palace.py for the code-health ceiling.
"""
from __future__ import annotations

import logging

log = logging.getLogger("aedelgard.palace")

_LABELS = {"superseded": "SUPERSEDED", "historical": "RETIRED"}


def lifecycle_from_meta(meta) -> dict | None:
    """`{status, date, reason}` for a non-active drawer, `None` for an active one.

    `date` prefers `effective_date` (when the change took effect in the world,
    supplied by whoever made it) over the wall-clock stamp of the mutation.
    """
    if not isinstance(meta, dict):
        return None
    status = meta.get("lifecycle_status") or "active"
    if status == "active":
        return None
    stamped = (meta.get("lifecycle_changed_at") or meta.get("superseded_at")
               or meta.get("retired_at") or "")
    return {
        "status": status,
        "date": str(meta.get("effective_date") or str(stamped)[:10]),
        "reason": str(meta.get("superseded_reason") or meta.get("retired_reason") or ""),
    }


def lifecycle_note(drawer) -> str:
    """The visible lifecycle line for one recalled drawer, `""` when active."""
    lifecycle = drawer.get("lifecycle") if isinstance(drawer, dict) else None
    if not lifecycle:
        return ""
    status = lifecycle.get("status", "")
    parts = [_LABELS.get(status, str(status).upper())]
    if lifecycle.get("date"):
        parts.append(f"changed {lifecycle['date']}")
    if lifecycle.get("reason"):
        parts.append(f"reason: {lifecycle['reason']}")
    return "↳ [" + " · ".join(parts) + "] — no longer current; kept as history."


def annotate(drawers: list, collection_fn) -> list:
    """Attach `lifecycle` (and corridor provenance) to a stale-inclusive page.

    One batched metadata read for the whole page, never N+1. A failed read
    leaves the page unlabelled rather than losing recall.
    """
    ids = [d.get("drawer_id") for d in drawers if isinstance(d, dict) and d.get("drawer_id")]
    if not ids:
        return drawers
    try:
        col = collection_fn()
        if col is None:
            return drawers
        got = col.get(ids=ids, include=["metadatas"])
        metas = dict(zip(got.get("ids") or [], got.get("metadatas") or []))
    except Exception as e:
        log.warning(f"lifecycle annotation: metadata read failed ({e}); page left unlabelled")
        return drawers
    for d in drawers:
        if not isinstance(d, dict):
            continue
        meta = metas.get(d.get("drawer_id")) or {}
        lifecycle = lifecycle_from_meta(meta)
        if lifecycle:
            d["lifecycle"] = lifecycle
        if meta.get("corridor"):
            d["corridor"] = meta["corridor"]
    return drawers
