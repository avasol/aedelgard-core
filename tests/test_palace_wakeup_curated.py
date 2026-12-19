"""Acceptance tests for the curated SQLite Wake-Up L1 generator and path scoping.

Regression guards for the Wake-Up Ghost (four compounding defects):
1. Path scoping: _wake_up_file() must default to <MEMPALACE_PATH parent>/wake_up.md
   when PALACE_WAKE_UP_FILE is unset, keeping each body isolated inside its data_root
   rather than sharing ~/.mempalace/wake_up.md.
2. Recency (ORDER BY e.id DESC): build_curated_l1() must surface the newest active
   drawers rather than freezing at the oldest 2,000 rows.
3. Hygiene: excludes mempalace_closets, room='_registry', superseded/historical/
   stale/retired drawers, deduplicates by source_file, omits L0 identity.txt,
   and caps total output length.
4. Parity across both paths: in-process (_run_mempalace_direct / refresh_wake_up_cache)
   and worker subprocess (palace_worker.run) both use the curated L1 generator when
   chroma.sqlite3 exists, and MemoryManager.build_dynamic_text() injects it.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import palace  # noqa: E402
from harness.memory import MemoryManager  # noqa: E402


def _create_chroma_db(palace_dir: Path, rows: list[dict]) -> Path:
    """Create a minimal real Chroma SQLite schema populated with test drawers."""
    palace_dir.mkdir(parents=True, exist_ok=True)
    db_path = palace_dir / "chroma.sqlite3"
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE collections (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL
        );
        CREATE TABLE segments (
            id TEXT PRIMARY KEY,
            collection TEXT NOT NULL
        );
        CREATE TABLE embeddings (
            id INTEGER PRIMARY KEY,
            segment_id TEXT NOT NULL,
            embedding_id TEXT NOT NULL
        );
        CREATE TABLE embedding_metadata (
            id INTEGER NOT NULL,
            key TEXT NOT NULL,
            string_value TEXT,
            int_value INTEGER,
            float_value REAL,
            bool_value INTEGER
        );
        """
    )
    cur.execute("INSERT INTO collections (id, name) VALUES ('col-drawers', 'mempalace_drawers')")
    cur.execute("INSERT INTO collections (id, name) VALUES ('col-closets', 'mempalace_closets')")
    cur.execute("INSERT INTO segments (id, collection) VALUES ('seg-drawers', 'col-drawers')")
    cur.execute("INSERT INTO segments (id, collection) VALUES ('seg-closets', 'col-closets')")

    for idx, row in enumerate(rows, start=1):
        eid = row.get("id", idx)
        seg = "seg-closets" if row.get("collection") == "mempalace_closets" else "seg-drawers"
        emb_id = row.get("embedding_id", f"drawer_{eid}")
        cur.execute(
            "INSERT INTO embeddings (id, segment_id, embedding_id) VALUES (?, ?, ?)",
            (eid, seg, emb_id),
        )
        meta = {
            "chroma:document": row.get("doc", ""),
            "wing": row.get("wing", "agent"),
            "room": row.get("room", "general"),
        }
        for key in ("hall", "lifecycle_status", "status", "source_file", "origin", "corridor"):
            if key in row and row[key] is not None:
                meta[key] = row[key]
        for k, v in meta.items():
            cur.execute(
                "INSERT INTO embedding_metadata (id, key, string_value) VALUES (?, ?, ?)",
                (eid, k, str(v)),
            )

    conn.commit()
    conn.close()
    return db_path


def test_wake_up_file_scopes_to_data_root_sibling_of_mempalace_path(monkeypatch, tmp_path):
    """When PALACE_WAKE_UP_FILE is unset and MEMPALACE_PATH is set, wake_up.md lives beside palace/."""
    monkeypatch.delenv("PALACE_WAKE_UP_FILE", raising=False)
    palace_dir = tmp_path / "body_data" / "palace"
    monkeypatch.setenv("MEMPALACE_PATH", str(palace_dir))

    assert palace._wake_up_file() == tmp_path / "body_data" / "wake_up.md"


def test_wake_up_file_respects_explicit_env_and_legacy_fallback(monkeypatch, tmp_path):
    """Explicit PALACE_WAKE_UP_FILE wins; when both env vars are unset, legacy default applies."""
    custom = tmp_path / "custom_wake.md"
    monkeypatch.setenv("PALACE_WAKE_UP_FILE", str(custom))
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "other" / "palace"))
    assert palace._wake_up_file() == custom

    monkeypatch.delenv("PALACE_WAKE_UP_FILE", raising=False)
    monkeypatch.delenv("MEMPALACE_PATH", raising=False)
    assert palace._wake_up_file() == Path(palace.DEFAULT_WAKE_UP_FILE)


