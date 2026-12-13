"""Single-valued KG predicates, on upstream mempalace's own `supersede()`.

Some predicates are functional: a subject holds one current object at a time
(`mind named_self Ellie`). Restating one must close the old value, not pile a
second open fact beside it. That rule used to live in a patched copy of
mempalace's knowledge_graph.py; upstream has since gained `supersede()`, which
closes the old fact and opens the new one at one shared boundary. This module
keeps only the Aedelgard part: which predicates are single-valued, and which
of two dated values is current (the latest `valid_from` wins, so an older fact
filed late never overrides a newer one; it is kept as a closed chapter).
"""
from datetime import datetime, timezone

SINGLE_VALUED_PREDICATES = frozenset({
    "named_self", "prefers_name", "current_name", "goes_by",
    "current_model", "runs_on_model", "current_provider",
})


def _norm(predicate: str) -> str:
    return predicate.lower().replace(" ", "_")


def _start_key(value: str | None) -> str:
    """Comparable instant for a valid_from value (date-only = start of day)."""
    if value and len(value) == 10 and value[4] == "-" and value[7] == "-":
        return f"{value}T00:00:00Z"
    return value or ""


def add_fact(kg, subject: str, predicate: str, obj: str, valid_from: str | None = None):
    """File a fact, settling single-valued predicates by date. Returns the triple id."""
    pred = _norm(predicate)
    if pred not in SINGLE_VALUED_PREDICATES:
        return kg.add_triple(subject, predicate, obj, valid_from=valid_from)
    # An undated restatement is asserted now. Left undated, it would sort as
    # the OLDEST value and lose to every dated one.
    at = valid_from or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not hasattr(kg, "supersede"):
        # The patched 3.8 KG settles single-valued predicates inside add_triple.
        return kg.add_triple(subject, predicate, obj, valid_from=at)

    open_rows = [r for r in kg.query_entity(subject)
                 if r["predicate"] == pred and r["current"]]
    if any(r["object"].lower() == obj.lower() for r in open_rows):
        others = [r for r in open_rows if r["object"].lower() != obj.lower()]
        if not others:
            return kg.add_triple(subject, predicate, obj, valid_from=valid_from)
    latest = max(open_rows, key=lambda r: _start_key(r["valid_from"]), default=None)

    if latest is None:
        return kg.add_triple(subject, predicate, obj, valid_from=at)
    if _start_key(at) < _start_key(latest["valid_from"]):
        # An older value arriving late: keep it as history, closed where the
        # current value began, so it never surfaces as current.
        return kg.add_triple(subject, predicate, obj, valid_from=valid_from,
                             valid_to=latest["valid_from"])
    triple_id = None
    for r in open_rows:
        if r["object"].lower() != obj.lower():
            triple_id = kg.supersede(subject, predicate, r["object"], obj, at=at)
    return triple_id
