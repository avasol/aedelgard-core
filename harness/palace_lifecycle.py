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
    if not isinstance(drawer, dict):
        return ""
    if drawer.get("status_unverified"):
        return "↳ [UNVERIFIED] — lifecycle could not be read; may be stale."
    lifecycle = drawer.get("lifecycle")
    if not lifecycle:
        return ""
    status = lifecycle.get("status", "")
    parts = [_LABELS.get(status, str(status).upper())]
    if lifecycle.get("date"):
        parts.append(f"changed {lifecycle['date']}")
    if lifecycle.get("reason"):
        parts.append(f"reason: {lifecycle['reason']}")
    return "↳ [" + " · ".join(parts) + "] — no longer current; kept as history."


def _consensus(rows: list) -> dict | None:
    """One metadata view for a drawer whose chunk rows came back separately.

    A legacy row without a status counts as active. Rows that agree yield that
    status; rows that disagree yield `mixed`, which no read path may call
    current, so such a drawer stays out of default recall. The corridor is only
    preserved when every row that names one names the same one.
    """
    rows = [r for r in rows or [] if isinstance(r, dict)]
    if not rows:
        return None
    statuses = [str(r.get("lifecycle_status") or "active") for r in rows]
    mixed = len(set(statuses)) > 1
    meta = {"lifecycle_status": "mixed" if mixed else statuses[0]}
    for key in ("effective_date", "lifecycle_changed_at", "superseded_at",
                "retired_at", "superseded_reason", "retired_reason"):
        for row in rows:
            if row.get(key):
                meta[key] = row[key]
                break
    if mixed:  # say why, without inventing a changelog stamp
        meta["superseded_reason"] = "chunks disagree on lifecycle"
    corridors = {r["corridor"] for r in rows if r.get("corridor")}
    if len(corridors) == 1:
        meta["corridor"] = corridors.pop()
    return meta


def annotate(drawers: list, collection_fn) -> list:
    """Attach `lifecycle` (and corridor provenance) to a stale-inclusive page.

    One batched metadata read for the page; drawers missing from it get exactly
    one grouped read by `parent_drawer_id`, so their chunk rows can be combined.
    Whatever cannot be verified is marked `status_unverified`, never rendered
    as current.
    """
    page = [dict(d) if isinstance(d, dict) else d for d in drawers]
    ids = list(dict.fromkeys(d.get("drawer_id") for d in page
                             if isinstance(d, dict) and d.get("drawer_id")))
    if not ids:
        return page
    col, metas, parents = None, {}, {}
    try:
        col = collection_fn()
        if col is None:
            log.warning("lifecycle annotation: no collection; page left unverified")
        else:
            got = col.get(ids=ids, include=["metadatas"])
            metas = dict(zip(got.get("ids") or [], got.get("metadatas") or []))
    except Exception as e:
        log.warning(f"lifecycle annotation: metadata read failed ({e}); trying grouped read")
    missing = [i for i in ids if not isinstance(metas.get(i), dict)]
    if missing and col is not None:
        try:
            got = col.get(where={"parent_drawer_id": {"$in": missing}},
                          include=["metadatas"])
            for meta in got.get("metadatas") or []:
                if isinstance(meta, dict) and meta.get("parent_drawer_id"):
                    parents.setdefault(meta["parent_drawer_id"], []).append(meta)
        except Exception as e:
            log.warning(f"lifecycle annotation: grouped read failed ({e}); direct rows kept")
    for d in page:
        if not isinstance(d, dict):
            continue
        meta = metas.get(d.get("drawer_id"))
        if not isinstance(meta, dict):
            meta = _consensus(parents.get(d.get("drawer_id")))
        if meta is None:
            d["status_unverified"] = True
            continue
        lifecycle = lifecycle_from_meta(meta)
        if lifecycle:
            d["lifecycle"] = lifecycle
        if meta.get("corridor"):
            d["corridor"] = meta["corridor"]
    return page
