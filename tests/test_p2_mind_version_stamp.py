"""P2 acceptance tests — mind_version stamped on journal lines and palace drawers.

Verifies one shared cached-per-process reader in harness/crier.py, top-level
mind_version on Journal.append, header + metadata mind_version on
palace.add_drawer, graceful degradation when .version is absent/unreadable,
and compatibility with legacy journal lines.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from harness import crier
from harness.journal import ConversationJournal as Journal


def test_p2_journal_append_stamps_mind_version(tmp_path: Path, monkeypatch):
    """9.9.9-mind in <data_root>/mind/.version appears on new journal lines."""
    mind_dir = tmp_path / "mind"
    mind_dir.mkdir(parents=True)
    (mind_dir / ".version").write_text("9.9.9-mind\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    crier.reset_mind_version_cache()

    j = Journal(tmp_path / "memory" / "journal")
    item = j.append("tower", "user", "hello versioned world")

    assert item.get("mind_version") == "9.9.9-mind"
    day = item["ts"][:10]
    rows = j.read_day(day)
    assert len(rows) == 1
    assert rows[0]["mind_version"] == "9.9.9-mind"


def test_p2_mind_version_read_once_per_process(tmp_path: Path, monkeypatch):
    """current_mind_version caches per process — no file read per append."""
    mind_dir = tmp_path / "mind"
    mind_dir.mkdir(parents=True)
    vf = mind_dir / ".version"
    vf.write_text("9.9.9-mind\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    crier.reset_mind_version_cache()

    real_read_text = Path.read_text
    reads = [0]

    def counting_read_text(self: Path, *args, **kwargs):
        if self.name == ".version":
            reads[0] += 1
        return real_read_text(self, *args, **kwargs)

    with patch.object(Path, "read_text", counting_read_text):
        j = Journal(tmp_path / "memory" / "journal")
        for idx in range(5):
            row = j.append("tower", "user", f"msg {idx}")
            assert row["mind_version"] == "9.9.9-mind"

    assert reads[0] == 1


def test_p2_missing_or_unreadable_version_still_succeeds(tmp_path: Path, monkeypatch):
    """Missing or unreadable .version returns '' and never breaks Journal.append."""
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    crier.reset_mind_version_cache()

    assert crier.current_mind_version() == ""
    j = Journal(tmp_path / "memory" / "journal")
    item = j.append("tower", "assistant", "still works without version file")
    assert item["content"] == "still works without version file"
    assert "mind_version" not in item or item["mind_version"] == ""

    # Unreadable path (directory where .version file expected)
    crier.reset_mind_version_cache()
    (tmp_path / "mind" / ".version").mkdir(parents=True)
    assert crier.current_mind_version() == ""


def test_p2_legacy_journal_lines_without_mind_version_load_and_search(tmp_path: Path, monkeypatch):
    """Legacy JSONL lines lacking mind_version still load and search normally."""
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    crier.reset_mind_version_cache()

    jdir = tmp_path / "memory" / "journal"
    jdir.mkdir(parents=True)
    legacy = {
        "id": "legacy0001",
        "ts": "2026-11-01T10:00:00Z",
        "channel": "tower",
        "role": "user",
        "content": "legacy compass phrase",
    }
    (jdir / "2026-11-01.jsonl").write_text(json.dumps(legacy) + "\n", encoding="utf-8")

    j = Journal(jdir)
    rows = j.read_day("2026-11-01")
    assert len(rows) == 1
    assert rows[0]["id"] == "legacy0001"
    assert "mind_version" not in rows[0]

    hits = j.search("legacy compass phrase")
    assert len(hits) == 1
    assert hits[0]["id"] == "legacy0001"


def test_p2_palace_add_drawer_writes_mind_version_header_and_metadata(
    tmp_path: Path, monkeypatch
):
    """palace.add_drawer writes mind_version to both the .md header and ChromaDB metadata."""
    from harness import palace

    mind_dir = tmp_path / "mind"
    mind_dir.mkdir(parents=True)
    (mind_dir / ".version").write_text("9.9.9-mind\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    crier.reset_mind_version_cache()

    archive_root = tmp_path / "archive"
    archive_root.mkdir(parents=True)

    stored: dict[str, dict] = {}

    class FakeCollection:
        def get(self, ids=None, where=None, include=None):
            if ids:
                found_ids = [i for i in ids if i in stored]
                return {"ids": found_ids, "metadatas": [stored[i] for i in found_ids]}
            return {"ids": [], "metadatas": []}

        def update(self, ids, metadatas):
            for i, m in zip(ids, metadatas):
                stored[i] = dict(m)

    fake_col = FakeCollection()

    def fake_mp_add_drawer(
        collection,
        wing,
        room,
        content,
        source_file,
        chunk_index=0,
        agent="agent-add",
        origin="observation",
        confidence=1.0,
        session_id=None,
    ):
        from mempalace.ids import make_drawer_id_from_chunk

        did = make_drawer_id_from_chunk(wing, room, source_file, chunk_index)
        stored[did] = {
            "wing": wing,
            "room": room,
            "source_file": source_file,
            "origin": origin,
            "confidence": confidence,
        }

    with (
        patch.object(palace, "_archive_root", return_value=archive_root),
        patch.object(palace, "_palace_path", return_value=str(tmp_path / "palace")),
        patch.object(palace, "_stamp_corridor_for_batch", return_value=0),
        patch.object(palace, "refresh_wake_up_cache", side_effect=lambda: asyncio.sleep(0)),
        patch("mempalace.palace.get_collection", return_value=fake_col),
        patch("mempalace.miner.add_drawer", side_effect=fake_mp_add_drawer),
    ):
        res = asyncio.run(
            palace.add_drawer(
                "A durable observation for P2 verification.",
                topic="p2-check",
                room="general",
            )
        )

    assert "refused" not in res.lower()
    md_files = list(archive_root.rglob("*.md"))
    assert len(md_files) == 1
    md_text = md_files[0].read_text(encoding="utf-8")
    assert "- mind_version: 9.9.9-mind" in md_text

    assert len(stored) == 1
    meta = next(iter(stored.values()))
    assert meta.get("mind_version") == "9.9.9-mind"
