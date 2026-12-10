"""Direct-Chroma vector search for scoped (hall / corridor) palace recall.

Extracted from ``harness/palace.py::search()`` — both the file and that function
are locked at code-health ceilings that may only shrink, and the scoped path is
large enough to stand on its own. It is genuinely a different engine from the
unscoped path: instead of ``mempalace.searcher.search_memories`` it queries the
ChromaDB collection directly with a native ``where`` filter.

Two things make it more than a plain vector query:

* OVER-FETCH BEFORE RANKING. Vector order is not the final word once BM25 joins
  the score, so the candidate pool is widened to ``min(fetch_n * 3, 200)`` and a
  keyword-dense drawer the index ranked at #18 can still be promoted to #1.
* LIVING-MEMORY FILTER FIRST. Drawers past ``active`` (superseded/retired) are
  dropped BEFORE ranking, so a retired row can never occupy the visible page
  and never lends its BM25 weight to the ordering.

The three collaborators this path needs — the shared backend accessor, the HNSW
orphan healer and the query-with-heal wrapper — are INJECTED by ``palace.py``
rather than imported here. That keeps monkeypatching of
``harness.palace._shared_chroma_backend`` / ``harness.palace.heal_unindexed_hnsw_orphans``
working: whatever the caller patched is what the real query uses.

The COMPASS-facing half of the corridor work also lives here (``rank_candidates``
and ``candidate_line``): the supersede/retire dry-runs must filter non-active
candidates, rank the open corridor's own drawers first and print the corridor on
every line, and ``palace.py`` has no line budget left for that logic.
"""
from __future__ import annotations

import logging

log = logging.getLogger("aedelgard.palace")

# The widened candidate pool: min(fetch_n * 3, 200). Three times the visible
# fetch is enough headroom for BM25 to rescue a keyword-dense drawer the vector
# index buried, and 200 keeps one scoped query from dragging back half a wing.
SCOPED_POOL_MULTIPLIER = 3
SCOPED_POOL_CAP = 200


class ScopedUnavailable(RuntimeError):
    """The scoped path cannot run at all (mempalace/ChromaDB missing).

    Carries the detail for ``palace.search``'s exact
    ``[palace unavailable] mempalace not installed: ...`` report, which callers
    and tests read by prefix.
    """


def scoped_pool_size(fetch_n: int) -> int:
    """The widened HNSW candidate pool: ``min(fetch_n * 3, 200)``."""
    return min(int(fetch_n) * SCOPED_POOL_MULTIPLIER, SCOPED_POOL_CAP)


def scoped_where(hall=None, room=None, wing=None, corridor=None) -> dict:
    """Native Chroma filter for the requested scope.

    A single clause is returned bare; two or more need an ``$and``. The corridor
    is slugged (COMPASS slugs are the stamped truth, the caller's spelling is
    not). Zero clauses yield ``{}`` — Chroma treats that as unfiltered.
    """
    clauses = []
    if hall:
        clauses.append({"hall": hall})
    if corridor:
        from .compass import slug as _cslug

        clauses.append({"corridor": _cslug(corridor)})
    if wing:
        clauses.append({"wing": wing})
    if room:
        clauses.append({"room": room})
    if not clauses:
        return {}
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


def hybrid_rank_hook():
    """Return ``mempalace.searcher._hybrid_rank`` if the bundled copy carries it.

    Degrades gracefully by design: the body may ship a STOCK mempalace (or an
    older patched one) whose searcher has no ``_hybrid_rank`` at all. A missing
    or non-callable hook simply leaves the vector order intact — never raises,
    never turns a working recall into a ``[palace error]``.
    """
    try:
        from mempalace.searcher import _hybrid_rank
    except Exception:
        return None
    return _hybrid_rank if callable(_hybrid_rank) else None


def _page(res: dict, key: str) -> list:
    """The inner list of a Chroma result page (``{"ids": [["a", "b"]]}``) or []."""
    pages = res.get(key) or []
    if not pages:
        return []
    first = pages[0]
    return first if isinstance(first, list) else []


def _at(page: list, index: int):
    """``page[index]`` or None — a short page must not abort the whole recall."""
    return page[index] if index < len(page) else None


