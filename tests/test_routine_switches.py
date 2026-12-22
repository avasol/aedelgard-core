"""Morning and goodnight switches: on by default, off skips only the turn."""
import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from harness import palace
from harness import routine_switches as rs
from harness import scheduler as sched_mod


def _scheduler(tmp_path: Path) -> sched_mod.Scheduler:
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "memory").mkdir(exist_ok=True)
    return sched_mod.Scheduler(agent=MagicMock(), config_dir=str(tmp_path / "config"),
                               memory_dir=str(tmp_path / "memory"))


def test_both_on_when_untouched_or_unreadable(tmp_path):
    assert rs.load(tmp_path) == {"morning": True, "goodnight": True}
    assert rs.load(None) == {"morning": True, "goodnight": True}
    (tmp_path / rs.FILE_NAME).write_text("not json", encoding="utf-8")
    assert rs.load(tmp_path) == {"morning": True, "goodnight": True}


def test_save_round_trip_and_unknown_name(tmp_path):
    assert rs.save(tmp_path / "sub", "morning", False) == {"morning": False, "goodnight": True}
    assert rs.enabled(tmp_path / "sub", "morning") is False
    assert rs.enabled(tmp_path / "sub", "goodnight") is True
    with pytest.raises(ValueError):
        rs.save(tmp_path, "heartbeat", False)


@pytest.mark.parametrize("name", ["morning", "goodnight"])
def test_switched_off_routine_skips_the_turn_but_still_gleans(tmp_path, monkeypatch, name):
    s = _scheduler(tmp_path)
    sent, gleaned = [], []
    async def _send(prompt, channel_id):
        sent.append(channel_id)
        return True
    async def _glean(mem):
        gleaned.append(mem)
    monkeypatch.setattr(s, "_send_agent_message", _send)
    monkeypatch.setattr(palace, "glean_unmined_days", _glean)
    routine = getattr(s, f"_{name}_routine")

    async def run():
        await routine()
        await asyncio.sleep(0)
    asyncio.run(run())
    assert sent == [name]

    rs.save(tmp_path, name, False)
    sent.clear(); gleaned.clear()
    asyncio.run(run())
    assert sent == [] and gleaned


def test_status_and_route(tmp_path):
    from flask import Flask
    from tower.app_controls import register_scheduler

    s = _scheduler(tmp_path)
    assert s.get_status()["routines"] == {"morning": True, "goodnight": True}
    app = Flask(__name__)
    register_scheduler(app, s)
    c = app.test_client()
    r = c.post("/api/scheduler/routine", json={"name": "goodnight", "enabled": False})
    assert r.status_code == 200 and r.get_json()["routines"]["goodnight"] is False
    assert json.loads((tmp_path / rs.FILE_NAME).read_text())["goodnight"] is False
    assert c.post("/api/scheduler/routine", json={"name": "lunch", "enabled": False}).status_code == 400
    assert c.post("/api/scheduler/routine", json={"name": "morning", "enabled": "no"}).status_code == 400