def test_curated_l1_surfaces_newest_active_drawers_and_filters_noise(tmp_path):
    """Curated L1 orders newest-first, strips agent frontmatter, and excludes noise."""
    from harness import palace_wakeup

    palace_dir = tmp_path / "palace"
    _create_chroma_db(
        palace_dir,
        [
            {
                "id": 1,
                "room": "general",
                "source_file": "old_october.md",
                "doc": "Ancient October memory that should be behind newer entries.",
            },
            {
                "id": 2500,
                "room": "_registry",
                "source_file": "registry_entry.md",
                "doc": "[registry] /tmp/archive/conversation_request_too_large.md",
            },
            {
                "id": 2501,
                "room": "decision",
                "lifecycle_status": "superseded",
                "source_file": "superseded_fact.md",
                "doc": "Superseded architecture choice that must never appear.",
            },
            {
                "id": 2502,
                "room": "decision",
                "lifecycle_status": "historical",
                "source_file": "retired_fact.md",
                "doc": "Retired historical note that must never appear.",
            },
            {
                "id": 2503,
                "collection": "mempalace_closets",
                "room": "general",
                "source_file": "closet_index.md",
                "doc": "closet summary|Alpha;Beta|2026-12-02:L1-L4|→drawer_agent_general_abc",
            },
            {
                "id": 2504,
                "room": "harness",
                "source_file": "shared_trim.md",
                "doc": "Earlier chunk from shared_trim that should be deduplicated.",
            },
            {
                "id": 2505,
                "room": "harness",
                "source_file": "shared_trim.md",
                "doc": "Newest chunk from shared_trim documenting streaming upload.",
            },
            {
                "id": 2506,
                "room": "decision",
                "wing": "agent",
                "lifecycle_status": "active",
                "source_file": "agent_add_newest.md",
                "doc": (
                    "# Agent-filed drawer\n\n"
                    "- filed: 2026-12-03T09-00-00\n"
                    "- wing: agent\n"
                    "- origin: decision\n\n"
                    "---\n"
                    "Shipped streaming uploader for backup archive generation."
                ),
            },
            {
                "id": 2507,
                "room": "notes",
                "wing": "other_wing",
                "source_file": "other_wing.md",
                "doc": "Separate wing note for wing-filter verification.",
            },
        ],
    )

    text = palace_wakeup.build_curated_l1(palace_dir)
    assert "Shipped streaming uploader for backup archive generation." in text
    # A deliberate (agent-filed) drawer is in view, so mined chunks stay out
    assert "Newest chunk from shared_trim" not in text
    assert "Ancient October memory" not in text
    # Noise exclusions
    assert "_registry" not in text
    assert "conversation_request_too_large" not in text
    assert "Superseded architecture choice" not in text
    assert "Retired historical note" not in text
    assert "→drawer_agent_general_abc" not in text
    # No L0 duplication or mempalace missing-identity stub
    assert "No identity configured" not in text
    assert "# Agent-filed drawer" not in text
    # With no deliberate drawer in view, mined chunks stand in: newest first,
    # deduplicated by source_file
    mined = palace_wakeup._render(
        [d for d in palace_wakeup._newest_drawers(palace_dir / "chroma.sqlite3", 400)
         if not palace_wakeup._deliberate(d)], None, 1600, 10)
    assert "Newest chunk from shared_trim documenting streaming upload." in mined
    assert "Earlier chunk from shared_trim" not in mined
    assert mined.index("Newest chunk") < mined.index("Ancient October memory")
    # Compact size cap
    assert len(text) <= 1600

    # Wing filter works
    wing_text = palace_wakeup.build_curated_l1(palace_dir, wing="other_wing")
    assert "Separate wing note for wing-filter verification." in wing_text
    assert "Shipped streaming uploader" not in wing_text


def test_refresh_and_memory_manager_end_to_end_without_env_override(monkeypatch, tmp_path):
    """refresh_wake_up_cache() writes <data_root>/wake_up.md and MemoryManager injects it."""
    data_root = tmp_path / "mind_home"
    palace_dir = data_root / "palace"
    cfg_dir = data_root / "config"
    mem_dir = data_root / "memory"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    mem_dir.mkdir(parents=True, exist_ok=True)

    _create_chroma_db(
        palace_dir,
        [
            {
                "id": 100,
                "room": "decision",
                "lifecycle_status": "active",
                "source_file": "fresh_decision.md",
                "doc": "Curated L1 fresh decision verified end to end.",
            },
        ],
    )

    monkeypatch.delenv("PALACE_WAKE_UP_FILE", raising=False)
    monkeypatch.setenv("MEMPALACE_PATH", str(palace_dir))
    monkeypatch.setenv("PALACE_WAKE_UP_INJECT", "1")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(palace, "drawer_count", lambda: 10)

    ok = asyncio.run(palace.refresh_wake_up_cache())
    assert ok is True

    expected_wake = data_root / "wake_up.md"
    assert expected_wake.is_file()
    assert "Curated L1 fresh decision verified end to end." in expected_wake.read_text(encoding="utf-8")

    mm = MemoryManager(config_dir=cfg_dir, memory_dir=mem_dir)
    dynamic = mm.build_dynamic_text()
    assert "# Memory Palace — Wake-Up" in dynamic
    assert "Curated L1 fresh decision verified end to end." in dynamic
    assert "No identity configured" not in dynamic


