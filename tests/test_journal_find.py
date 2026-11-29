"""J1 — THE EXACT WORD (docs/SPEC_convoy8.md, J1)."""
import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import journal_index as ji


def _item(i, content, ts, channel="tower", role="user"):
    return {"id": f"id{i:04d}", "ts": ts, "channel": channel, "role": role, "content": content}


def _write(root, day, items, tail=""):
    d = Path(root) / "memory" / "journal"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{day}.jsonl"
    with open(p, "a", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
        f.write(tail)
    return p


def _seed(root):
    _write(root, "2026-10-24", [
        _item(1, "the white tree of Nimloth", "2026-10-24T09:00:00+00:00"),
        _item(2, "release the tide please", "2026-10-24T10:00:00+00:00", role="assistant"),
    ])
    _write(root, "2026-10-25", [
        _item(3, "Release and restart.", "2026-10-25T11:27:00+00:00"),
        _item(4, "drone tide stalled", "2026-10-25T12:00:00+00:00", channel="discord"),
    ])
    _write(root, "2026-10-26", [
        _item(5, "release the card and the helm", "2026-10-26T19:00:00+00:00"),
    ])


# ── store ────────────────────────────────────────────────────────────────

def test_sync_indexes_and_is_incremental(tmp_path):
    _seed(tmp_path)
    assert ji.sync(tmp_path) == 5
    assert ji.sync(tmp_path) == 0
    _write(tmp_path, "2026-10-26", [_item(6, "one more word", "2026-10-26T19:05:00+00:00")])
    assert ji.sync(tmp_path) == 1
    assert (tmp_path / "local" / "journal_fts.sqlite3").exists()


def test_partial_line_waits(tmp_path):
    _seed(tmp_path)
    p = _write(tmp_path, "2026-10-26", [], tail='{"id": "half", "ts": "2026-10-26T20:00')
    assert ji.sync(tmp_path) == 5
    assert all(h["id"] != "half" for h in ji.search(tmp_path, "half"))
    with open(p, "a", encoding="utf-8") as f:
        f.write(':00+00:00", "channel": "tower", "role": "user", "content": "halfling word"}\n')
    assert ji.sync(tmp_path) == 1
    assert [h["id"] for h in ji.search(tmp_path, "halfling")] == ["half"]


def test_shrunk_file_is_reindexed(tmp_path):
    _seed(tmp_path)
    ji.sync(tmp_path)
    p = tmp_path / "memory" / "journal" / "2026-10-24.jsonl"
    p.write_text(json.dumps(_item(9, "rewritten mallorn", "2026-10-24T08:00:00+00:00")) + "\n")
    ji.sync(tmp_path)
    assert ji.search(tmp_path, "Nimloth") == []
    assert [h["id"] for h in ji.search(tmp_path, "mallorn")] == ["id0009"]


def test_bad_json_line_is_skipped(tmp_path):
    _seed(tmp_path)
    _write(tmp_path, "2026-10-26", [], tail="this is not json\n")
    _write(tmp_path, "2026-10-26", [_item(7, "after the junk", "2026-10-26T21:00:00+00:00")])
    ji.sync(tmp_path)
    assert [h["id"] for h in ji.search(tmp_path, "junk")] == ["id0007"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits")
def test_store_is_private(tmp_path):
    _seed(tmp_path)
    ji.sync(tmp_path)
    assert os.stat(tmp_path / "local" / "journal_fts.sqlite3").st_mode & 0o777 == 0o600


def test_store_is_not_part_of_the_mind(tmp_path):
    from harness import mind_sync
    _seed(tmp_path)
    ji.sync(tmp_path)
    rels = [rel.as_posix() for _f, rel in mind_sync.iter_mind_files(tmp_path)]
    assert any(r.startswith("memory/journal/") for r in rels)
    assert not any(r.startswith("local/") for r in rels)


def test_blocks_index_text_only_never_base64(tmp_path):
    blocks = [{"type": "text", "text": "look at this palantir"},
              {"type": "image", "source": {"type": "base64", "data": "QUJDREVGR0hJSktMTU5PUFFSU1RVVldY"}}]
    _write(tmp_path, "2026-10-26", [_item(8, json.dumps(blocks), "2026-10-26T10:00:00+00:00")])
    hits = ji.search(tmp_path, "palantir")
    assert [h["id"] for h in hits] == ["id0008"]
    assert "QUJDREVG" not in hits[0]["snippet"]
    assert ji.search(tmp_path, "QUJDREVGR0hJSktMTU5PUFFSU1RVVldY") == []


# ── search ───────────────────────────────────────────────────────────────

def test_search_newest_first_and_shape(tmp_path):
    _seed(tmp_path)
    hits = ji.search(tmp_path, "release")
    assert [h["id"] for h in hits] == ["id0005", "id0003", "id0002"]
    assert set(hits[0]) >= {"id", "ts", "channel", "role", "snippet"}
    assert "release" in hits[0]["snippet"].lower() and len(hits[0]["snippet"]) <= 300


def test_words_vs_exact_phrase(tmp_path):
    _seed(tmp_path)
    assert {h["id"] for h in ji.search(tmp_path, "release tide")} == {"id0002"}
    assert [h["id"] for h in ji.search(tmp_path, '"the card and the helm"')] == ["id0005"]
    assert ji.search(tmp_path, '"helm the card"') == []


def test_hostile_syntax_never_raises(tmp_path):
    _seed(tmp_path)
    for q in ['"', 'tide*', 'col:on', '-release', 'AND', 'NEAR(', "it's", '((', '"unterminated']:
        assert isinstance(ji.search(tmp_path, q), list)
    assert ji.search(tmp_path, "   ") == []


def test_filters(tmp_path):
    _seed(tmp_path)
    assert [h["id"] for h in ji.search(tmp_path, "tide", channel="discord")] == ["id0004"]
    assert [h["id"] for h in ji.search(tmp_path, "release", role="assistant")] == ["id0002"]
    assert [h["id"] for h in ji.search(tmp_path, "release", since="2026-10-25")] == ["id0005", "id0003"]
    assert [h["id"] for h in ji.search(tmp_path, "release", until="2026-10-25")] == ["id0003", "id0002"]
    assert [h["id"] for h in ji.search(tmp_path, "release", since="2026-10-25", until="2026-10-25")] == ["id0003"]


def test_limit_clamped(tmp_path):
    items = [_item(i, f"mithril {i}", f"2026-10-26T10:{i // 60:02d}:{i % 60:02d}+00:00") for i in range(130)]
    _write(tmp_path, "2026-10-26", items)
    assert len(ji.search(tmp_path, "mithril", limit=5)) == 5
    assert len(ji.search(tmp_path, "mithril", limit=0)) == 1
    assert len(ji.search(tmp_path, "mithril", limit=1000)) == 100
    assert len(ji.search(tmp_path, "mithril")) == 20


def test_falls_back_without_fts(tmp_path, monkeypatch):
    _seed(tmp_path)

    def boom(*a, **k):
        raise sqlite3.OperationalError("no such module: fts5")

    monkeypatch.setattr(ji.sqlite3, "connect", boom)
    hits = ji.search(tmp_path, "release", since="2026-10-25")
    assert [h["id"] for h in hits] == ["id0005", "id0003"]
    assert set(hits[0]) >= {"id", "ts", "channel", "role", "snippet"}


def test_corrupt_store_never_raises(tmp_path):
    _seed(tmp_path)
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "journal_fts.sqlite3").write_bytes(b"not a database at all" * 50)
    hits = ji.search(tmp_path, "Nimloth")
    assert [h["id"] for h in hits] == ["id0001"]


def test_no_journal_is_empty(tmp_path):
    assert ji.search(tmp_path, "anything") == []
    assert ji.sync(tmp_path) == 0


# ── tool ─────────────────────────────────────────────────────────────────

def test_tool_defined():
    from harness import tools
    names = [t["name"] for t in tools.visible_tool_definitions()]
    assert "journal_find" in names
    d = next(t for t in tools.TOOL_DEFINITIONS if t["name"] == "journal_find")
    assert d["input_schema"]["required"] == ["query"]
    assert set(d["input_schema"]["properties"]) >= {"query", "channel", "role", "since", "until", "limit"}
    desc = d["description"].lower()
    assert "journal" in desc and "exact" in desc and "palace" in desc


def test_tool_executes(tmp_path):
    from harness import tools
    _seed(tmp_path)
    mm = SimpleNamespace(memory_dir=str(tmp_path / "memory"))
    out = asyncio.run(tools.execute_tool("journal_find", {"query": "tide", "channel": "discord"},
                                         memory_manager=mm))
    lines = out.splitlines()
    assert lines[0].startswith("1 hit")
    assert lines[1].startswith("2026-10-25T12:00:00 · discord · user · id0004: ")
    out = asyncio.run(tools.execute_tool("journal_find", {"query": "zzzqqq"}, memory_manager=mm))
    assert "0 hit" in out or "no hit" in out.lower()


def test_tool_snippet_is_one_line(tmp_path):
    from harness import tools
    _write(tmp_path, "2026-10-26", [_item(1, "first line\nsecond lembas line\nthird", "2026-10-26T10:00:00+00:00")])
    mm = SimpleNamespace(memory_dir=str(tmp_path / "memory"))
    out = asyncio.run(tools.execute_tool("journal_find", {"query": "lembas"}, memory_manager=mm))
    assert len(out.splitlines()) == 2
