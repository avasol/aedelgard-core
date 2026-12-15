"""Acceptance tests for /palace viewer warts:
1. Fast SQLite palace.taxonomy() (no Chroma scan, excludes 3.12 bookkeeping).
2. content_date vs filed_at drift guard in palace_map (rejects 2013-class outliers).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from harness import palace, palace_map as pm


def _build_chroma_db(palace_dir: Path, rows: list[tuple[str, dict]]) -> None:
    """Create a minimal real Chroma SQLite schema matching palace_map queries."""
    palace_dir.mkdir(parents=True, exist_ok=True)
    db_path = palace_dir / "chroma.sqlite3"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE collections (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE segments (id TEXT PRIMARY KEY, type TEXT, scope TEXT, collection TEXT);
        CREATE TABLE embeddings (id INTEGER PRIMARY KEY, segment_id TEXT, embedding_id TEXT);
        CREATE TABLE embedding_metadata (
            id INTEGER, key TEXT, string_value TEXT, int_value INTEGER, float_value REAL
        );
        INSERT INTO collections (id, name) VALUES ('c1', 'mempalace_drawers');
        INSERT INTO segments (id, type, scope, collection)
            VALUES ('s1', 'urn:chroma:segment/metadata/sqlite', 'METADATA', 'c1');
        """
    )
    for idx, (eid, meta) in enumerate(rows, start=1):
        conn.execute(
            "INSERT INTO embeddings (id, segment_id, embedding_id) VALUES (?, 's1', ?)",
            (idx, eid),
        )
        for k, v in meta.items():
            if isinstance(v, int):
                conn.execute(
                    "INSERT INTO embedding_metadata (id, key, int_value) VALUES (?, ?, ?)",
                    (idx, k, v),
                )
            elif isinstance(v, float):
                conn.execute(
                    "INSERT INTO embedding_metadata (id, key, float_value) VALUES (?, ?, ?)",
                    (idx, k, v),
                )
            else:
                conn.execute(
                    "INSERT INTO embedding_metadata (id, key, string_value) VALUES (?, ?, ?)",
                    (idx, k, str(v)),
                )
    conn.commit()
    conn.close()


# ── 1. Fast SQLite taxonomy ────────────────────────────────────────────────


def test_taxonomy_uses_fast_sqlite_without_opening_chroma(tmp_path, monkeypatch):
    """When chroma.sqlite3 exists, palace.taxonomy() aggregates via SQLite
    and never opens the Chroma client or scans iter_drawer_meta()."""
    _build_chroma_db(
        tmp_path,
        [
            ("d1", {"wing": "agent", "room": "general", "hall": "decisions"}),
            ("d2", {"wing": "agent", "room": "general", "hall": "decisions"}),
            ("d3", {"wing": "agent", "room": "harness", "hall": "problems"}),
            ("d4", {"wing": "ops", "room": "deploy"}),  # missing hall -> '?'
            # MemPalace 3.12 bookkeeping rows must be excluded
            ("_reg_wing_agent", {"wing": "agent", "room": "_registry", "hall": "general"}),
            ("d5", {"wing": "agent", "room": "general", "is_sentinel": "true"}),
        ],
    )
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path))

    def _boom():
        raise AssertionError("taxonomy() must use SQLite when chroma.sqlite3 exists")

    monkeypatch.setattr(palace, "_drawers_collection", _boom)

    out = palace.taxonomy()
    assert "**Palace taxonomy** — 4 drawers total" in out, out
    assert "- **Wing `agent`** (3 drawer(s)):" in out, out
    assert "    - room `general`: 2" in out, out
    assert "    - room `harness`: 1" in out, out
    assert "- **Wing `ops`** (1 drawer(s)):" in out, out
    assert "    - room `deploy`: 1" in out, out
    assert "  - `decisions`: 2" in out, out
    assert "  - `problems`: 1" in out, out
    assert "  - `?`: 1" in out, out
    assert "_registry" not in out, out


def test_taxonomy_counts_returns_none_when_no_sqlite(tmp_path):
    """taxonomy_counts() returns None when chroma.sqlite3 is absent so callers
    can fall back to mocked collections."""
    assert pm.taxonomy_counts(str(tmp_path)) is None


