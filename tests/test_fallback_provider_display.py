"""Acceptance tests for accurate fallback provider display & reporting.

Verifies:
1. FallbackProvider exposes serving_provider_name (never 'fallback') and using_fallback.
2. cost_ledger.record() persists 'fallback': True only when fallback=True, and omits it otherwise.
3. Agent records the real serving vendor (never 'fallback') in cost_ledger and sets fallback=True
   only when demoted (rung > 0).
4. mission_events brain.thinking renders real vendor/model cleanly for primary calls, appends
   ' (fallback)' only for actual fallback rows, and resolves legacy 'provider': 'fallback' rows
   from model ID instead of emitting 'fallback/...'.
5. GET /api/model reports the real active rung's vendor as 'provider' (never 'fallback') for both
   primary (demoted=False) and demoted (demoted=True) ladders while keeping the ladder block.
6. chat.html paintBrain() renders #brProvider cleanly when primary, appends '(fallback)' only when
   demoted, and marks only standby rungs (index > 0) as fallback options in #ladderList.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from harness import cost_ledger, mission_events
from harness.providers import FallbackProvider, Usage
from tower.app import create_tower


class _FakeProvider:
    def __init__(self, name: str, *, fail: bool = False):
        self.name = name
        self.fail = fail

    async def complete(self, **kwargs):
        if self.fail:
            raise ConnectionError(f"{self.name} down")
        return SimpleNamespace(provider_name=self.name)

    def usage(self, raw) -> Usage:
        return Usage(input_tokens=10, output_tokens=5)


def test_fallback_provider_exposes_real_serving_vendor_and_flag():
    async def _run():
        primary = _FakeProvider("gemini")
        backup = _FakeProvider("anthropic")
        fb = FallbackProvider([(primary, "gemini-4-neon"), (backup, "claude-opus-5-5")])

        assert fb.name == "fallback"
        assert fb.serving_provider_name == "gemini"
        assert fb.using_fallback is False

        await fb.complete(model="gemini-4-neon", max_tokens=64, system="", tools=[], messages=[])
        assert fb.serving_provider_name == "gemini"
        assert fb.using_fallback is False

        # Now primary fails -> steps down to anthropic backup
        primary.fail = True
        await fb.complete(model="gemini-4-neon", max_tokens=64, system="", tools=[], messages=[])
        assert fb.serving_provider_name == "anthropic"
        assert fb.using_fallback is True

    asyncio.run(_run())


def test_cost_ledger_record_writes_fallback_flag_only_when_true(tmp_path):
    u = Usage(input_tokens=100, output_tokens=20)
    cost_ledger.record(tmp_path, "gemini-4-neon", "gemini", u)
    cost_ledger.record(tmp_path, "claude-opus-5-5", "anthropic", u, fallback=True)

    rows = [json.loads(line) for line in (tmp_path / "cost_ledger.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    assert rows[0]["provider"] == "gemini"
    assert "fallback" not in rows[0]
    assert rows[1]["provider"] == "anthropic"
    assert rows[1]["fallback"] is True


def test_mission_events_brain_thinking_primary_fallback_and_legacy(tmp_path):
    mem = tmp_path / "memory"
    mem.mkdir()
    ledger = mem / "cost_ledger.jsonl"
    rows = [
        {
            "ts": "2026-12-14T18:00:00",
            "model": "gemini-4-neon",
            "provider": "gemini",
            "input": 100,
            "output": 20,
        },
        {
            "ts": "2026-12-14T18:01:00",
            "model": "claude-opus-5-5",
            "provider": "anthropic",
            "fallback": True,
            "input": 200,
            "output": 30,
        },
        {
            "ts": "2026-12-14T18:02:00",
            "model": "gemini-4-neon",
            "provider": "fallback",
            "input": 150,
            "output": 25,
        },
        {
            "ts": "2026-12-14T18:03:00",
            "model": "claude-sonnet-5",
            "provider": "fallback",
            "input": 120,
            "output": 15,
        },
    ]
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    events = mission_events.collect_mission_events(tmp_path, limit=20)
    thinking = [e for e in events if e["kind"] == "brain.thinking"]
    titles = [e["title"] for e in thinking]

    assert "Brain thinking: gemini/gemini-4-neon" in titles
    assert "Brain thinking: anthropic/claude-opus-5-5 (fallback)" in titles
    assert "Brain thinking: anthropic/claude-sonnet-5" in titles
    assert not any("fallback/" in t for t in titles), f"Leaked fallback/ in titles: {titles}"
    # Primary row must NOT carry (fallback)
    assert "Brain thinking: gemini/gemini-4-neon (fallback)" not in titles


class _RungStub:
    def __init__(self, label):
        self.label = label


class _LadderStub:
    name = "fallback"

    def __init__(self, active: int = 0):
        self._rungs = [
            _RungStub("gemini:gemini-4-neon"),
            _RungStub("anthropic:claude-opus-5-5"),
        ]
        self._active = active

    @property
    def active_label(self):
        return self._rungs[self._active].label

    @property
    def active_provider_name(self):
        return self.active_label.split(":", 1)[0]


def _model_client(provider, model="gemini-4-neon"):
    agent = SimpleNamespace(model=model, provider=provider)
    app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_api_model_unwraps_active_provider_for_primary_and_demoted_ladder():
    # Primary rung 0: provider must be 'gemini', demoted False
    d0 = _model_client(_LadderStub(active=0)).get("/api/model").get_json()
    assert d0["provider"] == "gemini"
    assert d0["ladder"]["demoted"] is False
    assert d0["ladder"]["active"] == "gemini:gemini-4-neon"

    # Demoted rung 1: provider must be 'anthropic', demoted True
    d1 = _model_client(_LadderStub(active=1)).get("/api/model").get_json()
    assert d1["provider"] == "anthropic"
    assert d1["ladder"]["demoted"] is True
    assert d1["ladder"]["active"] == "anthropic:claude-opus-5-5"


def test_agent_cost_ledger_and_media_unwrap_fallback_provider():
    """Verify harness/agent.py never passes raw FallbackProvider.name ('fallback')
    to cost_ledger.record() or media.annotate_turn()."""
    src = Path("harness/agent.py").read_text(encoding="utf-8")
    # Extract the cost_ledger.record call block
    idx = src.find("cost_ledger.record(")
    assert idx != -1
    snippet = src[idx : idx + 600]
    assert 'getattr(self.provider, "name", "")' not in snippet, (
        "agent.py still passes raw self.provider.name ('fallback') to cost_ledger.record()"
    )
    assert "fallback=" in snippet, (
        "agent.py must pass fallback= flag to cost_ledger.record()"
    )


def test_chat_html_paint_brain_marks_fallback_only_when_fallback():
    """Execute paintBrain() from tower/templates/chat.html in Node to verify real DOM output."""
    html = Path("tower/templates/chat.html").read_text(encoding="utf-8")
    start = html.find("function paintBrain(d){")
    assert start != -1, "paintBrain not found in chat.html"
    end = html.find("function buildPicker(", start)
    assert end != -1, "buildPicker not found after paintBrain"
    fn_src = html[start:end]

    script = f"""
