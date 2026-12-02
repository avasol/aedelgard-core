"""Acceptance tests for Layer A: schema-driven tool input coercion.

Covers OpenAI-family and compatible-router models that occasionally emit
numeric or boolean tool arguments as JSON strings (e.g. ``{"k": "5"}``).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from harness import palace, tools
from harness.tools import execute_tool


def _make_memory_mgr(tmp_path: Path):
    mem_dir = tmp_path / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    return MagicMock(memory_dir=str(mem_dir))


def test_palace_search_coerces_string_k_to_int(monkeypatch, tmp_path):
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return "hit-1"

    monkeypatch.setattr(palace, "search", fake_search)
    res = asyncio.run(
        execute_tool("palace_search", {"query": "alpha", "k": "5"}, memory_manager=_make_memory_mgr(tmp_path))
    )
    assert res == "hit-1"
    assert captured["k"] == 5
    assert type(captured["k"]) is int


def test_palace_search_coerces_whitespace_int_and_bool_strings(monkeypatch, tmp_path):
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return "ok"

    monkeypatch.setattr(palace, "search", fake_search)
    res = asyncio.run(
        execute_tool(
            "palace_search",
            {"query": "alpha", "k": " 7 ", "include_stale": "true"},
            memory_manager=_make_memory_mgr(tmp_path),
        )
    )
    assert res == "ok"
    assert captured["k"] == 7 and type(captured["k"]) is int
    assert captured["include_stale"] is True

    res2 = asyncio.run(
        execute_tool(
            "palace_search",
            {"query": "alpha", "include_stale": "false"},
            memory_manager=_make_memory_mgr(tmp_path),
        )
    )
    assert res2 == "ok"
    assert captured["include_stale"] is False


def test_palace_diary_read_coerces_string_last_n(monkeypatch, tmp_path):
    captured = {}

    def fake_diary_read(**kwargs):
        captured.update(kwargs)
        return "diary-page"

    monkeypatch.setattr(palace, "diary_read", fake_diary_read)
    res = asyncio.run(
        execute_tool("palace_diary_read", {"last_n": "3"}, memory_manager=_make_memory_mgr(tmp_path))
    )
    assert res == "diary-page"
    assert captured["last_n"] == 3
    assert type(captured["last_n"]) is int


def test_spill_read_coerces_string_offset_and_length(monkeypatch, tmp_path):
    from harness import spill

    captured = {}

    def fake_read(data_root, spill_id, *, offset=0, length=8000, find=None):
        captured.update(offset=offset, length=length, spill_id=spill_id)
        return "chunk"

    monkeypatch.setattr(spill, "read", fake_read)
    res = asyncio.run(
        execute_tool(
            "spill_read",
            {"id": "sp_1", "offset": "120", "length": "500"},
            memory_manager=_make_memory_mgr(tmp_path),
        )
    )
    assert res == "chunk"
    assert captured["offset"] == 120 and type(captured["offset"]) is int
    assert captured["length"] == 500 and type(captured["length"]) is int


def test_journal_find_coerces_string_limit(monkeypatch, tmp_path):
    from harness import journal_index

    captured = {}

    def fake_search(data_root, query, *, channel=None, role=None, since=None, until=None, limit=20):
        captured["limit"] = limit
        return []

    monkeypatch.setattr(journal_index, "search", fake_search)
    res = asyncio.run(
        execute_tool(
            "journal_find",
            {"query": "needle", "limit": "7"},
            memory_manager=_make_memory_mgr(tmp_path),
        )
    )
    assert "0 hit(s)" in res
    assert captured["limit"] == 7 and type(captured["limit"]) is int


def test_palace_add_drawer_coerces_string_confidence_to_float(monkeypatch, tmp_path):
    captured = {}

    async def fake_add_drawer(**kwargs):
        captured.update(kwargs)
        return "filed"

    monkeypatch.setattr(palace, "add_drawer", fake_add_drawer)
    res = asyncio.run(
        execute_tool(
            "palace_add_drawer",
            {"content": "a verified fact", "confidence": "0.75"},
            memory_manager=_make_memory_mgr(tmp_path),
        )
    )
    assert res == "filed"
    assert captured["confidence"] == pytest.approx(0.75)
    assert type(captured["confidence"]) is float


@pytest.mark.parametrize("bad_k", ["five", "5.5", True, False, ""])
def test_invalid_integer_returns_error_string_instead_of_raising(monkeypatch, tmp_path, bad_k):
    called = False

    def fake_search(**kwargs):
        nonlocal called
        called = True
        return "should-not-run"

    monkeypatch.setattr(palace, "search", fake_search)
    res = asyncio.run(
        execute_tool("palace_search", {"query": "alpha", "k": bad_k}, memory_manager=_make_memory_mgr(tmp_path))
    )
    assert not called
    assert "[error]" in str(res).lower()
    assert "k" in str(res)


@pytest.mark.parametrize("bad_conf", ["nan", "inf", "-inf", "not-a-number", True, False])
def test_invalid_number_returns_error_string_instead_of_raising(monkeypatch, tmp_path, bad_conf):
    called = False

    async def fake_add_drawer(**kwargs):
        nonlocal called
        called = True
        return "should-not-run"

    monkeypatch.setattr(palace, "add_drawer", fake_add_drawer)
    res = asyncio.run(
        execute_tool(
            "palace_add_drawer",
            {"content": "fact", "confidence": bad_conf},
            memory_manager=_make_memory_mgr(tmp_path),
        )
    )
    assert not called
    assert "[error]" in str(res).lower()
    assert "confidence" in str(res)


def test_palace_search_direct_caller_handles_string_k(monkeypatch, tmp_path):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    monkeypatch.setattr(palace, "_palace_path", lambda: str(palace_dir))
    # Inject a fake mempalace.searcher so we exercise line 577 (want = max(1, min(int(k), 20)))
    fake_searcher = MagicMock()
    fake_searcher.search_memories = MagicMock(return_value={"results": []})
    monkeypatch.setitem(sys.modules, "mempalace.searcher", fake_searcher)
    res = palace.search(query="alpha", k="5")
    assert isinstance(res, str)
    assert "TypeError" not in res


def test_palace_diary_read_direct_caller_handles_string_last_n(monkeypatch):
    seen = {}

    def fake_tool_diary_read(*, agent_name, last_n):
        seen["last_n"] = last_n
        return {"entries": []}

    fake_mcp = MagicMock()
    fake_mcp.tool_diary_read = fake_tool_diary_read
    monkeypatch.setitem(sys.modules, "mempalace.mcp_server", fake_mcp)
    res = palace.diary_read(last_n="3")
    assert isinstance(res, str)
    assert "TypeError" not in res
    assert seen["last_n"] == 3
    assert type(seen["last_n"]) is int
