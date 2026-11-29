"""The palace instruments must read a palace larger than one SQL query allows.

RED-FIRST (I-022). A collection whose WHOLE-collection read raises the SQLite
bound-variable ceiling must still yield a taxonomy and a random drawer, because
the read is PAGED, never one giant query. Measured live 2026-11-04: at 135,222
embeddings `collection.get(include=["metadatas"])` raises
"too many SQL variables" while `get(limit=N, offset=M)` works.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class _Ceiling(Exception):
    """Mimics the ChromaDB/SQLite failure of a whole-collection read."""


class _BigCollection:
    """Duck-types the drawers collection: a WHOLE read raises the ceiling; a
    PAGED read works. Holds `n` drawers, all active."""

    def __init__(self, n=12, page_ceiling=None):
        self.n = n
        self._rows = [
            {"wing": "agent", "room": "general", "hall": "milestones",
             "topic": f"t{i}", "lifecycle_status": "active",
             "doc": f"drawer {i} text"}
            for i in range(n)
        ]

    def count(self):
        return self.n

    def get(self, ids=None, limit=None, offset=None, include=None):
        if ids is not None:
            want = set(ids)
            sel = [(f"id{i}", r) for i, r in enumerate(self._rows) if f"id{i}" in want]
            return {
                "ids": [i for i, _ in sel],
                "metadatas": [{k: v for k, v in r.items() if k != "doc"} for _, r in sel],
                "documents": [r["doc"] for _, r in sel],
            }
        if limit is None:
            # The whole-collection read: exactly the shipped failure.
            raise _Ceiling("too many SQL variables")
        off = offset or 0
        page = self._rows[off:off + limit]
        return {
            "ids": [f"id{i}" for i in range(off, off + len(page))],
            "metadatas": [{k: v for k, v in r.items() if k != "doc"} for r in page],
            "documents": [r["doc"] for r in page],
        }


def _patch_collection(monkeypatch, col):
    from harness import palace
    monkeypatch.setattr(palace, "_drawers_collection", lambda: col)


def test_taxonomy_reads_a_palace_above_the_sql_ceiling(tmp_path, monkeypatch):
    """The whole-collection read fails; the taxonomy must still be produced."""
    from harness import palace
    col = _BigCollection(n=12)
    _patch_collection(monkeypatch, col)
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path))
    out = palace.taxonomy()
    assert "too many SQL variables" not in out, out
    assert "12 drawers" in out, out
    assert "Wing `agent`" in out, out


def test_taxonomy_reads_every_page(tmp_path, monkeypatch):
    """Paging must accumulate; a palace spanning many pages is fully counted."""
    from harness import palace
    col = _BigCollection(n=7)
    _patch_collection(monkeypatch, col)
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path))
    monkeypatch.setattr(palace, "_META_PAGE", 3)  # force 3 pages over 7 rows
    out = palace.taxonomy()
    assert "7 drawers" in out, out


def test_taxonomy_no_palace_dir_still_names_itself(tmp_path, monkeypatch):
    from harness import palace
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path / "nope"))
    out = palace.taxonomy()
    assert "no palace at" in out, out


def test_random_drawer_survives_the_sql_ceiling(monkeypatch):
    """The dreaming stimulus must return a drawer, not None, above the ceiling."""
    from harness import palace
    col = _BigCollection(n=5)
    _patch_collection(monkeypatch, col)
    d = palace.random_drawer()
    assert d is not None, "random_drawer returned None above the SQL ceiling"
    assert d["room"] == "general"
    assert d["text"].startswith("drawer ")


def test_random_drawer_reads_every_page(monkeypatch):
    from harness import palace
    col = _BigCollection(n=7)
    _patch_collection(monkeypatch, col)
    monkeypatch.setattr(palace, "_META_PAGE", 2)  # 4 pages over 7 rows
    d = palace.random_drawer()
    assert d is not None
