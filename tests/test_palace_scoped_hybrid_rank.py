"""Acceptance tests for scoped (corridor / hall) hybrid BM25 + vector ranking in harness/palace.py."""
from __future__ import annotations

import types
from unittest.mock import patch

from harness import palace


def _install_healthy_chroma(monkeypatch, tmp_path, query_fn):
    """Wire a minimal healthy Chroma mock into harness.palace for scoped search."""
    (tmp_path / "chroma.sqlite3").write_bytes(b"sqlite")
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path))
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **kw: "")

    import mempalace.backends.chroma as mc
    monkeypatch.setattr(
        mc,
        "hnsw_capacity_status",
        lambda _p, _c: {"status": "ok", "diverged": False, "sqlite_count": 100, "hnsw_count": 100},
    )

    class _RawCol:
        def query(self, query_texts, n_results, where=None):
            return query_fn(query_texts=query_texts, n_results=n_results, where=where)

    class _WrapCol:
        _collection = _RawCol()

    class _Backend:
        def get_collection(self, _p, _c):
            return _WrapCol()

    monkeypatch.setattr(palace, "_shared_chroma_backend", lambda: _Backend())


def test_scoped_corridor_search_widens_pool_for_hybrid_ranking(tmp_path, monkeypatch):
    """Scoped corridor search must over-fetch min(fetch_n * 3, 200) candidates
    before _hybrid_rank so BM25 can rescue keyword-dense drawers ranked beyond fetch_n."""
    seen_n: list[int] = []

    def fake_query(*, query_texts, n_results, where=None):
        seen_n.append(n_results)
        return {
            "ids": [["d1"]],
            "documents": [["alpha signal"]],
            "metadatas": [[{"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha"}]],
            "distances": [[0.2]],
        }

    _install_healthy_chroma(monkeypatch, tmp_path, fake_query)

    palace.search("alpha signal", k=5, corridor="project-alpha", include_stale=False)
    # k=5 -> fetch_n=15 -> scoped_pool=min(15*3, 200)=45
    assert seen_n[-1] == 45, f"expected scoped_pool=45 for k=5, got {seen_n[-1]}"

    palace.search("alpha signal", k=20, corridor="project-alpha", include_stale=False)
    # k=20 -> fetch_n=60 -> scoped_pool=min(60*3, 200)=180
    assert seen_n[-1] == 180, f"expected scoped_pool=180 for k=20, got {seen_n[-1]}"

    palace.search("alpha signal", k=5, corridor="project-alpha", include_stale=True)
    # include_stale=True -> fetch_n=5 -> scoped_pool=min(5*3, 200)=15
    assert seen_n[-1] == 15, f"expected scoped_pool=15 for k=5 include_stale=True, got {seen_n[-1]}"


