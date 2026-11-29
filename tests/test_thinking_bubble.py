"""THE THINKING BUBBLE (2026-09-28) — watch the mind reason, and mean it.

Specification: a brain icon that shows thinking when enabled, as a comic bubble
anchored to the line that created the thinking — "without greater effect in
terms of trim, prompt size, cache etc".

The answer is two halves, and the second is the honest one:

* DISPLAY is free. The body already streams `type:'thinking'` events
  (agent.py:1627). Rendering them as a bubble touches no prompt, no cache, no
  trim. It is opt-in UI.
* THINKING ITSELF is not free. Thinking tokens are billed as OUTPUT on every
  call; they exist only when AGENT_THINKING_BUDGET is set. So the toggle must
  command the REQUEST — turning it "off" has to actually stop paying for it,
  not merely hide it. A display-only toggle would be the half-measure the
  soul refuses.
"""

import io
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tower.app import create_tower  # noqa: E402

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


def _agent(tmp_path, budget=2048, max_tokens=8192):
    a = MagicMock()
    a.model = "claude-opus-5"
    a.provider = SimpleNamespace(name="anthropic", _last_used=None, _rungs=[], _active=0)
    a.thinking_budget = budget
    a.max_tokens = max_tokens
    a.last_usage = {}
    a.usage_totals = {}
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    a.memory.config_dir = str(cfg)
    a.memory.memory_dir = str(tmp_path / "memory")
    return a


def _client(tmp_path, monkeypatch, budget=2048):
    # Point the body's .env at a tmp file so persistence is testable.
    env = tmp_path / "config" / ".env"
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text("AGENT_MODEL=claude-opus-5\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DOTENV", str(env))
    app = create_tower(agent=_agent(tmp_path, budget), scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), env


def test_get_reports_current_state(tmp_path, monkeypatch):
    c, _ = _client(tmp_path, monkeypatch, budget=2048)
    assert c.get("/api/thinking").get_json() == {"on": True}
    c2, _ = _client(tmp_path, monkeypatch, budget=0)
    assert c2.get("/api/thinking").get_json() == {"on": False}


def test_disabling_stops_the_request_and_persists(tmp_path, monkeypatch):
    c, env = _client(tmp_path, monkeypatch, budget=2048)
    d = c.post("/api/thinking", json={"on": False}).get_json()
    assert d["ok"] and d["on"] is False and d["budget"] == 0
    # It must actually stop future calls from requesting thinking.
    assert c.get("/api/thinking").get_json() == {"on": False}
    # …and survive a restart via the env file.
    assert "AGENT_THINKING_BUDGET=0" in env.read_text(encoding="utf-8")


def test_enabling_sets_a_clamped_budget_and_persists(tmp_path, monkeypatch):
    c, env = _client(tmp_path, monkeypatch, budget=0)
    d = c.post("/api/thinking", json={"on": True}).get_json()
    assert d["ok"] and d["on"] is True
    assert 1024 <= d["budget"] <= 8192 - 1024        # clamped to sane bounds
    assert f"AGENT_THINKING_BUDGET={d['budget']}" in env.read_text(encoding="utf-8")


def test_persist_preserves_other_env_lines(tmp_path, monkeypatch):
    c, env = _client(tmp_path, monkeypatch, budget=2048)
    c.post("/api/thinking", json={"on": False})
    txt = env.read_text(encoding="utf-8")
    assert "AGENT_MODEL=claude-opus-5" in txt        # untouched
    assert "AGENT_THINKING_BUDGET=0" in txt


# ── the UI contract ───────────────────────────────────────────────────────

def test_toggle_commands_the_server_not_just_the_view():
    assert "/api/thinking" in TPL
    assert "showThinking" in TPL
    # the bubble is gated on the flag — never rendered when off
    assert "if(showThinking){ thinkBubble(ev.text); }" in TPL
    # and the toggle talks to the server (so 'off' really stops the cost)
    assert "fetch('/api/thinking',{method:'POST'" in TPL


def test_bubble_is_anchored_and_off_by_default():
    assert ".think-bubble" in TPL and "think-bubble::before" in TPL  # the tail
    assert "✳ THINKING" in TPL
    assert "var showThinking=false;" in TPL                          # off by default
    # the honest cost note is on the control itself
    assert "output tokens" in TPL


def test_thinking_display_touches_no_prompt_or_cache():
    """The bubble renders an event already in flight; it must not touch
    ctxTokens, savedUSD, or any cache bookkeeping."""
    seg = TPL.split("function thinkBubble(txt){", 1)[1].split("function renderPlan", 1)[0]
    for forbidden in ("ctxTokens", "savedUSD", "cache_read", "cache_write", "totals"):
        assert forbidden not in seg, f"thinking render leaked into {forbidden}"
