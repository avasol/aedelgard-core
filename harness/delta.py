"""The Cross-Relational Delta Inspector's pure core (SPEC_delta_inspector.md §3).

Pure: no Flask, no I/O, no network. Given the ladder labels and the catalogue
rows as plain data, ``build`` pins one row per ladder entity (identity is the
rung label), ranks the entities within each relation's own column, and reports
the polarity inversions between those ranks.

The row ``id`` is a NAME: the rung label verbatim, as a plain ``str``. It is not
an alias of the bare catalogue id and it is not a ``str`` subclass — equal
values must hash equal, so every set/dict lookup keyed on the id lands.
"""
from datetime import datetime, timezone


def parse_rung(label, primary_model=None):
    """'anthropic:claude-fable-5-1' -> 'claude-fable-5-1'.

    'nebius:<primary>' -> ``primary_model`` (or the label unchanged when the
    caller does not know which brain the body is running).
    """
    if not isinstance(label, str):
        return label
    if ":" not in label:
        return label
    _, _, rest = label.partition(":")
    if rest == "<primary>":
        return primary_model if primary_model else label
    return rest


def _model_for(models, bare):
    for m in models:
        if isinstance(m, dict) and m.get("id") == bare:
            return m
    return None


def _cost_of(model):
    if not isinstance(model, dict):
        return None
    cost = model.get("cost")
    if not isinstance(cost, dict):
        return None
    value = cost.get("input_per_1m")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def build(rung_labels, primary_model, models):
    """Compute the delta payload from plain data. Never raises on junk."""
    if not isinstance(rung_labels, list):
        rung_labels = []
    if not isinstance(models, list):
        models = []
    models = [m for m in models if isinstance(m, dict)]

    notes = []
    rows = []
    metas = []

    # ── the pinned frame: one row per ladder label, in ladder order ──────────
    for step, label in enumerate(rung_labels, start=1):
        if not isinstance(label, str):
            continue
        bare = parse_rung(label, primary_model)
        row = {
            "id": label,
            "label": label,
            "ranks": {"runtime": step, "economics": None},
            "values": {},
            "diverges": False,
        }
        model = _model_for(models, bare)
        if isinstance(model, dict):
            availability = model.get("availability")
            if availability is not None:
                row["values"]["availability"] = availability
            note = model.get("availability_note")
            if note:
                row["values"]["availability_note"] = note
        rows.append(row)
        metas.append({"bare": bare, "model": model})

    # ── economics: rank by input cost, cheapest = 1; unpriced excluded ───────
    priced = []
    for index, meta in enumerate(metas):
        cost = _cost_of(meta["model"])
        if cost is not None:
            priced.append((index, cost))
    priced.sort(key=lambda pair: (pair[1], pair[0]))

    for rank, (index, _cost) in enumerate(priced, start=1):
        rows[index]["ranks"]["economics"] = rank

    priced_count = len(priced)
    unpriced_count = len(rows) - priced_count
    if rows:
        if priced_count < 2:
            notes.append(
                f"economics: {priced_count} rankable "
                f"{'entity' if priced_count == 1 else 'entities'}; fewer than two "
                f"rankables, so no divergence is possible")
        if unpriced_count:
            notes.append(
                f"economics: {priced_count} of {len(rows)} entities priced; "
                f"{unpriced_count} unpriced and excluded")

    # ── polarity inversion between runtime and economics ─────────────────────
    divergences = []
    if priced_count >= 2:
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                ru = rows[i]["ranks"]["runtime"]
                rv = rows[j]["ranks"]["runtime"]
                eu = rows[i]["ranks"]["economics"]
                ev = rows[j]["ranks"]["economics"]
                if None in (ru, rv, eu, ev):
                    continue
                runtime_first = ru < rv
                economics_first = eu < ev
                if runtime_first == economics_first:
                    continue
                left = rows[i] if runtime_first else rows[j]
                right = rows[j] if runtime_first else rows[i]
                divergences.append({
                    "kind": "polarity_inversion",
                    "a": "runtime",
                    "b": "economics",
                    "left": left["label"],
                    "right": right["label"],
                    "note": (f"runtime ranks {left['label']} above "
                             f"{right['label']}; economics ranks it below"),
                })
                left["diverges"] = True
                right["diverges"] = True

    # ── only relations that actually produced data are listed ────────────────
    relations = []
    if rows:
        relations.append("runtime")
    if priced_count:
        relations.append("economics")
    if any("availability" in row["values"] for row in rows):
        relations.append("availability")

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "relations": relations,
        "rows": rows,
        "divergences": divergences,
        "notes": notes,
        "generated_at": generated_at,
    }
