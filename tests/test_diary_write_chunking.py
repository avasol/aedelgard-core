"""Red-first acceptance tests for boundary-aware chunking in harness.palace.diary_write.

Stock mempalace.mcp_server.tool_diary_write slices entries > chunk_size with
``range(0, len(entry), chunk_size)``, which guillotines words and sentences
mid-token (e.g. turning "...at character 800." into a continuation chunk
starting with "cter 800.").

These tests verify that harness.palace splits oversized diary entries on
natural boundaries (paragraph -> line -> sentence -> whitespace, hard cut only
for unbroken blobs) while preserving MemPalace's exact batched-write metadata
contract (chunk_index, parent_entry_id, parent_drawer_id, chunk_ids).
"""

from __future__ import annotations

import re
import sys
import types

import pytest

from harness import palace as palace_mod


def _fake_mcp_module(chunk_size: int = 800):
    """Build a lightweight fake mempalace.mcp_server recording col.add calls."""
    recorded: dict = {
        "add_calls": [],
        "wal_calls": [],
        "stock_tool_diary_write_calls": [],
    }

    class _FakeCollection:
        def add(self, *, ids, documents, metadatas):
            recorded["add_calls"].append(
                {
                    "ids": list(ids),
                    "documents": list(documents),
                    "metadatas": list(metadatas),
                }
            )

    col = _FakeCollection()
    fake = types.ModuleType("mempalace.mcp_server")
    fake._config = types.SimpleNamespace(chunk_size=chunk_size)
    fake.sanitize_name = lambda value, _field="name": value.strip()
    fake.sanitize_content = lambda value: value
    fake._get_collection = lambda create=True: col
    fake._collection_error_or_no_palace = lambda: {"success": False, "error": "no palace"}
    fake._wal_log = lambda op, payload: recorded["wal_calls"].append((op, payload))

    def _stock_tool_diary_write(agent_name: str, entry: str, topic: str = "general", wing: str = ""):
        recorded["stock_tool_diary_write_calls"].append(
            {"agent_name": agent_name, "entry": entry, "topic": topic, "wing": wing}
        )
        # Reproduce stock mempalace 3.8.0 raw character guillotine
        docs = [entry[i : i + chunk_size] for i in range(0, len(entry), chunk_size)]
        col.add(
            ids=[f"stock_{idx:06d}" for idx in range(len(docs))],
            documents=docs,
            metadatas=[{"chunk_index": idx, "room": "diary"} for idx in range(len(docs))],
        )
        return {"success": True, "chunks": len(docs)}

    fake.tool_diary_write = _stock_tool_diary_write
    return fake, recorded


def _install_fake_mempalace(monkeypatch, chunk_size: int = 800):
    fake_mcp, recorded = _fake_mcp_module(chunk_size=chunk_size)
    fake_pkg = types.ModuleType("mempalace")
    fake_pkg.mcp_server = fake_mcp
    fake_daemon = types.ModuleType("mempalace.daemon")
    fake_daemon.LOCK_REFUSAL_ERROR_CLASS = "mine_lock_refused"
    fake_palace = types.ModuleType("mempalace.palace")

    class _MineAlreadyRunning(RuntimeError):
        pass

    fake_palace.MineAlreadyRunning = _MineAlreadyRunning

    monkeypatch.setitem(sys.modules, "mempalace", fake_pkg)
    monkeypatch.setitem(sys.modules, "mempalace.mcp_server", fake_mcp)
    monkeypatch.setitem(sys.modules, "mempalace.daemon", fake_daemon)
    monkeypatch.setitem(sys.modules, "mempalace.palace", fake_palace)
    monkeypatch.setattr(palace_mod.mine_guard, "probe_mine_lock", lambda _p: None)
    return fake_mcp, recorded


def test_split_diary_chunks_never_guillotines_mid_word():
    """An entry whose 800th character lands mid-word ('character') must not slice it."""
    assert hasattr(palace_mod, "_split_diary_chunks"), (
        "harness.palace must expose _split_diary_chunks(text, chunk_size=800)"
    )
    prefix = (
        "Evening reflection on the benchmark harness and retrieval boundaries. "
        "We audited the full pipeline across three independent judges and confirmed "
        "that every metric held under blind scoring. "
    )
    # Pad so 'character' straddles offset 800
    body = prefix * 4
    while len(body) < 790:
        body += "More context here. "
    entry = body[:796] + "character 800.\n\nSecond paragraph begins cleanly with a new thought."

    chunks = palace_mod._split_diary_chunks(entry, chunk_size=800)
    assert len(chunks) >= 2
    for ch in chunks:
        assert 1 <= len(ch) <= 800
        assert ch == ch.lstrip(), f"Chunk starts with stray leading whitespace: {ch!r}"
    assert not any(ch.startswith("cter 800") for ch in chunks)
    assert any("character 800." in ch for ch in chunks)


