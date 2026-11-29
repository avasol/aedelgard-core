"""THE FIRST-RUN QUESTIONS: when they are due, and how they end.

    GET  /api/first-run   {"due": bool}: only on a mind nobody has spoken to
                          yet, and only until it has been answered or skipped
    POST /api/first-run   {"done": true} writes config/first_run.json

The settings themselves are written through the routes they already have; this
pair only remembers that the questions were shown (tower/first_run_routes.py).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _tower(root, agent="mind"):
    from harness.memory import MemoryManager
    from tower.app import create_tower
    for d in ("config", "memory"):
        (root / d).mkdir(exist_ok=True)
    if agent is not None:
        agent = MagicMock()
        agent.memory = MemoryManager(str(root / "config"), str(root / "memory"))
        agent._running_turns = set()
    app = create_tower(agent=agent, scheduler=None)
    return app.test_client()


def test_a_newborn_mind_is_asked(tmp_path):
    client = _tower(tmp_path)
    assert client.get("/api/first-run").get_json() == {"due": True}


def test_answering_writes_the_marker_and_it_is_never_due_again(tmp_path):
    client = _tower(tmp_path)
    r = client.post("/api/first-run", json={"done": True})
    assert r.status_code == 200 and r.get_json() == {"due": False}
    marker = json.loads((tmp_path / "config" / "first_run.json").read_text(encoding="utf-8"))
    assert marker["done"] is True and marker["at"]
    assert client.get("/api/first-run").get_json() == {"due": False}
    # a second Tower on the same body reads the same answer
    assert _tower(tmp_path).get("/api/first-run").get_json() == {"due": False}


def test_a_write_must_say_done(tmp_path):
    client = _tower(tmp_path)
    assert client.post("/api/first-run", json={}).status_code == 400
    assert client.post("/api/first-run", json={"done": "yes"}).status_code == 400
    assert not (tmp_path / "config" / "first_run.json").exists()
    assert client.get("/api/first-run").get_json() == {"due": True}


def test_a_mind_that_has_been_spoken_to_is_never_asked(tmp_path):
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-11-01.md").write_text("\n- **09:00:** we talked about boats\n", encoding="utf-8")
    client = _tower(tmp_path)
    assert client.get("/api/first-run").get_json() == {"due": False}
    assert not (tmp_path / "config" / "first_run.json").exists()   # reading never writes


def test_a_body_without_a_mind_is_not_asked(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    client = _tower(tmp_path, agent=None)
    assert client.get("/api/first-run").get_json() == {"due": False}
