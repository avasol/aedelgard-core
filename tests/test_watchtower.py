"""THE WATCHTOWER (v0.21.13) — /status for the body.

Specification (2026-07-18): "Something I want in the Aedelgard tools section
is the equivalent of the /status command, showing you the same items in the
chat window." One server-rendered report (/api/status), two doors: typing
/status in chat, or the Status entry in the unfold menu. Every section is
defensive — a status surface that crashes is worse than a partial one.
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tower.app import create_tower  # noqa: E402

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


def _stub_agent(tmp_path):
    a = MagicMock()
    a.model = "claude-fable-5"
    a.provider.name = "anthropic"
    a.context_window = 200000
    a.history_token_budget = 80000
    a.last_usage = {"input": 100, "cache_read": 40000, "cache_write": 2000,
                    "output": 500}
    a.usage_totals = {"input": 300, "cache_read": 90000, "cache_write": 12000,
                      "output": 1500, "calls": 5, "hit_calls": 4}
    a.conversations = {"default": [1, 2, 3]}
    cfg = tmp_path / "config"
    cfg.mkdir()
    a.memory.config_dir = str(cfg)
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "one.md").write_text("# Skill: one — v1.0", encoding="utf-8")
    a.memory.skills_dir = str(skills)
    return a


def _scheduler():
    sch = MagicMock()
    sch.get_status.return_value = {
        "heartbeat_enabled": True, "heartbeat_interval": 10,
        "pending_wake": None, "morning_time": "09:10 CET (workdays)",
        "goodnight_time": "21:00 CET (daily)",
    }
    return sch


def test_status_report_carries_the_same_items(tmp_path):
    c = create_tower(agent=_stub_agent(tmp_path),
                     scheduler=_scheduler()).test_client()
    r = c.get("/api/status")
    assert r.status_code == 200
    rep = r.get_json()["report"]
    # the private /status anatomy, in the body's dialect:
    assert "Aedelgard body" in rep and "awake" in rep          # runtime
    assert "claude-fable-5" in rep                            # brain
    assert "Context (last call)" in rep and "42,100" in rep    # occupancy
    assert "true ledger" in rep and "hit-rate **80%**" in rep  # the ledger
    assert "est. saved (net)" in rep                           # honest money
    assert "skills `1`" in rep                                 # mind
    assert "**💓 Heartbeat:** on · every 10m" in rep            # rhythms (THE STATUS BOARD)


def test_ledger_line_is_honest_about_price(tmp_path):
    # THE HONEST TILL (2026-09-28): the stub's brain is a per-token provider,
    # but unless the live catalogue carries a real price for it we must NOT
    # invent one. Assert the line is present and self-describing either way.
    c = create_tower(agent=_stub_agent(tmp_path), scheduler=None).test_client()
    rep = c.get("/api/status").get_json()["report"]
    assert "true ledger" in rep and "est. saved (net)" in rep
    # It never silently prices an unknown brain at a family default any more.
    assert "family rate" not in rep


def test_dawn_and_crier_testify_when_present(tmp_path):
    a = _stub_agent(tmp_path)
    (tmp_path / "autostart_state.json").write_text(json.dumps(
        {"state_after": "Enabled", "checked_at": "2026-07-18 16:00",
         "error": None}), encoding="utf-8")
    (tmp_path / "crier_state.json").write_text(json.dumps(
        {"version": "0.21.12", "toast_pending": True}), encoding="utf-8")
    rep = create_tower(agent=a, scheduler=None).test_client() \
        .get("/api/status").get_json()["report"]
    assert "The Dawn:" in rep and "Enabled" in rep
    assert "The Crier:" in rep and "0.21.12" in rep and "toast pending" in rep


def test_status_survives_a_hollow_agent():
    # A stub with junk everywhere must still yield a 200 and a header —
    # partial truth, never a 500.
    r = create_tower(agent=MagicMock(), scheduler=None).test_client() \
        .get("/api/status")
    assert r.status_code == 200
    assert "Aedelgard body" in r.get_json()["report"]


# ── two doors, one truth ──────────────────────────────────────────────────

def test_chat_command_and_menu_door_share_one_renderer():
    assert "function showStatus()" in TPL
    assert TPL.count("showStatus()") >= 3   # def + /status intercept + menu
    assert "/^\\/status\\b/i" in TPL.replace(" ", "")
    assert 'id="aspStatus"' in TPL
    assert "fetch('/api/status')" in TPL