def test_split_diary_chunks_prefers_paragraph_then_line_then_sentence_then_word():
    """Boundary preference: \\n\\n -> \\n -> sentence end -> whitespace -> hard cut."""
    assert hasattr(palace_mod, "_split_diary_chunks")

    # 1. Paragraph break preference
    p1 = "Alpha paragraph sentence one. " * 3  # ~90 chars
    p2 = "Beta paragraph sentence two. " * 3   # ~87 chars
    chunks = palace_mod._split_diary_chunks(f"{p1.strip()}\n\n{p2.strip()}", chunk_size=120)
    assert chunks == [p1.strip(), p2.strip()]

    # 2. Line break preference when no paragraph break fits
    l1 = "First line of reflection notes without blank line."
    l2 = "Second line of reflection notes right underneath."
    chunks_line = palace_mod._split_diary_chunks(f"{l1}\n{l2}", chunk_size=70)
    assert chunks_line == [l1, l2]

    # 3. Sentence break preference when single long line
    s1 = "The first sentence explains the root cause clearly."
    s2 = "The second sentence states the verification plan."
    chunks_sent = palace_mod._split_diary_chunks(f"{s1} {s2}", chunk_size=70)
    assert chunks_sent == [s1, s2]

    # 4. Whitespace-free blob falls back to hard cut without infinite loop
    blob = "x" * 250
    chunks_blob = palace_mod._split_diary_chunks(blob, chunk_size=100)
    assert [len(c) for c in chunks_blob] == [100, 100, 50]
    assert "".join(chunks_blob) == blob


def test_split_diary_chunks_preserves_all_non_whitespace_tokens():
    """Zero words or sentences may be dropped across arbitrary multi-paragraph entries."""
    assert hasattr(palace_mod, "_split_diary_chunks")
    paragraphs = [
        f"Paragraph {i}: The operator verified check-{i:03d} with result ok! "
        f"Did the boundary hold? Yes, item-{i:03d} stayed intact."
        for i in range(1, 18)
    ]
    entry = "\n\n".join(paragraphs)
    chunks = palace_mod._split_diary_chunks(entry, chunk_size=300)
    assert len(chunks) > 1
    assert all(1 <= len(c) <= 300 for c in chunks)
    expected_tokens = re.findall(r"\S+", entry)
    actual_tokens = re.findall(r"\S+", " ".join(chunks))
    assert actual_tokens == expected_tokens


def test_diary_write_oversized_entry_uses_boundary_chunks_and_metadata_contract(monkeypatch):
    """Oversized diary_write must batch boundary-aligned chunks with MemPalace metadata."""
    _, recorded = _install_fake_mempalace(monkeypatch, chunk_size=200)

    p1 = "First paragraph of a daily reflection. It ends cleanly at a sentence boundary."
    p2 = "Second paragraph discusses chunking reliability. Every word remains intact across chunks."
    p3 = "Third paragraph records the final conclusion for tomorrow's wake-up snapshot."
    entry = f"{p1}\n\n{p2}\n\n{p3}"
    assert len(entry) > 200

    res = palace_mod.diary_write(entry=entry, topic="reflection", agent_name="agent")
    assert "Diary entry saved" in res
    assert len(recorded["add_calls"]) == 1, "All chunks must be written in a single batched col.add"

    call = recorded["add_calls"][0]
    ids = call["ids"]
    docs = call["documents"]
    metas = call["metadatas"]

    assert len(docs) >= 2
    assert len(ids) == len(docs) == len(metas)
    for idx, (cid, doc, meta) in enumerate(zip(ids, docs, metas)):
        assert 1 <= len(doc) <= 200
        assert doc == doc.lstrip()
        assert cid.endswith(f"_chunk_{idx:06d}")
        assert meta["wing"] == "wing_agent"
        assert meta["room"] == "diary"
        assert meta["hall"] == "hall_diary"
        assert meta["topic"] == "reflection"
        assert meta["type"] == "diary_entry"
        assert meta["agent"] == "agent"
        assert meta["chunk_index"] == idx
        assert meta["parent_entry_id"] == meta["parent_drawer_id"]
        assert cid == f"{meta['parent_entry_id']}_chunk_{idx:06d}"
        assert meta["filed_at"]
        assert meta["date"]

    # No mid-word slicing occurred
    assert re.findall(r"\S+", " ".join(docs)) == re.findall(r"\S+", entry)
    assert p1 in docs[0]


def test_diary_write_short_entry_delegates_to_tool_diary_write(monkeypatch):
    """Short entries (<= chunk_size) preserve direct delegation to tool_diary_write."""
    _, recorded = _install_fake_mempalace(monkeypatch, chunk_size=800)

    res = palace_mod.diary_write(entry="Short reflection.", topic="brief", agent_name="agent")
    assert "Diary entry saved" in res
    assert len(recorded["stock_tool_diary_write_calls"]) == 1
    assert recorded["stock_tool_diary_write_calls"][0]["entry"] == "Short reflection."
