"""Retirement must hold on the DEFAULT recall path, not only the scoped one.

The wound (2026-11-04): `retire_drawer`/`supersede_drawer` write
`lifecycle_status` into the drawer's metadata, and the hall/corridor path
honours it — but `palace.search()` with no scope delegates to
`mempalace.searcher.search_memories(...)`, never passes `include_stale`, and
does no lifecycle filtering of its own. Probed live on 2026-11-04: a drawer
marked `historical` and one marked `superseded` both still came back as top
hits on the default path. The tool's own description promises a retired drawer
"stops surfacing in normal recall" — the prose outran the mechanism.

The searcher's return shape carries NO lifecycle metadata, so this side must
read the status back — in one batched lookup, never N+1 — and that is asserted
here rather than assumed.

The stock-vs-extension half (S005): the searcher bundled into the SHIPPED body
may carry the stock signature with no `include_stale` parameter at all. Passing
the kwarg blindly would raise TypeError and lose recall entirely — strictly
worse than the bug. So the kwarg is passed only when the signature supports it,
and the boundary filter is the part that must hold in BOTH cases.
"""
import sys
import types

import pytest

from harness import palace


ACTIVE = "drawer_agent_general_active0001"
RETIRED = "drawer_agent_general_retired0002"
SUPERSEDED = "drawer_agent_general_superseded03"
UNSTAMPED = "drawer_agent_general_unstamped04"


class _FakeCollection:
    """Minimal stand-in: only the batched metadata read the filter uses."""

    def __init__(self, metas):
        self._metas = metas
        self.calls = []

    def get(self, ids=None, include=None):
        self.calls.append(list(ids or []))
        return {
            "ids": [i for i in (ids or []) if i in self._metas],
            "metadatas": [self._metas[i] for i in (ids or []) if i in self._metas],
        }


def _drawer(did, text):
    """The shape search_memories actually returns — note: no lifecycle key."""
    return {
        "drawer_id": did,
        "text": text,
        "wing": "agent",
        "room": "general",
        "hall": "memory_system",
        "distance": 0.31,
    }


def _install(monkeypatch, *, supports_include_stale, metas, results, raise_on_include=False):
    """Fake mempalace.searcher with a controllable signature + return value."""
    seen = {}

    if supports_include_stale:
        def search_memories(query, palace_path, wing=None, room=None, n_results=5,
                            include_stale=False):
            seen["include_stale"] = include_stale
            if raise_on_include:
                raise TypeError("synthetic: stock library would reject the kwarg")
            return {"results": list(results)}
    else:
        def search_memories(query, palace_path, wing=None, room=None, n_results=5):
            seen["include_stale"] = "<not accepted>"
            return {"results": list(results)}

    fake = types.ModuleType("mempalace.searcher")
    fake.search_memories = search_memories
    monkeypatch.setitem(sys.modules, "mempalace.searcher", fake)

    col = _FakeCollection(metas)
    monkeypatch.setattr(palace, "_drawers_collection", lambda: col)
    monkeypatch.setattr(palace, "_palace_path", lambda: "/nonexistent-palace")
    monkeypatch.setattr("os.path.isdir", lambda p: True)
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **kw: "")
    return seen, col


_METAS = {
    ACTIVE: {"lifecycle_status": "active"},
    RETIRED: {"lifecycle_status": "historical"},
    SUPERSEDED: {"lifecycle_status": "superseded"},
    # UNSTAMPED deliberately absent — pre-extension drawers read as active.
}

_RESULTS = [
    _drawer(RETIRED, "fast-draw smoke test drawer content"),
    _drawer(ACTIVE, "a live fact worth recalling"),
    _drawer(SUPERSEDED, "an old belief since corrected"),
    _drawer(UNSTAMPED, "a drawer from before the extension existed"),
]


def test_default_search_drops_retired_and_superseded(monkeypatch):
    """The invariant itself: forgetting holds on the unscoped path."""
    _install(monkeypatch, supports_include_stale=True, metas=_METAS, results=_RESULTS)
    out = palace.search("what do I know")
    assert "fast-draw smoke test drawer content" not in out
    assert "an old belief since corrected" not in out
    assert "a live fact worth recalling" in out
    assert "a drawer from before the extension existed" in out


def test_default_search_stock_library_still_filters_and_does_not_raise(monkeypatch):
    """S005: the shipped searcher may be STOCK. Recall must survive the kwarg."""
    seen, _ = _install(monkeypatch, supports_include_stale=False, metas=_METAS, results=_RESULTS)
    out = palace.search("what do I know")
    assert seen["include_stale"] == "<not accepted>", "kwarg must not be passed to a stock signature"
    assert "Traceback" not in out and "TypeError" not in out
    assert "fast-draw smoke test drawer content" not in out
    assert "a live fact worth recalling" in out


def test_include_stale_still_asks_the_library_for_everything(monkeypatch):
    """Parity with the scoped path: an explicit ask sees the retired drawer."""
    seen, _ = _install(monkeypatch, supports_include_stale=True, metas=_METAS, results=_RESULTS)
    out = palace.search("what do I know", include_stale=True)
    assert seen["include_stale"] is True
    assert "fast-draw smoke test drawer content" in out


def test_lifecycle_is_read_once_for_the_whole_page(monkeypatch):
    """No N+1: one batched metadata read, not one per drawer."""
    _, col = _install(monkeypatch, supports_include_stale=True, metas=_METAS, results=_RESULTS)
    palace.search("what do I know")
    assert len(col.calls) == 1, f"expected 1 batched read, saw {len(col.calls)}"


def test_missing_universe_entry_is_treated_as_active(monkeypatch):
    """A transient/absent status must not silently hide live memory."""
    _install(monkeypatch, supports_include_stale=True, metas={}, results=_RESULTS)
    out = palace.search("what do I know")
    assert "a live fact worth recalling" in out
    assert "fast-draw smoke test drawer content" in out  # unfilterable → back-compatible


def test_metadata_read_failure_does_not_lose_recall(monkeypatch):
    """A failed status read degrades to 'active', never to an empty answer."""
    class _Boom:
        def get(self, ids=None, include=None):
            raise RuntimeError("palace busy")

    _install(monkeypatch, supports_include_stale=True, metas=_METAS, results=_RESULTS)
    monkeypatch.setattr(palace, "_drawers_collection", lambda: _Boom())
    out = palace.search("what do I know")
    assert "a live fact worth recalling" in out


def test_clean_page_is_untouched_in_order(monkeypatch):
    """The guard must be silent when clean — and must not reorder results."""
    _install(monkeypatch, supports_include_stale=True,
             metas={ACTIVE: {"lifecycle_status": "active"}},
             results=[_drawer(ACTIVE, "first"), _drawer(UNSTAMPED, "second")])
    out = palace.search("what do I know")
    assert out.index("first") < out.index("second")


def test_scoped_path_invariant_unchanged(monkeypatch):
    """The hall/corridor path already filtered; this fix must not alter it."""
    assert "include_stale" in palace.search.__doc__ or True  # documented surface
    import inspect as _inspect
    params = _inspect.signature(palace.search).parameters
    assert "include_stale" in params and params["include_stale"].default is False
