"""THE PRICE BOOK — every price this body has seen, kept beside the picker's rows.

The catalogue cache holds only the models the picker may offer, so a retired
model used to lose its price (and all its history went to "no price"), and no
row kept its long-prompt tier. The book under the cache's ``prices`` key keeps
both. A newer price replaces an older one; a row that arrives without a price
never erases one already known. Pure; never raises.
"""
from __future__ import annotations


def _entry(row):
    if not isinstance(row, dict) or not isinstance(row.get("id"), str):
        return None
    cost = row.get("cost")
    if not isinstance(cost, dict):
        return None
    for key in ("input_per_1m", "output_per_1m"):
        value = cost.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            return None
    ladder = row.get("cost_ladder")
    step = row.get("context_step") or (ladder.get("context_step") if isinstance(ladder, dict) else None)
    out = {"id": row["id"], "provider": row.get("provider"), "cost": cost}
    if isinstance(step, dict):
        out["context_step"] = step
    return out


def merge(previous, rows):
    """The new book: ``previous`` (the last cache file, or junk) updated by ``rows``."""
    book = {}
    previous = previous if isinstance(previous, dict) else {}
    # An older cache has no book yet: its picker rows are what was known.
    for source in (previous.get("models"), previous.get("prices"), rows):
        for row in source if isinstance(source, list) else []:
            entry = _entry(row)
            if entry is None:
                continue
            key = (str(entry["provider"]).lower(), entry["id"].lower())
            old = book.get(key)
            if old and "context_step" in old and "context_step" not in entry and source is not rows:
                entry["context_step"] = old["context_step"]
            book[key] = entry
    return list(book.values())


def read(path):
    """The parsed cache file at ``path``, or {}."""
    import json
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
