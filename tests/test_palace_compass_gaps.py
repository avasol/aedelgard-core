"""Red-first acceptance tests for Compass Gaps 1 & 2 in harness/palace.py."""
from __future__ import annotations

import asyncio
import re
from unittest.mock import patch

from harness import compass, palace


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _FakeCol:
    def __init__(self, *, query_res=None, get_res=None):
        self._query_res = query_res or {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}
        self._get_res = get_res or {"ids": [], "metadatas": []}
        self.query_calls = []
        self.get_calls = []

    def query(self, *, query_texts, n_results, include=None, where=None):
        self.query_calls.append({"query_texts": query_texts, "n_results": n_results, "where": where})
        ids = (self._query_res.get("ids") or [[]])[0][:n_results]
        docs = (self._query_res.get("documents") or [[]])[0][:n_results]
        metas = (self._query_res.get("metadatas") or [[]])[0][:n_results]
        dists = (self._query_res.get("distances") or [[]])[0][:n_results]
        return {"ids": [ids], "documents": [docs], "metadatas": [metas], "distances": [dists]}

    def get(self, *, ids, include=None):
        self.get_calls.append(list(ids))
        return self._get_res


def test_supersede_dry_run_shows_corridor_filters_inactive_and_keeps_closest_first(monkeypatch):
    """Gap 1: supersede_drawer dry-run must print [corridor=...] and drop non-active drawers
    when active candidates exist. Closeness orders the list: the corridor is a tag the mind
    reads, never a rank that could push a closer drawer in another corridor out of view."""
    col = _FakeCol(
        query_res={
            "ids": [["d_retired", "d_other", "d_active"]],
            "documents": [[
                "release gate checklist old retired copy",
                "release gate checklist for beta app",
                "release gate checklist for alpha app",
            ]],
            "metadatas": [[
                {"lifecycle_status": "historical", "corridor": "alpha_app"},
                {"lifecycle_status": "active", "corridor": "beta_app"},
                {"lifecycle_status": "active", "corridor": "alpha_app"},
            ]],
            "distances": [[0.10, 0.12, 0.25]],
        }
    )
    monkeypatch.setattr(palace, "_drawers_collection", lambda: col)
    monkeypatch.setattr(compass, "current", lambda: {"slug": "alpha_app", "name": "alpha-app"})

    out = _run(palace.supersede_drawer("release gate checklist", "updated checklist"))

    assert "[supersede DRY-RUN" in out
    assert "d_retired" not in out, f"inactive drawer should be filtered when active candidates exist:\n{out}"
    assert "[corridor=alpha_app]" in out
    assert "[corridor=beta_app]" in out
    assert out.index("d_other") < out.index("d_active"), (
        f"the closer match d_other (0.12) must rank ahead of d_active (0.25):\n{out}"
    )


def test_dry_run_never_drops_the_closest_match_for_its_corridor(monkeypatch):
    """Three weak matches in the open corridor must not push a much closer match
    filed under another corridor off the three-line candidate list."""
    ids = ["d_best", "d_a1", "d_a2", "d_a3"]
    col = _FakeCol(
        query_res={
            "ids": [ids],
            "documents": [["release gate checklist", "alpha notes 1", "alpha notes 2", "alpha notes 3"]],
            "metadatas": [[{"lifecycle_status": "active", "corridor": "beta_app"}]
                          + [{"lifecycle_status": "active", "corridor": "alpha_app"}] * 3],
            "distances": [[0.05, 0.60, 0.61, 0.62]],
        }
    )
    monkeypatch.setattr(palace, "_drawers_collection", lambda: col)
    monkeypatch.setattr(compass, "current", lambda: {"slug": "alpha_app", "name": "alpha-app"})

    out = _run(palace.retire_drawer("release gate checklist", "obsolete"))

    assert "d_best" in out and "[corridor=beta_app]" in out, out
    assert "d_a3" not in out, out