def test_palace_worker_uses_curated_l1_when_chroma_db_exists(tmp_path, capsys, monkeypatch):
    """palace_worker.run(['wake-up']) uses curated L1 on real palaces without calling mempalace CLI."""
    from harness import palace_worker

    palace_dir = tmp_path / "palace"
    _create_chroma_db(
        palace_dir,
        [
            {
                "id": 42,
                "room": "harness",
                "lifecycle_status": "active",
                "source_file": "worker_fresh.md",
                "doc": "Worker subprocess curated L1 output.",
            },
        ],
    )

    # Ensure mempalace.cli is never invoked on this path
    monkeypatch.setitem(sys.modules, "mempalace.cli", None)

    palace_worker.run({"args": ["wake-up"], "palace": str(palace_dir)})
    captured = capsys.readouterr()
    assert "Worker subprocess curated L1 output." in captured.out
    assert "No identity configured" not in captured.out


def test_curated_l1_drops_pill_lines_and_repeated_texts(tmp_path):
    """A pills-only drawer is buttons, not memory; one diary text filed under two
    rooms rides once (field: 4 of 9 L1 lines were pills, 2 were the same diary)."""
    from harness import palace_wakeup

    palace_dir = tmp_path / "palace"
    _create_chroma_db(
        palace_dir,
        [
            {"id": 10, "room": "general", "source_file": "a.md",
             "doc": "Diary: closed the garden month, two receipts wait for Tester."},
            {"id": 11, "room": "technical", "source_file": "b.md",
             "doc": "Diary:  closed the GARDEN month,  two receipts wait for Tester."},
            {"id": 12, "room": "general", "source_file": "c.md",
             "doc": "[[options: Release | Fix | Go UI-2]]"},
            {"id": 13, "room": "general", "source_file": "d.md",
             "doc": "**[[options: Yes | No]]**"},
            {"id": 14, "room": "general", "source_file": "e.md",
             "doc": "Patched the gate and ran the suite.\n\n[[options: Merge | Wait]]"},
        ],
    )

    text = palace_wakeup.build_curated_l1(palace_dir)
    lines = text.splitlines()[1:]
    assert "options:" not in text
    assert "- [general] Patched the gate and ran the suite." in lines
    assert sum("closed the" in line.lower() for line in lines) == 1
    assert "- [technical] Diary: closed the GARDEN month, two receipts wait for Tester." in lines
    assert len(lines) == 2


def test_curated_l1_prefers_deliberate_drawers_and_drops_fragments(tmp_path):
    """Tool results, the boot banner and mid-sentence chunks never ride L1;
    agent-filed and diary drawers lead it (field: 8 L1 lines, 5 fragments)."""
    from harness import palace_wakeup

    palace_dir = tmp_path / "palace"
    _create_chroma_db(palace_dir, [
        {"id": 1, "room": "general", "source_file": "a.md", "doc": "Whole sentence mined from a talk."},
        {"id": 2, "room": "general", "source_file": "b.md",
         "doc": "### tool_result (id=toolu_1) Logged to daily memory."},
        {"id": 3, "room": "general", "source_file": "c.md",
         "doc": "⟡ Tester is awake — Mind 1.30.0-mind · brain some-model"},
        {"id": 4, "room": "general", "source_file": "d.md", "doc": "och rena faktasvar till Kim ..."},
        {"id": 5, "room": "general", "source_file": "e.md", "doc": "19:48:** Body now runs ..."},
    ])
    text = palace_wakeup.build_curated_l1(palace_dir)
    assert text.splitlines()[1:] == ["- [general] Whole sentence mined from a talk."]

    palace_dir2 = tmp_path / "palace2"
    _create_chroma_db(palace_dir2, [
        {"id": 1, "room": "diary", "source_file": "x.md", "doc": "Closed the month."},
        {"id": 2, "room": "general", "source_file": "y.md", "doc": "Whole sentence mined from a talk."},
    ])
    import sqlite3
    con = sqlite3.connect(palace_dir2 / "chroma.sqlite3")
    con.execute("INSERT INTO embedding_metadata (id, key, string_value) VALUES (1, 'type', 'diary_entry')")
    con.commit()
    con.close()
    text2 = palace_wakeup.build_curated_l1(palace_dir2)
    assert text2.splitlines()[1:] == ["- [diary] Closed the month."]