def test_taxonomy_empty_sqlite_returns_palace_is_empty(tmp_path, monkeypatch):
    _build_chroma_db(tmp_path, [])
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path))
    monkeypatch.setattr(
        palace,
        "_drawers_collection",
        lambda: (_ for _ in ()).throw(AssertionError("should not open Chroma")),
    )
    assert palace.taxonomy() == "Palace is empty."


# ── 2. content_date vs filed_at drift guard ────────────────────────────────


def test_date_of_rejects_stale_and_future_content_date_against_filed_at():
    """A 2013-01-04 version-slug content_date on a 2026-11-27 drawer (or a
    far-future content_date) must fall back to filed_at."""
    # Live bug: 1-4-13 slug parsed as 2013-01-04 on a 2026-11-27 drawer
    assert pm._date_of({
        "content_date": "2013-01-04",
        "filed_at": "2026-11-27T17:09:33.931484",
    }) == "2026-11-27"

    # Far-future bogus content_date (e.g. 2031 on a 2026 drawer)
    assert pm._date_of({
        "content_date": "2031-05-01",
        "filed_at": "2026-11-27T17:09:33",
    }) == "2026-11-27"

    # Plausible recent back-dated content_date still wins over filed_at
    assert pm._date_of({
        "content_date": "2026-02-11",
        "filed_at": "2026-03-20T10:00:00",
    }) == "2026-02-11"

    # Multi-year archive within 5 years of filed_at still wins
    assert pm._date_of({
        "content_date": "2022-06-15",
        "filed_at": "2026-11-27T10:00:00",
    }) == "2022-06-15"

    # No filed_at present: plausible year still works
    assert pm._date_of({"content_date": "2018-09-01"}) == "2018-09-01"


def test_sql_corridors_corridor_and_timeline_ignore_2013_drift_outlier(tmp_path):
    """End-to-end SQL check: a 2026-11-27 drawer with bogus content_date=2013-01-04
    must not stretch /api/palace/corridors, /api/palace/corridor, or /api/palace/timeline."""
    _build_chroma_db(
        tmp_path,
        [
            (
                "slug-2013",
                {
                    "wing": "agent",
                    "room": "general",
                    "hall": "memory_system",
                    "corridor": "alpha",
                    "filed_at": "2026-11-27T17:09:33.931484",
                    "content_date": "2013-01-04",
                    "chroma:document": "Commit test-consent-card-render-1-4-13",
                },
            ),
            (
                "future-2031",
                {
                    "wing": "agent",
                    "room": "general",
                    "hall": "memory_system",
                    "corridor": "alpha",
                    "filed_at": "2026-11-20T09:00:00",
                    "content_date": "2031-08-08",
                    "chroma:document": "Future version slug",
                },
            ),
            (
                "normal-nov",
                {
                    "wing": "agent",
                    "room": "general",
                    "hall": "memory_system",
                    "corridor": "alpha",
                    "filed_at": "2026-11-28T12:00:00",
                    "content_date": "2026-11-25",
                    "chroma:document": "Normal drawer",
                },
            ),
            (
                "no-filed-at",
                {
                    "wing": "agent",
                    "room": "general",
                    "hall": "memory_system",
                    "corridor": "alpha",
                    "content_date": "2026-11-22",
                    "chroma:document": "Content date without filed_at",
                },
            ),
        ],
    )

    cors = pm.corridors(str(tmp_path))
    assert len(cors) == 1
    assert cors[0]["name"] == "alpha"
    assert cors[0]["first"] == "2026-11-20", cors[0]
    assert cors[0]["last"] == "2026-11-27", cors[0]

    cor = pm.corridor(str(tmp_path), "alpha")
    got = [(d["id"], d["date"]) for d in cor["drawers"]]
    assert got == [
        ("future-2031", "2026-11-20"),
        ("no-filed-at", "2026-11-22"),
        ("normal-nov", "2026-11-25"),
        ("slug-2013", "2026-11-27"),
    ], got

    tl = pm.timeline(str(tmp_path))
    assert tl["months"] == ["2026-11"], tl["months"]

    rm = pm.room(str(tmp_path), "agent", "general")
    rm_dates = {d["id"]: d["date"] for d in rm["drawers"]}
    assert rm_dates == {
        "future-2031": "2026-11-20",
        "no-filed-at": "2026-11-22",
        "normal-nov": "2026-11-25",
        "slug-2013": "2026-11-27",
    }, rm_dates
