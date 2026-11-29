"""THE SPILL (docs/SPEC_spill.md)."""
import asyncio
import hashlib
import os
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import spill

ROOT = Path(__file__).resolve().parent.parent


def _big(n=20000):
    lines = [f"line {i:05d} alpha" for i in range(n // 17 + 1)]
    return "\n".join(lines)[:n]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("AEDELGARD_SPILL", raising=False)
    monkeypatch.delenv("AEDELGARD_SPILL_THRESHOLD", raising=False)


def test_small_and_nonstr_unchanged(tmp_path):
    assert spill.maybe_spill(tmp_path, "short") == "short"
    blocks = [{"type": "image"}]
    assert spill.maybe_spill(tmp_path, blocks) is blocks
    assert not (tmp_path / "local" / "spill.sqlite3").exists()


def test_big_result_keeps_head_tail_handle(tmp_path):
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    out = spill.maybe_spill(tmp_path, text, tool="run_shell")
    assert out.startswith(text[:2000]) and out.endswith(text[-1500:])
    assert f"SPILL {sid}" in out and f"{len(text):,}" in out and "spill_read" in out
    assert len(out) < 4000
    assert (tmp_path / "local" / "spill.sqlite3").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits")
def test_store_is_private(tmp_path):
    spill.maybe_spill(tmp_path, _big())
    mode = os.stat(tmp_path / "local" / "spill.sqlite3").st_mode & 0o777
    assert mode == 0o600


def test_threshold_env_and_off_switch(tmp_path, monkeypatch):
    text = "x" * 7000
    assert "SPILL" in spill.maybe_spill(tmp_path, text)
    monkeypatch.setenv("AEDELGARD_SPILL_THRESHOLD", "8000")
    assert spill.maybe_spill(tmp_path, text) == text
    assert "SPILL" in spill.maybe_spill(tmp_path, text, threshold=100)
    monkeypatch.setenv("AEDELGARD_SPILL", "0")
    assert spill.maybe_spill(tmp_path, text, threshold=100) == text


def test_same_text_one_row(tmp_path):
    text = _big()
    spill.maybe_spill(tmp_path, text)
    spill.maybe_spill(tmp_path, text)
    assert spill.stats(tmp_path) == {"count": 1, "chars": len(text)}


def test_never_raises(tmp_path):
    blocker = tmp_path / "local"
    blocker.write_text("not a dir")
    text = _big()
    assert spill.maybe_spill(tmp_path, text) == text
    assert spill.read(tmp_path, "abc").startswith("[spill] no spill abc")
    assert spill.stats(tmp_path) == {"count": 0, "chars": 0}


def test_read_slice_and_clamps(tmp_path):
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    spill.maybe_spill(tmp_path, text)
    out = spill.read(tmp_path, sid, offset=2000, length=500)
    head, body = out.split("\n", 1)
    assert head == f"[spill {sid} chars 2000-2500 of {len(text)}]"
    assert body == text[2000:2500]
    big = spill.read(tmp_path, sid, offset=-5, length=10**6)
    assert big.split("\n", 1)[1] == text[0:12000]
    assert spill.read(tmp_path, "000000000000").startswith("[spill] no spill 000000000000")


def test_read_find(tmp_path):
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    spill.maybe_spill(tmp_path, text)
    out = spill.read(tmp_path, sid, find="LINE 00042")
    assert "43: line 00042 alpha" in out
    assert "no line matches" in spill.read(tmp_path, sid, find="zebra")
    many = spill.read(tmp_path, sid, find="alpha")
    assert sum(1 for ln in many.splitlines() if ": line " in ln) == 200


def test_prune_by_age(tmp_path):
    spill.maybe_spill(tmp_path, _big())
    assert spill.prune(tmp_path, max_age_days=14, now=time.time()) == 0
    assert spill.prune(tmp_path, max_age_days=14, now=time.time() + 15 * 86400) == 1
    assert spill.stats(tmp_path)["count"] == 0


def test_store_is_not_part_of_the_mind(tmp_path):
    from harness import mind_sync
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-10-26.md").write_text("x")
    spill.maybe_spill(tmp_path, _big())
    rels = [rel.as_posix() for _f, rel in mind_sync.iter_mind_files(tmp_path)]
    assert "memory/2026-10-26.md" in rels
    assert not any(r.startswith("local/") for r in rels)


# ── agent ─────────────────────────────────────────────────────────────────

def _agent(tmp_path):
    from harness import agent as ag
    a = object.__new__(ag.GaladrielAgent)
    (tmp_path / "memory").mkdir(exist_ok=True)
    a.memory = SimpleNamespace(memory_dir=str(tmp_path / "memory"))
    return a


def test_shape_spills_and_falls_back(tmp_path, monkeypatch):
    a = _agent(tmp_path)
    text = _big()
    out = a._shape_tool_result("run_shell", text, "t1", "tower")
    assert "SPILL" in out and len(out) < 4000
    assert a._shape_tool_result("run_shell", "ok", "t1", "tower") == "ok"
    img = [{"type": "image"}]
    assert a._shape_tool_result("look", img, "t1", "tower") is img
    monkeypatch.setenv("AEDELGARD_SPILL", "0")
    cut = a._shape_tool_result("run_shell", text, "t1", "tower")
    assert cut == text[:15000] + "\n...[truncated]"


def test_spill_read_is_never_spilled(tmp_path):
    a = _agent(tmp_path)
    text = "y" * 11000
    assert a._shape_tool_result("spill_read", text, "t1", "tower") == text


def test_loop_uses_shape():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "self._shape_tool_result(" in src
    loop = src.split("THE VEIL: secrets never enter history", 1)[1][:3000]
    assert "result[:15000]" not in loop


# ── tool ──────────────────────────────────────────────────────────────────

def test_tool_defined_and_executes(tmp_path):
    from harness import tools
    names = [t["name"] for t in tools.visible_tool_definitions()]
    assert "spill_read" in names
    d = next(t for t in tools.TOOL_DEFINITIONS if t["name"] == "spill_read")
    assert d["input_schema"]["required"] == ["id"]
    assert set(d["input_schema"]["properties"]) >= {"id", "offset", "length", "find"}
    (tmp_path / "memory").mkdir()
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    spill.maybe_spill(tmp_path, text)
    mm = SimpleNamespace(memory_dir=str(tmp_path / "memory"))
    out = asyncio.run(tools.execute_tool("spill_read", {"id": sid, "offset": 0, "length": 100},
                                         memory_manager=mm))
    assert out.split("\n", 1)[1] == text[:100]