def collect_drawers(res: dict, include_stale: bool) -> list[dict]:
    """Turn a Chroma result page into drawer dicts, dropping non-active rows.

    LIVING-MEMORY parity with /chat: an unstamped drawer reads as active, so
    pre-extension drawers keep surfacing. The lifecycle test runs BEFORE ranking
    (see the module docstring), mirroring the order the unscoped path uses.
    """
    ids = _page(res, "ids")
    metadatas = _page(res, "metadatas")
    distances = _page(res, "distances")
    drawers = []
    for i, doc in enumerate(_page(res, "documents")):
        md = _at(metadatas, i) or {}
        status = md.get("lifecycle_status", "active")
        if not include_stale and status and status != "active":
            continue
        drawers.append({
            # The id rides along for the recall ledger; the text never leaves
            # this function except as a tool result.
            "id": _at(ids, i),
            "text": doc,
            "wing": md.get("wing", "?"),
            "room": md.get("room", "?"),
            "hall": md.get("hall", "?"),
            "corridor": md.get("corridor", ""),
            "source_file": md.get("source_file", ""),
            "distance": _at(distances, i),
            # Chronological tie-break inside _hybrid_rank: authored_at wins,
            # and filed_at is the fallback for drawers filed without an
            # authored date. Empty string sorts oldest, which is honest.
            "authored_at": md.get("authored_at") or md.get("filed_at") or "",
        })
    return drawers


def rank_candidates(candidates: list[dict], n: int) -> list[dict]:
    """Lifecycle-filter and compass-rank supersede/retire dry-run candidates.

    LIVING-MEMORY: non-active drawers are only offered when nothing live
    matched. A retired drawer is never a *replacement* target while a live one
    exists — but when the palace has nothing else, hiding it would leave the
    mind unable to see what its own query actually matched.

    COMPASS: with a corridor open, candidates stamped with that corridor's slug
    rank ahead of other-corridor and unstamped candidates. The sort is stable,
    so the vector (distance) order survives inside each group.
    """
    active = [c for c in candidates if not c.get("status") or c["status"] == "active"]
    ranked = active or list(candidates)
    try:
        from . import compass as _compass  # module attribute: patchable by tests

        heading = (_compass.current() or {}).get("slug") or ""
    except Exception:
        heading = ""
    if heading:
        ranked = sorted(ranked, key=lambda c: 0 if c.get("corridor") == heading else 1)
    return ranked[:max(1, int(n))]


def candidate_line(c: dict) -> str:
    """One dry-run candidate line: id, distance, lifecycle status, corridor, preview.

    The corridor is shown on EVERY line — ``unscoped`` for a drawer filed with
    no compass open — so choosing a drawer for supersede/retire is also a check
    on WHICH hallway it was written in.
    """
    distance = f"{c['distance']:.3f}" if c.get("distance") is not None else "?"
    corridor = c.get("corridor") or "unscoped"
    return (f"  {c['id']}  d={distance}  [{c['status']}]  "
            f"[corridor={corridor}]  {c['preview'][:90]!r}")


def scoped_vector_search(
    query: str,
    path: str,
    fetch_n: int,
    hall: str | None = None,
    room: str | None = None,
    wing: str | None = None,
    corridor: str | None = None,
    include_stale: bool = False,
    *,
    shared_chroma_backend,
    heal_orphans,
    query_with_heal,
) -> list[dict]:
    """Vector search one scope directly; return the ranked, filtered drawers.

    `fetch_n` is the caller's visible fetch size; the actual Chroma query asks
    for :func:`scoped_pool_size` candidates so hybrid ranking has something to
    work with. The returned page is NOT sliced — ``palace.search`` slices after
    it has counted hits for the recall ledger.

    Raises :class:`ScopedUnavailable` when mempalace is not installed at all, and
    lets any other ChromaDB failure propagate, so the caller keeps reporting the
    exact ``[palace unavailable]`` / ``[palace error]`` strings it always has.
    """
    try:
        from mempalace.backends.chroma import ChromaBackend  # noqa: F401  (availability probe)
    except ImportError as e:
        raise ScopedUnavailable(f"mempalace not installed: {e}") from e
    res = query_with_heal(
        shared_chroma_backend,
        heal_orphans,
        path,
        query,
        scoped_pool_size(fetch_n),
        scoped_where(hall=hall, room=room, wing=wing, corridor=corridor),
    )
    drawers = collect_drawers(res, include_stale)
    rank = hybrid_rank_hook()
    if rank is not None and drawers:
        try:
            drawers = rank(drawers, query) or drawers
        except Exception as e:  # a broken hook must never cost the recall
            log.warning(f"scoped hybrid rank skipped ({type(e).__name__}: {e}); "
                        "keeping vector order")
    return drawers
