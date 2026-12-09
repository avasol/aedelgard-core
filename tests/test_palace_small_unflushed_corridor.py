"""Scoped palace search (corridor/hall) must work on fresh/small Chroma palaces
whose HNSW metadata pickle has not flushed yet, while still failing closed on
unreadable palaces or large palaces with missing HNSW metadata (#1222 guard).
"""
from __future__ import annotations

import chromadb

from harness import palace


def test_small_unflushed_real_chroma_palace_allows_corridor_search(
    tmp_path, monkeypatch
) -> None:
    """Real Chroma 1.5.x palace with 5 drawers (unflushed HNSW pickle) must
    return matching corridor-scoped drawers instead of '[palace error]'.
    """
    store = tmp_path / "palace"
    store.mkdir()
    client = chromadb.PersistentClient(path=str(store))
    col = client.get_or_create_collection("mempalace_drawers")
    col.add(
        ids=["d1", "d2"],
        documents=[
            "Active TLS cert pinning policy identifier is planing-906.",
            "Unrelated beta corridor note about backup schedules.",
        ],
        metadatas=[
            {"corridor": "alpha", "wing": "agent", "room": "general", "lifecycle_status": "active"},
            {"corridor": "beta", "wing": "agent", "room": "general", "lifecycle_status": "active"},
        ],
    )

    monkeypatch.setattr(palace, "_palace_path", lambda: str(store))
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **kw: "")

    out = palace.search("TLS cert pinning policy identifier", corridor="alpha")
    assert "[palace error]" not in out.lower(), f"unexpected refusal on small fresh palace: {out!r}"
    assert "planing-906" in out
    assert "Unrelated beta corridor note" not in out


def test_unflushed_small_verdict_allows_vector_search(tmp_path, monkeypatch) -> None:
    """Unit test: status='unknown', diverged=False with valid segment_id,
    small sqlite_count (<=2000), and hnsw_count=None proceeds to vector search.
    """
    store = tmp_path / "palace"
    store.mkdir()
    monkeypatch.setattr(palace, "_palace_path", lambda: str(store))
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **kw: "")

    from mempalace.backends import chroma

    monkeypatch.setattr(
        chroma,
        "hnsw_capacity_status",
        lambda *a, **kw: {
            "segment_id": "seg-uuid-1234",
            "sqlite_count": 20,
            "hnsw_count": None,
            "divergence": None,
            "diverged": False,
            "status": "unknown",
            "message": "HNSW capacity unavailable: metadata has not been flushed; leaving vector search enabled",
            "hnsw_metadata_age_seconds": None,
        },
    )
    called = {"query": False}

    def _fake_query(_backend, _heal, _path, _query, _fetch_n, where):
        called["query"] = True
        assert where == {"corridor": "alpha"}
        return {
            "ids": [["d1"]],
            "documents": [["Policy token is amber-42"]],
            "metadatas": [[{"corridor": "alpha", "wing": "agent", "room": "general", "lifecycle_status": "active"}]],
            "distances": [[0.12]],
        }

    monkeypatch.setattr(palace, "query_collection_with_orphan_heal", _fake_query)
    out = palace.search("Policy token", corridor="alpha")
    assert called["query"] is True
    assert "[palace error]" not in out.lower()
    assert "amber-42" in out


def test_large_palace_missing_hnsw_pickle_still_fails_closed(tmp_path, monkeypatch) -> None:
    """#1222 guard: if sqlite_count > 2000 and hnsw_count is None, status='unknown'
    must still fail closed and never touch the vector index.
    """
    store = tmp_path / "palace"
    store.mkdir()
    monkeypatch.setattr(palace, "_palace_path", lambda: str(store))

    from mempalace.backends import chroma

    monkeypatch.setattr(
        chroma,
        "hnsw_capacity_status",
        lambda *a, **kw: {
            "segment_id": "seg-uuid-big",
            "sqlite_count": 5000,
            "hnsw_count": None,
            "divergence": None,
            "diverged": False,
            "status": "unknown",
            "message": "HNSW capacity unavailable: metadata has not been flushed",
        },
    )
    out = palace.search("Policy token", corridor="alpha")
    assert "[palace error]" in out.lower()
    assert "cannot search" in out.lower()