def test_retire_dry_run_shows_unscoped_corridor_and_falls_back_when_all_inactive(monkeypatch):
    """Gap 1: retire_drawer dry-run prints [corridor=unscoped] for unstamped drawers and
    still surfaces inactive candidates when no active candidates exist."""
    col = _FakeCol(
        query_res={
            "ids": [["d_old_1"]],
            "documents": [["legacy note without corridor"]],
            "metadatas": [[{"lifecycle_status": "superseded"}]],
            "distances": [[0.18]],
        }
    )
    monkeypatch.setattr(palace, "_drawers_collection", lambda: col)
    monkeypatch.setattr(compass, "current", lambda: None)

    out = _run(palace.retire_drawer("legacy note", "no longer needed"))

    assert "[retire DRY-RUN" in out
    assert "d_old_1" in out
    assert "[corridor=unscoped]" in out


def test_palace_search_scoped_header_and_drawer_show_corridor(tmp_path, monkeypatch):
    """Gap 2: scoped palace.search must include corridor=`...` in the search header and
    render the corridor marker on each drawer header while keeping tool_signals._HIT intact."""
    (tmp_path / "chroma.sqlite3").write_bytes(b"sqlite")
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path))
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **kw: "")

    import mempalace.backends.chroma as mc
    monkeypatch.setattr(
        mc,
        "hnsw_capacity_status",
        lambda _p, _c: {"status": "ok", "diverged": False, "sqlite_count": 50, "hnsw_count": 50},
    )

    class _RawCol:
        def query(self, query_texts, n_results, where=None):
            return {
                "ids": [["d1"]],
                "documents": [["alpha release checklist"]],
                "metadatas": [[{
                    "wing": "agent", "room": "notes", "hall": "general",
                    "corridor": "project_alpha", "lifecycle_status": "active",
                }]],
                "distances": [[0.20]],
            }

    class _WrapCol:
        _collection = _RawCol()

    class _Backend:
        def get_collection(self, _p, _c):
            return _WrapCol()

    monkeypatch.setattr(palace, "_shared_chroma_backend", lambda: _Backend())

    out = palace.search("release checklist", k=3, corridor="project-alpha")
    first_line = out.splitlines()[0]
    assert "corridor=`project-alpha`" in first_line, f"missing corridor in header: {first_line}"
    assert "🧭project_alpha" in out
    # Preserve harness/tool_signals.py _HIT pattern
    assert re.search(r"(?m)^### 1\. agent / notes / hall=general", out), f"header format broke _HIT:\n{out}"


def test_palace_search_unscoped_propagates_corridor_from_drop_inactive(tmp_path, monkeypatch):
    """Gap 2: unscoped palace.search must read corridor inside _drop_inactive's existing
    batched col.get() and display it on stamped drawers (while keeping unstamped drawers clean)."""
    col = _FakeCol(
        get_res={
            "ids": ["d_stamped", "d_plain"],
            "metadatas": [
                {"lifecycle_status": "active", "corridor": "project_beta"},
                {"lifecycle_status": "active"},
            ],
        }
    )

    def fake_search_memories(*, query, palace_path, wing=None, room=None, n_results=5, **_kw):
        return {
            "results": [
                {"drawer_id": "d_stamped", "text": "beta deployment note", "wing": "agent", "room": "ops", "hall": "deploy", "distance": 0.15},
                {"drawer_id": "d_plain", "text": "general note", "wing": "agent", "room": "notes", "hall": "general", "distance": 0.25},
            ]
        }

    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path))
    monkeypatch.setattr(palace, "_drawers_collection", lambda: col)
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **kw: "")

    with patch.dict("sys.modules", {"mempalace.searcher": type("M", (), {"search_memories": staticmethod(fake_search_memories)})()}):
        out = palace.search("deployment note", k=5, include_stale=False)

    assert len(col.get_calls) == 1, f"expected single batched col.get, got {len(col.get_calls)}"
    lines = out.splitlines()
    h1 = next(l for l in lines if l.startswith("### 1."))
    h2 = next(l for l in lines if l.startswith("### 2."))
    assert "🧭project_beta" in h1, f"expected corridor on stamped drawer header: {h1}"
    assert "🧭" not in h2, f"unstamped drawer header should not show corridor icon: {h2}"