def test_scoped_corridor_search_applies_hybrid_rank_promoting_keyword_match(tmp_path, monkeypatch):
    """A keyword-dense drawer at vector rank 18 (beyond old fetch_n=15) must be
    fetched in the widened pool and promoted to rank #1 by _hybrid_rank."""
    ids = [f"generic_{i}" for i in range(18)] + ["target_keyword_drawer"]
    docs = [f"routine background summary entry number {i}" for i in range(18)] + [
        "benchmark pilot audit probes hist turn_cap_hit verdict summary"
    ]
    metas = [
        {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha", "lifecycle_status": "active"}
        for _ in range(19)
    ]
    dists = [0.40 + 0.002 * i for i in range(18)] + [0.47]

    def fake_query(*, query_texts, n_results, where=None):
        return {
            "ids": [ids[:n_results]],
            "documents": [docs[:n_results]],
            "metadatas": [metas[:n_results]],
            "distances": [dists[:n_results]],
        }

    _install_healthy_chroma(monkeypatch, tmp_path, fake_query)

    out = palace.search("benchmark pilot audit probes hist turn_cap_hit", k=5, corridor="project-alpha")
    assert "benchmark pilot audit probes hist turn_cap_hit verdict summary" in out
    # Must be promoted to #1 (before any routine background summary)
    pos_target = out.index("benchmark pilot audit probes hist turn_cap_hit verdict summary")
    pos_generic = out.index("routine background summary")
    assert pos_target < pos_generic, f"expected keyword-dense drawer at rank #1, got:\n{out}"


def test_scoped_corridor_search_uses_authored_at_and_filed_at_tie_break(tmp_path, monkeypatch):
    """Equal hybrid scores must break ties toward the newer authored_at (or filed_at fallback)."""
    def fake_query_authored(*, query_texts, n_results, where=None):
        return {
            "ids": [["older_id", "newer_id"]],
            "documents": [
                ["shared token alpha marker OLD_TAG", "shared token alpha marker NEW_TAG"],
            ],
            "metadatas": [[
                {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha",
                 "authored_at": "2026-01-15T09:00:00"},
                {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha",
                 "authored_at": "2026-12-09T20:00:00"},
            ]],
            "distances": [[0.35, 0.35]],
        }

    _install_healthy_chroma(monkeypatch, tmp_path, fake_query_authored)
    out = palace.search("shared token alpha", k=2, corridor="project-alpha")
    assert out.index("NEW_TAG") < out.index("OLD_TAG"), f"expected newer authored_at first:\n{out}"

    def fake_query_filed(*, query_texts, n_results, where=None):
        return {
            "ids": [["older_filed", "newer_filed"]],
            "documents": [
                ["shared token beta marker OLD_FILED", "shared token beta marker NEW_FILED"],
            ],
            "metadatas": [[
                {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha",
                 "filed_at": "2026-02-01T08:00:00"},
                {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha",
                 "filed_at": "2026-12-09T21:00:00"},
            ]],
            "distances": [[0.35, 0.35]],
        }

    _install_healthy_chroma(monkeypatch, tmp_path, fake_query_filed)
    out2 = palace.search("shared token beta", k=2, corridor="project-alpha")
    assert out2.index("NEW_FILED") < out2.index("OLD_FILED"), f"expected newer filed_at first:\n{out2}"


def test_scoped_corridor_search_filters_inactive_before_hybrid_rank(tmp_path, monkeypatch):
    """Superseded/retired drawers must be dropped before _hybrid_rank runs."""
    def fake_query(*, query_texts, n_results, where=None):
        return {
            "ids": [["sup_1", "act_1"]],
            "documents": [[
                "exact needle phrase alpha superseded record",
                "exact needle phrase alpha active record",
            ]],
            "metadatas": [[
                {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha",
                 "lifecycle_status": "superseded"},
                {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha",
                 "lifecycle_status": "active"},
            ]],
            "distances": [[0.10, 0.30]],
        }

    _install_healthy_chroma(monkeypatch, tmp_path, fake_query)
    out = palace.search("exact needle phrase alpha", k=5, corridor="project-alpha", include_stale=False)
    assert "active record" in out
    assert "superseded record" not in out


def test_scoped_corridor_search_degrades_gracefully_when_hybrid_rank_missing(tmp_path, monkeypatch):
    """If a bundled mempalace.searcher lacks _hybrid_rank, scoped search must still succeed."""
    def fake_query(*, query_texts, n_results, where=None):
        return {
            "ids": [["d1", "d2"]],
            "documents": [["first vector hit", "second vector hit"]],
            "metadatas": [[
                {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha"},
                {"wing": "agent", "room": "notes", "hall": "general", "corridor": "project_alpha"},
            ]],
            "distances": [[0.20, 0.30]],
        }

    _install_healthy_chroma(monkeypatch, tmp_path, fake_query)
    stub_searcher = types.ModuleType("mempalace.searcher")
    with patch.dict("sys.modules", {"mempalace.searcher": stub_searcher}):
        out = palace.search("vector hit", k=2, corridor="project-alpha")

    assert "first vector hit" in out
    assert "second vector hit" in out
    assert "[palace error]" not in out


def test_scoped_hall_search_also_applies_hybrid_rank(tmp_path, monkeypatch):
    """Scoped hall= searches share the direct Chroma path and must also apply _hybrid_rank."""
    ids = [f"h_gen_{i}" for i in range(16)] + ["h_target"]
    docs = [f"generic architecture note {i}" for i in range(16)] + [
        "quorum consensus failover latch specification"
    ]
    metas = [
        {"wing": "agent", "room": "architecture", "hall": "architecture", "lifecycle_status": "active"}
        for _ in range(17)
    ]
    dists = [0.40 + 0.002 * i for i in range(16)] + [0.46]

    def fake_query(*, query_texts, n_results, where=None):
        return {
            "ids": [ids[:n_results]],
            "documents": [docs[:n_results]],
            "metadatas": [metas[:n_results]],
            "distances": [dists[:n_results]],
        }

    _install_healthy_chroma(monkeypatch, tmp_path, fake_query)
    out = palace.search("quorum consensus failover latch", k=5, hall="architecture")
    assert "quorum consensus failover latch specification" in out
    assert out.index("quorum consensus failover latch specification") < out.index("generic architecture note")
