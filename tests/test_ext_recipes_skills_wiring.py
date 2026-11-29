"""EXTENSIONS P1b wiring — run_command, the Lodge fork route, the pane (planner-written, protected).

Contract: SPEC_extensions.md §5.4 (amended 2026-10-07).
"""
import json
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import extensions as ex  # noqa: E402
from harness.memory import MemoryManager  # noqa: E402
from tower.app import create_tower  # noqa: E402

AGENT = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")

SKILL_MD = """# Skill: tidy-desk — v1.2
* Status: active

## When to use
When the desk is cluttered.
"""


def _branch():
    m = re.search(
        r'if tool_name == "run_command":(.*?)\n\s*elif tool_name\b',
        AGENT, re.S,
    )
    assert m, "run_command branch not found"
    return m.group(1)


def test_run_command_resolves_qualified_names():
    b = _branch()
    assert "split_qualified(" in b
    assert "extension_command_dir(" in b
    assert "ledger_name=" in b
    assert "recipe_is_stale(" in b
    assert "mark_recipe_stale(" in b
    # the plain path is still there for the mind's own commands
    assert "reflex_arc.commands_dir(self.memory.memory_dir)" in b


def _app(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    agent = MagicMock()
    agent.memory = MemoryManager(config_dir=str(cfg), memory_dir=str(tmp_path / "memory"))
    d = tmp_path / "extensions" / "kit"
    (d / "skills").mkdir(parents=True)
    (d / "skills" / "tidy-desk.md").write_text(SKILL_MD, encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": "kit", "version": "2.0.0", "title": "Kit", "description": "t",
        "kind": "declarative", "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": []},
        "keyring_slots": [], "requires": []}), encoding="utf-8")
    ex.approve(tmp_path, "kit")
    app = create_tower(agent, scheduler=MagicMock())
    app.config["TESTING"] = True
    return app.test_client(), agent


def test_lodge_lists_extension_skills(tmp_path):
    c, _ = _app(tmp_path)
    d = c.get("/api/lodge").get_json()
    slugs = {s["slug"]: s for s in d["skills"]}
    assert slugs["kit:tidy-desk"]["source"] == "kit"


def test_fork_route(tmp_path):
    c, agent = _app(tmp_path)
    r = c.post("/api/lodge/fork", json={"slug": "kit:tidy-desk"})
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert any(s["slug"] == "tidy-desk" and s["source"] == "" for s in d["skills"])
    assert (agent.memory.skills_dir / "tidy-desk.md").is_file()
    r = c.post("/api/lodge/fork", json={"slug": "kit:tidy-desk"})
    assert r.status_code == 409
    r = c.post("/api/lodge/fork", json={"slug": "kit:ghost"})
    assert r.status_code == 404


def test_fork_route_refuses_cross_site(tmp_path):
    c, agent = _app(tmp_path)
    r = c.post("/api/lodge/fork", json={"slug": "kit:tidy-desk"},
               headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert not (agent.memory.skills_dir / "tidy-desk.md").exists()


def test_pane_shows_source_and_fork():
    assert "/api/lodge/fork" in TPL
    assert "sk.source" in TPL
    assert "from extension" in TPL
