"""Steward & Dreamer as a Memory screen: models, economics and plain words.

The contract for the rhythms panel that opens first under Memory:

1. Each rhythm may run on its own model. The choice is persisted beside the
   toggles, published to the agent, and honoured by the turn router for that
   rhythm's channel only. A model the brain's own provider cannot serve is
   refused, never misrouted.
2. The cost ledger names the model a rhythm's turn really ran on, and the
   economy report breaks the two rhythms out of the main-brain spend.
3. GET /api/scheduler/rhythms returns everything the screen draws: what each
   rhythm is, what it gives, what it costs, the brief it is sent, its model, its
   spend and the models it may use. It never returns dream content.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import economy, tier_routing

CATALOGUE = {
    "state": {"updated_at": "2026-11-25T06:00:48Z"},
    "models": [
        {"id": "claude-fable-5-2", "label": "Claude Fable 5.2", "provider": "anthropic", "chat": True,
         "tier": "flagship", "cost": {"input_per_1m": 10.0, "output_per_1m": 50.0}},
        {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "provider": "anthropic", "chat": True,
         "tier": "fast", "cost": {"input_per_1m": 1.0, "output_per_1m": 5.0}},
        {"id": "claude-embed-1", "label": "Claude Embed", "provider": "anthropic", "chat": False,
         "cost": {"input_per_1m": 0.1, "output_per_1m": 0.1}},
        {"id": "gemini-4-neon", "label": "Gemini 4 Neon", "provider": "google", "chat": True,
         "tier": "flagship", "cost": {"input_per_1m": 2.0, "output_per_1m": 12.0}},
    ],
}


@pytest.fixture(autouse=True)
def _steward_dreamer_switched_on(monkeypatch):
    """These tests exercise Steward & Dreamer, which are off unless switched on."""
    monkeypatch.setenv("AEDELGARD_STEWARD_DREAMER", "1")


def _agent(tmp_path: Path, provider_name="anthropic", model="claude-fable-5-2"):
    cfg, mem = tmp_path / "config", tmp_path / "memory"
    cfg.mkdir(exist_ok=True)
    mem.mkdir(exist_ok=True)
    (tmp_path / "aedelsten-catalogue.json").write_text(json.dumps(CATALOGUE), encoding="utf-8")
    return SimpleNamespace(
        model=model, tools=[], palace=None, journal=None,
        provider=SimpleNamespace(name=provider_name),
        memory=SimpleNamespace(config_dir=str(cfg), memory_dir=str(mem), palace=None),
    ), cfg, mem


def _scheduler(tmp_path, **kw):
    from harness.scheduler import Scheduler
    agent, cfg, mem = _agent(tmp_path, **kw)
    return Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem)), agent, cfg


# ── 1. the turn router honours a rhythm's own model ─────────────────────────

def _routed(agent, channel, marker):
    return tier_routing.resolve_turn_route(agent, "system", channel, marker, env={})


def test_a_rhythm_runs_on_its_own_model_and_nothing_else_moves():
    agent = SimpleNamespace(model="claude-fable-5-2", provider=SimpleNamespace(name="anthropic"),
                            thinking_budget=4096, max_tokens=8000,
                            rhythm_models={"steward": "claude-haiku-5-5", "reflection": "claude-opus-5-5"})
    assert _routed(agent, "steward", "[SYSTEM:STEWARD] books")[0] == "claude-haiku-5-5"
    assert _routed(agent, "reflection", "[SYSTEM:REFLECTION] ponder")[0] == "claude-opus-5-5"
    assert _routed(agent, "tower", "hello")[0] == "claude-fable-5-2"
    assert agent.model == "claude-fable-5-2"


def test_the_steward_on_its_own_model_does_not_think_out_loud():
    agent = SimpleNamespace(model="claude-fable-5-2", provider=SimpleNamespace(name="anthropic"),
                            thinking_budget=4096, max_tokens=8000,
                            rhythm_models={"steward": "claude-haiku-5-5"})
    assert _routed(agent, "steward", "[SYSTEM:STEWARD] books") == ("claude-haiku-5-5", None)


def test_a_model_from_another_provider_is_ignored_not_misrouted():
    agent = SimpleNamespace(model="claude-fable-5-2", provider=SimpleNamespace(name="anthropic"),
                            thinking_budget=0, max_tokens=8000,
                            rhythm_models={"reflection": "gemini-4-neon"})
    assert _routed(agent, "reflection", "[SYSTEM:REFLECTION] ponder")[0] == "claude-fable-5-2"


def test_on_a_ladder_only_the_primary_rung_counts():
    rungs = [SimpleNamespace(label="anthropic:<primary>", model=None),
             SimpleNamespace(label="openai:gpt-6-sol", model="gpt-6-sol")]
    agent = SimpleNamespace(model="claude-fable-5-2", provider=SimpleNamespace(name="fallback", _rungs=rungs),
                            thinking_budget=0, max_tokens=8000,
                            rhythm_models={"steward": "gpt-6-sol"})
    assert _routed(agent, "steward", "[SYSTEM:STEWARD] books")[0] == "claude-fable-5-2"
    agent.rhythm_models = {"steward": "claude-haiku-5-5"}
    assert _routed(agent, "steward", "[SYSTEM:STEWARD] books")[0] == "claude-haiku-5-5"


def test_no_choice_means_the_route_is_exactly_as_before():
    agent = SimpleNamespace(model="claude-fable-5-2", provider=SimpleNamespace(name="anthropic"),
                            thinking_budget=0, max_tokens=8000)
    assert _routed(agent, "steward", "[SYSTEM:STEWARD] books") == ("claude-fable-5-2", None)


# ── 1b. the choice is persisted and published ───────────────────────────────

def test_a_model_choice_survives_a_restart_and_reaches_the_agent(tmp_path):
    from harness.scheduler import Scheduler
    sched, agent, cfg = _scheduler(tmp_path)
    assert sched.get_status()["steward_model"] is None

    sched.set_rhythms(steward_model="claude-haiku-5-5")
    assert agent.rhythm_models == {"steward": "claude-haiku-5-5"}
    assert json.loads((cfg / "scheduler_state.json").read_text(encoding="utf-8"))["steward_model"] == "claude-haiku-5-5"

    again = Scheduler(agent, config_dir=str(cfg), memory_dir=agent.memory.memory_dir)
    st = again.get_status()
    assert st["steward_model"] == "claude-haiku-5-5" and st["dreamer_model"] is None
    assert st["steward_enabled"] is True, "choosing a model must not flip a toggle"

    again.set_rhythms(steward_model=None, dreamer_model="claude-fable-5-2")
    assert agent.rhythm_models == {"reflection": "claude-fable-5-2"}


def test_toggling_leaves_the_model_choice_alone(tmp_path):
    sched, agent, _ = _scheduler(tmp_path)
    sched.set_rhythms(dreamer_model="claude-haiku-5-5")
    sched.set_rhythms(dreamer_enabled=False)
    assert sched.get_status()["dreamer_model"] == "claude-haiku-5-5"


# ── 2. economics ────────────────────────────────────────────────────────────

def test_the_ledger_names_the_model_the_rhythm_really_ran_on(tmp_path, monkeypatch):
    from test_sol62_gemini4_tiers_wave2 import _make_stub_agent
    for name in ("AGENT_REFLECTION_MODEL", "AGENT_INTERACTIVE_MODEL", "AGENT_HEARTBEAT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    ag, captured = _make_stub_agent(tmp_path, monkeypatch)
    ag.rhythm_models = {"steward": "gemini-4-hydrogen"}

    asyncio.run(ag.respond("[SYSTEM:STEWARD] walk the books", channel_id="steward", origin="system"))
    asyncio.run(ag.respond("hello", channel_id="tower", origin="user"))

    assert captured[0]["model"] == "gemini-4-hydrogen"
    rows = [json.loads(l) for l in (Path(ag.memory.memory_dir) / "cost_ledger.jsonl")
            .read_text(encoding="utf-8").splitlines() if l.strip()]
    by_channel = {r["channel"]: r["model"] for r in rows}
    assert by_channel == {"steward": "gemini-4-hydrogen", "tower": "gemini-4-neon"}


def _ledger(tmp_path, rows):
    mem = tmp_path / "memory"
    mem.mkdir(exist_ok=True)
    (tmp_path / "aedelsten-catalogue.json").write_text(json.dumps(CATALOGUE), encoding="utf-8")
    (mem / "cost_ledger.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_the_economy_report_breaks_the_rhythms_out(tmp_path):
    def row(ts, channel, model, inp, out):
        return {"ts": ts, "model": model, "provider": "anthropic", "channel": channel,
                "input": inp, "cache_read": 0, "cache_write": 0, "output": out}
    _ledger(tmp_path, [
        row("2026-10-30T10:00:05", "steward", "claude-haiku-5-5", 1_000_000, 0),
        row("2026-11-24T10:00:05", "steward", "claude-haiku-5-5", 2_000_000, 0),
        row("2026-11-24T11:00:05", "reflection", "claude-fable-5-2", 100_000, 10_000),
        row("2026-11-24T12:00:00", "tower", "claude-fable-5-2", 1_000_000, 0),
    ])
    r = economy.report(tmp_path, today=date(2026, 11, 25))["rhythms"]

    assert r["steward"]["calls"] == 2
    assert r["steward"]["usd"] == pytest.approx(3.0)
    assert r["steward"]["usd_this_month"] == pytest.approx(2.0)
    assert r["steward"]["models"] == ["claude-haiku-5-5"]
    assert r["dreamer"]["calls"] == 1
    assert r["dreamer"]["usd"] == pytest.approx(1.5)
    assert r["dreamer"]["last"] == "2026-11-24"


def test_a_body_that_never_ran_a_rhythm_reports_zero_not_an_error(tmp_path):
    _ledger(tmp_path, [])
    r = economy.report(tmp_path, today=date(2026, 11, 25))["rhythms"]
    assert r["steward"] == {"calls": 0, "usd": 0.0, "usd_this_month": 0.0, "models": [], "last": None}
    assert r["dreamer"]["calls"] == 0


# ── 3. the screen's one read, and its writes ────────────────────────────────

def _client(tmp_path, **kw):
    from tower.app import create_tower
    sched, agent, cfg = _scheduler(tmp_path, **kw)
    app = create_tower(agent=agent, scheduler=sched)
    return app.test_client(), sched, agent, cfg


def test_the_panel_explains_both_rhythms_and_carries_no_dream(tmp_path):
    client, sched, agent, cfg = _client(tmp_path)
    (cfg / "ambient_state.json").write_text(json.dumps({
        "current_thread": {"seed": "PRIVATE-SEED", "latest": "PRIVATE-LATEST", "status": "open",
                           "opened": "2026-11-25T11:00:00", "tick_count": 2},
        "history": [{"seed": "PRIVATE-OLD", "resolution": "PRIVATE-RESOLUTION"}]}), encoding="utf-8")

    r = client.get("/api/scheduler/rhythms")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "PRIVATE-" not in body

    d = r.get_json()
    by = {x["key"]: x for x in d["rhythms"]}
    assert set(by) == {"steward", "dreamer"}
    for x in by.values():
        assert x["enabled"] is True
        assert x["times"] and x["next_at"]
        assert x["model"] is None and x["effective_model"] == "claude-fable-5-2"
        for part in ("what", "gives", "costs"):
            assert len(x["explain"][part]) > 40, f"{x['key']} explain.{part} is thin"
        assert x["spend"]["calls"] == 0
    assert "[SYSTEM:STEWARD]" in by["steward"]["prompt"]
    assert "[SYSTEM:REFLECTION]" in by["dreamer"]["prompt"]
    assert d["brain"] == {"model": "claude-fable-5-2", "provider": "anthropic"}


def test_the_panel_offers_only_models_the_brain_s_provider_can_serve(tmp_path):
    client, *_ = _client(tmp_path)
    d = client.get("/api/scheduler/rhythms").get_json()
    assert [m["id"] for m in d["models"]] == ["claude-haiku-5-5", "claude-fable-5-2"], "cheapest first"
    assert d["models"][0] == {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "provider": "anthropic",
                              "tier": "fast", "input_per_1m": 1.0, "output_per_1m": 5.0}
    assert "gemini" not in json.dumps(d["models"]).lower()
    assert d["other_providers_note"]


def test_a_model_is_set_and_cleared_through_the_route(tmp_path):
    client, sched, agent, _ = _client(tmp_path)

    r = client.post("/api/scheduler/rhythms", json={"steward_model": "claude-haiku-5-5"})
    assert r.status_code == 200 and r.get_json()["steward_model"] == "claude-haiku-5-5"
    assert agent.rhythm_models == {"steward": "claude-haiku-5-5"}
    by = {x["key"]: x for x in client.get("/api/scheduler/rhythms").get_json()["rhythms"]}
    assert by["steward"]["model"] == by["steward"]["effective_model"] == "claude-haiku-5-5"

    r = client.post("/api/scheduler/rhythms", json={"steward_model": None})
    assert r.status_code == 200 and r.get_json()["steward_model"] is None
    assert agent.rhythm_models == {}


@pytest.mark.parametrize("bad", ["gemini-4-neon", "claude-embed-1", "no-such-model", "", 7, True])
def test_a_model_the_brain_cannot_serve_is_refused(tmp_path, bad):
    client, sched, *_ = _client(tmp_path)
    r = client.post("/api/scheduler/rhythms", json={"dreamer_model": bad})
    assert r.status_code == 400
    assert sched.get_status()["dreamer_model"] is None


# ── the two voices ──────────────────────────────────────────────────────────

def test_the_two_briefs_keep_their_offices_apart():
    from harness import steward_dreamer as sd
    steward, dreamer = sd.steward_prompt(), sd.reflection_prompt("")
    for text in (steward, dreamer):
        assert "commit before you continue" in text.lower()
    assert "[SYSTEM:STEWARD]" in steward and "thread_close" not in steward
    assert "[SYSTEM:REFLECTION]" in dreamer and "thread_close" in dreamer
    assert "bookkeeper" in steward.lower() and "off duty" in dreamer.lower()


def test_heartbeat_model_persists_and_routes_via_tower_api(tmp_path):
    """heartbeat_model can be chosen, cleared, and persisted through /api/scheduler/rhythms,
    published onto agent.rhythm_models['heartbeat'], and refused when cross-vendor."""
    client, sched, agent, _ = _client(tmp_path)

    r = client.post("/api/scheduler/rhythms", json={"heartbeat_model": "claude-haiku-5-5"})
    assert r.status_code == 200
    assert r.get_json()["heartbeat_model"] == "claude-haiku-5-5"
    assert agent.rhythm_models.get("heartbeat") == "claude-haiku-5-5"

    # Persists across a fresh scheduler reading the same state file.
    from harness.scheduler import Scheduler
    sched2 = Scheduler(agent=agent, memory_dir=str(tmp_path / "memory"),
                       config_dir=str(tmp_path / "config"))
    assert sched2.get_status()["heartbeat_model"] == "claude-haiku-5-5"
    assert agent.rhythm_models.get("heartbeat") == "claude-haiku-5-5"

    # Cross-vendor model is refused with 400 and leaves the stored choice intact.
    bad = client.post("/api/scheduler/rhythms", json={"heartbeat_model": "gemini-4-neon"})
    assert bad.status_code == 400
    assert sched.get_status()["heartbeat_model"] == "claude-haiku-5-5"

    # Null clears back to the brain's own model.
    cleared = client.post("/api/scheduler/rhythms", json={"heartbeat_model": None})
    assert cleared.status_code == 200
    assert cleared.get_json()["heartbeat_model"] is None
    assert "heartbeat" not in agent.rhythm_models