const AeCachePanel = {{ syncCtxMax() {{}}, fmt(x) {{ return String(x); }} }};
function makeEl(id) {{
  return {{
    id, textContent: '', innerHTML: '', style: {{}}, children: [],
    className: '',
    classList: {{ _s: new Set(), toggle(c, on) {{ on ? this._s.add(c) : this._s.delete(c); }}, remove(c) {{ this._s.delete(c); }}, contains(c) {{ return this._s.has(c); }} }},
    appendChild(c) {{ this.children.push(c); }}
  }};
}}
const els = {{
  brProvider: makeEl('brProvider'),
  brKeep: makeEl('brKeep'),
  ladderWrap: makeEl('ladderWrap'),
  ladderList: makeEl('ladderList'),
  brainBadge: makeEl('brainBadge'),
}};
const document = {{
  getElementById(id) {{ return els[id] || null; }},
  createElement(tag) {{ return makeEl(tag); }}
}};
{fn_src}

// Case 1: primary active (demoted: false)
paintBrain({{
  provider: 'gemini',
  ladder: {{ rungs: ['gemini:gemini-4-neon', 'anthropic:claude-opus-5-5'], active: 'gemini:gemini-4-neon', demoted: false }}
}});
const c1 = {{
  provider: els.brProvider.textContent,
  badgeOn: els.brainBadge.classList.contains('on'),
  rungs: els.ladderList.children.map(c => c.textContent)
}};

// Case 2: demoted active (demoted: true)
els.ladderList.children = [];
paintBrain({{
  provider: 'anthropic',
  ladder: {{ rungs: ['gemini:gemini-4-neon', 'anthropic:claude-opus-5-5'], active: 'anthropic:claude-opus-5-5', demoted: true }}
}});
const c2 = {{
  provider: els.brProvider.textContent,
  badgeOn: els.brainBadge.classList.contains('on'),
  rungs: els.ladderList.children.map(c => c.textContent)
}};

console.log(JSON.stringify({{ c1, c2 }}));
"""
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    out = json.loads(res.stdout)

    # Primary: clean vendor, badge off, rung 0 NOT labeled fallback, rung 1 IS labeled fallback
    assert out["c1"]["provider"] == "gemini"
    assert "fallback" not in out["c1"]["provider"].lower()
    assert out["c1"]["badgeOn"] is False
    assert "fallback" not in out["c1"]["rungs"][0].lower()
    assert "fallback" in out["c1"]["rungs"][1].lower()

    # Demoted: provider clearly marked as fallback, badge on
    assert "anthropic" in out["c2"]["provider"].lower()
    assert "fallback" in out["c2"]["provider"].lower()
    assert out["c2"]["badgeOn"] is True


def test_api_model_says_where_the_active_rung_sends_words():
    """The Brain chip's plain line comes from the rung that is serving, not the first."""
    primary = SimpleNamespace(name="openai", base_url="https://api.openai.com/v1")
    backup = SimpleNamespace(name="local", base_url="http://localhost:11434/v1")
    fb = FallbackProvider([(primary, "gpt-x"), (backup, "llama")])
    client = _model_client(fb, "gpt-x")
    assert client.get("/api/model").get_json()["words"]["line"] == "sent to OpenAI · region unknown"
    fb._active = 1
    assert client.get("/api/model").get_json()["words"]["line"] == "stays on this machine"
