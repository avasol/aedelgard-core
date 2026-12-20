"""THE PROMPT BUDGET (harness/prompt_budget.py): the body holds the prompt to a
size, so staying slim does not rest on the mind's good intentions.

  told, not cut     an over-budget layer rides whole; one note says by how much
  disk truth        a write that changed config/*.md reports the real size/hash
  release ceiling   a fresh install may not grow past SHIPPED_CEILINGS
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

from _prompt_body import make_body, make_tower
from harness import prompt_anatomy, prompt_budget, tools
from harness.prompt_studio import PromptStudioStore

ROOT = Path(__file__).resolve().parent.parent


def _budget(root, layers):
    (root / "config" / "prompt_budget.json").write_text(json.dumps({"layers": layers}), encoding="utf-8")


def _soul_bytes(m):
    return len(dict(prompt_anatomy.group(m._stable_parts()))["soul"].encode("utf-8"))


# ── told, not cut ────────────────────────────────────────────────────────────

def test_a_layer_within_its_budget_adds_nothing():
    _, m = make_body()
    assert "budget" not in {lid for lid, _ in m._stable_parts()}
    assert "Prompt budget" not in m.build_stable_text()


def test_an_over_budget_layer_rides_whole_and_the_mind_is_told_by_how_much(caplog):
    root, m = make_body()
    soul = (root / "config" / "SOUL.md").read_text(encoding="utf-8")
    n = _soul_bytes(m)
    _budget(root, {"soul": n - 10})
    with caplog.at_level(logging.WARNING, logger="aedelgard.prompt_budget"):
        parts = m._stable_parts()
        m._stable_parts()
    assert soul in m.build_stable_text()                              # not cut
    assert parts[-1][0] == "budget"                                   # the cache tail
    note = parts[-1][1]
    assert f"Persona (config/SOUL.md) is {n:,} bytes, 10 over its {n - 10:,}-byte budget" in note
    assert "config/prompt_budget.json" in note
    assert sum("over its" in r.getMessage() for r in caplog.records) == 1


def test_a_switched_off_layer_is_not_reported_to_the_mind():
    root, m = make_body()
    _budget(root, {"soul": 5})
    PromptStudioStore(root).set_included({"soul": False})
    assert "Prompt budget" not in m.build_stable_text()


def test_the_budget_file_overrides_defaults_and_zero_switches_one_off():
    root, _ = make_body()
    assert prompt_budget.load(root / "config") == prompt_budget.DEFAULT_BUDGETS
    _budget(root, {"soul": 6656, "memory": 0, "skills_index": 3000})
    got = prompt_budget.load(root / "config")
    assert got["soul"] == 6656 and "memory" not in got and got["skills_index"] == 3000
    (root / "config" / "prompt_budget.json").write_text("{broken", encoding="utf-8")
    assert prompt_budget.load(root / "config") == prompt_budget.DEFAULT_BUDGETS


def test_prompt_studio_shows_each_budget_and_marks_the_layer_over_it():
    root, memory, client = make_tower()
    n = _soul_bytes(memory)
    _budget(root, {"soul": n - 1})
    a = client.get("/api/prompt/anatomy").get_json()
    rows = {r["id"]: r for r in a["layers"]}
    assert rows["soul"]["budget"] == n - 1 and rows["soul"]["over"] is True
    assert rows["memory"]["budget"] == prompt_budget.DEFAULT_BUDGETS["memory"] and rows["memory"]["over"] is False
    assert rows["budget"]["title"] == "Budget note" and rows["budget"]["source"] == "config/prompt_budget.json"
    assert a["totals"]["stable_chars"] == len(memory.build_stable_text())    # the note is counted too
    js = (ROOT / "tower" / "static" / "signal-prompt.js").read_text(encoding="utf-8")
    assert "B budget" in js and ".pm-seg.over" in js


# ── what I showed is what I wrote ────────────────────────────────────────────

def test_a_shell_write_to_a_config_file_reports_the_real_size_and_hash():
    root, m = make_body()
    soul = root / "config" / "SOUL.md"
    was = soul.stat().st_size
    new = "# Soul\n\n" + "plain words. " * 40
    cmd = f'{sys.executable} -c "import pathlib; pathlib.Path(r\'{soul}\').write_text({new!r})"'
    out = asyncio.run(tools.execute_tool("run_shell", {"command": cmd}, memory_manager=m))
    size = soul.stat().st_size
    sha = hashlib.sha256(soul.read_bytes()).hexdigest()[:12]
    assert f"config/SOUL.md: {size:,} bytes on disk (was {was:,}), sha256 {sha}." in out


def test_a_write_that_touches_no_config_file_reports_nothing():
    _, m = make_body()
    out = asyncio.run(tools.execute_tool("run_shell", {"command": "echo hello"}, memory_manager=m))
    assert "read from disk" not in out


def test_write_file_to_a_new_config_file_reports_it():
    root, m = make_body()
    path = root / "config" / "CONTEXT.md"
    out = asyncio.run(tools.execute_tool("write_file", {"path": str(path), "content": "notes\n"}, memory_manager=m))
    assert "config/CONTEXT.md: 6 bytes on disk (new file)" in out


# ── the release ceiling ──────────────────────────────────────────────────────

def _fresh_install(monkeypatch):
    """A data root seeded exactly as the installers seed one."""
    sys.path.insert(0, str(ROOT / "packaging" / "common"))
    from body_launch import seed_default_config, seed_default_skills
    monkeypatch.setenv("PALACE_WAKE_UP_INJECT", "0")
    root = Path(tempfile.mkdtemp(prefix="ae-fresh-"))
    seed_default_config(root, ROOT)
    seed_default_skills(root, ROOT)
    (root / "memory").mkdir(exist_ok=True)
    from harness import memory as mem
    monkeypatch.setattr(mem, "_workshop_open", lambda: True)          # every article rides
    return mem.MemoryManager(str(root / "config"), str(root / "memory"))


def test_a_fresh_install_stays_under_the_shipped_ceilings(monkeypatch):
    m = _fresh_install(monkeypatch)
    sizes = prompt_budget.layer_bytes(m._stable_parts(), prompt_anatomy.SEP)
    templates = ROOT / "config" / "soul_templates"
    sizes["soul"] = max(len(p.read_bytes()) for p in templates.glob("*.md"))
    every_tool = tools.TOOL_DEFINITIONS + tools._ABILITY_TOOL_DEFINITIONS
    sizes["tools"] = len(json.dumps(every_tool, ensure_ascii=False).encode("utf-8"))
    overs = prompt_budget.over(sizes, prompt_budget.SHIPPED_CEILINGS)
    assert not overs, (
        "The shipped prompt grew past its ceiling: "
        + "; ".join(f"{lid} is {n:,} bytes, over {b:,}" for lid, n, b in overs)
        + ". Cut it, or raise SHIPPED_CEILINGS in harness/prompt_budget.py in this PR and say why.")
    assert set(prompt_budget.SHIPPED_CEILINGS) <= set(sizes)            # every ceiling measures something
    assert prompt_budget.SHIPPED_CEILINGS["tools"] == 12000             # ratcheted after #112 slimmed core tools
