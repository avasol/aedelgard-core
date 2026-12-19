"""SHELVES AND PRACTICES (harness/practices.py, tower/practices_routes.py).

A practice is a Markdown file with its own flags. Nothing runs until the person
ticks it; a tick holds only for the text they read; a run stays inside the
practice's times, days, tier, model and monthly spend cap.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import background_turns, extensions, practices as pr, tier_routing

FILE = """---
title: Empty the bin
what: Report what is in the bin.
times: 10:00, 16:00
days: workdays
runs_on: this body
tier: green
model: {model}
spend_cap_usd_month: {cap}
persona: {persona}
results: log
objective: Keep the machine tidy
touches: the recycle bin listing
---
List what is in the bin and say how big it is.
"""


def _own(root: Path, shelf="steward", slug="empty-the-bin", **kw):
    vals = {"model": "", "cap": "0.50", "persona": "steward"}
    vals.update(kw)
    path = root / "practices" / shelf / f"{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FILE.format(**vals), encoding="utf-8")
    return path


def _get(root, pid="mine/steward/empty-the-bin"):
    return pr.find(root, pid)


# ── reading ──────────────────────────────────────────────────────────────────

def test_the_built_in_shelves_carry_the_steward_and_the_dreamer_unticked(tmp_path):
    extensions.seed_builtin(tmp_path)
    found = {p["id"]: p for p in pr.discover(tmp_path)}
    books = found["aedelgard-shelves/steward/check-the-books"]
    assert books["persona"] == "steward" and books["problems"] == []
    assert books["times"] == ["10:00", "16:00"] and books["spend_cap_usd_month"] == 1.0
    assert "aedelgard-shelves/dreamer/free-play" in found
    assert "aedelgard-shelves/dreamer/architecture-image" in found
    audit = found["aedelgard-shelves/steward/audit-the-stable-block"]
    assert audit["problems"] == [] and audit["persona"] == "steward"
    assert audit["days"] == ["mon"] and audit["spend_cap_usd_month"] == 0.5
    assert "never edits the prompt" in audit["what"] and "read only" in audit["touches"]
    state = pr.read_state(tmp_path)
    assert all(pr.tick_state(p, state) == "unticked" for p in found.values())


def test_flags_are_read_off_the_file(tmp_path):
    _own(tmp_path, model="claude-haiku-5-5")
    p = _get(tmp_path)
    assert p["title"] == "Empty the bin"
    assert p["days"] == ["mon", "tue", "wed", "thu", "fri"]
    assert p["model"] == "claude-haiku-5-5"
    assert p["objective"] == "Keep the machine tidy"
    assert p["brief"] == "List what is in the bin and say how big it is."
    assert p["channel"] == "practice:mine/steward/empty-the-bin"


@pytest.mark.parametrize("swap, problem", [
    (("spend_cap_usd_month: 0.50", "spend_cap_usd_month:"), "No spend cap"),
    (("tier: green", "tier: red"), "Only green tier"),
    (("runs_on: this body", "runs_on: cloud"), "runs only on this body"),
    (("times: 10:00, 16:00", "times: noon"), "No valid times"),
])
def test_a_practice_outside_the_boundaries_cannot_be_ticked(tmp_path, swap, problem):
    path = _own(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace(*swap), encoding="utf-8")
    p = _get(tmp_path)
    assert any(problem in msg for msg in p["problems"])
    with pytest.raises(ValueError):
        pr.set_tick(tmp_path, p["id"], True, p["hash"])


# ── the tick ─────────────────────────────────────────────────────────────────

def test_a_tick_holds_only_for_the_text_that_was_read(tmp_path):
    path = _own(tmp_path)
    p = _get(tmp_path)
    with pytest.raises(ValueError):
        pr.set_tick(tmp_path, p["id"], True, "not-the-text-shown")
    pr.set_tick(tmp_path, p["id"], True, p["hash"])
    assert pr.tick_state(_get(tmp_path), pr.read_state(tmp_path)) == "ticked"

    path.write_text(path.read_text(encoding="utf-8") + "\nAlso empty it.\n", encoding="utf-8")
    assert pr.tick_state(_get(tmp_path), pr.read_state(tmp_path)) == "changed"

    pr.set_tick(tmp_path, p["id"], False)
    assert pr.tick_state(_get(tmp_path), pr.read_state(tmp_path)) == "unticked"
    outcomes = [r["outcome"] for r in pr.runs(tmp_path)]
    assert outcomes == ["unticked", "ticked"]


# ── when it runs ─────────────────────────────────────────────────────────────

def test_only_a_ticked_practice_in_its_slot_and_day_is_due(tmp_path):
    _own(tmp_path)
    p = _get(tmp_path)
    tuesday_1005 = datetime(2026, 12, 15, 10, 5)
    saturday_1005 = datetime(2026, 12, 19, 10, 5)
    tuesday_1030 = datetime(2026, 12, 15, 10, 30)
    assert pr.due([p], pr.read_state(tmp_path), tuesday_1005) == []

    pr.set_tick(tmp_path, p["id"], True, p["hash"])
    state = pr.read_state(tmp_path)
    [(hit, key)] = pr.due([p], state, tuesday_1005)
    assert hit["id"] == p["id"] and key == f"2026-12-15 10:00 {p['id']}"
    assert pr.due([p], state, saturday_1005) == []
    assert pr.due([p], state, tuesday_1030) == []   # past the grace
    state["fired"].append(key)
    assert pr.due([p], state, tuesday_1005) == []   # fired once, never twice


# ── a run ────────────────────────────────────────────────────────────────────

def _ledger(root, channel, usd_input_tokens):
    mem = root / "memory"
    mem.mkdir(exist_ok=True)
    (root / "aedelsten-catalogue.json").write_text(json.dumps({"models": [
        {"id": "claude-haiku-5-5", "provider": "anthropic", "chat": True,
         "cost": {"input_per_1m": 1.0, "output_per_1m": 5.0}}]}), encoding="utf-8")
    row = {"ts": datetime.now().isoformat(), "model": "claude-haiku-5-5", "provider": "anthropic",
           "channel": channel, "input": usd_input_tokens, "cache_read": 0, "cache_write": 0, "output": 0}
    with (mem / "cost_ledger.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _fake_silent(monkeypatch, seen):
    async def fake(scheduler, prompt, channel_id, shape=None):
        seen.append({"prompt": prompt, "channel": channel_id, "shape": shape,
                     "model": tier_routing.rhythm_model(scheduler.agent, channel_id)})
        return "Bin: 3 files, 2 MB."
    monkeypatch.setattr("harness.practices.send_agent_silent", fake)


def _sched():
    return SimpleNamespace(agent=SimpleNamespace(provider=SimpleNamespace(name="anthropic")))


def test_a_ticked_practice_runs_on_its_own_model_in_the_stewards_office(tmp_path, monkeypatch):
    _own(tmp_path, model="claude-haiku-5-5")
    p = _get(tmp_path)
    pr.set_tick(tmp_path, p["id"], True, p["hash"])
    seen = []
    _fake_silent(monkeypatch, seen)
    row = asyncio.run(pr.run(_sched(), p, tmp_path))
    assert row["outcome"] == "ran" and row["said"] == "Bin: 3 files, 2 MB."
    [turn] = seen
    assert turn["channel"] == p["channel"]
    assert turn["model"] == "claude-haiku-5-5"
    assert turn["shape"]["persona"].startswith("# The Steward")
    assert "Green tier only" in turn["prompt"] and "$0.50 this month" in turn["prompt"]
    assert "It may touch: the recycle bin listing" in turn["prompt"]
    assert pr.model_for(p["channel"]) is None   # the choice ends with the turn


def test_the_minds_own_voice_rides_the_minds_own_prompt(tmp_path, monkeypatch):
    _own(tmp_path, shelf="dreamer", slug="doodle", persona="mind")
    p = _get(tmp_path, "mine/dreamer/doodle")
    pr.set_tick(tmp_path, p["id"], True, p["hash"])
    seen = []
    _fake_silent(monkeypatch, seen)
    asyncio.run(pr.run(_sched(), p, tmp_path))
    assert seen[0]["shape"] is None and seen[0]["model"] is None


def test_the_spend_cap_stops_a_run_before_any_model_call(tmp_path, monkeypatch):
    _own(tmp_path)
    p = _get(tmp_path)
    pr.set_tick(tmp_path, p["id"], True, p["hash"])
    _ledger(tmp_path, p["channel"], 600_000)          # $0.60 of a $0.50 cap
    _ledger(tmp_path, "tower", 9_000_000)             # the conversation does not count
    assert pr.month_spend(tmp_path, p["channel"]) == pytest.approx(0.60)
    seen = []
    _fake_silent(monkeypatch, seen)
    row = asyncio.run(pr.run(_sched(), p, tmp_path))
    assert seen == [] and row["outcome"] == "skipped" and "Spend cap reached" in row["note"]


def test_an_unticked_or_changed_practice_never_runs(tmp_path, monkeypatch):
    path = _own(tmp_path)
    p = _get(tmp_path)
    seen = []
    _fake_silent(monkeypatch, seen)
    assert asyncio.run(pr.run(_sched(), p, tmp_path))["outcome"] == "skipped"
    pr.set_tick(tmp_path, p["id"], True, p["hash"])
    path.write_text(path.read_text(encoding="utf-8").replace("bin", "Downloads"), encoding="utf-8")
    assert asyncio.run(pr.run(_sched(), _get(tmp_path), tmp_path))["outcome"] == "skipped"
    assert seen == []


# ── a practice turn is a background turn ─────────────────────────────────────

def test_a_practice_turn_is_background_and_named_by_its_shelf():
    ch = "practice:mine/steward/empty-the-bin"
    assert background_turns.is_background_channel(ch)
    assert not background_turns.is_background_channel("practices")
    agent = SimpleNamespace(_running_turns={"t1", "t2"},
                            _running_channels={"t1": ch, "t2": "tower"})
    busy, bg = background_turns.split(agent)
    assert busy is True
    assert bg == [{"channel": ch, "name": "Steward", "turn_id": "t1"}]


def test_a_practice_can_never_page_for_an_approval():
    from harness.agent import is_background_channel
    assert is_background_channel("practice:aedelgard-shelves/dreamer/free-play")


# ── the Tower ────────────────────────────────────────────────────────────────

def _client(tmp_path):
    from flask import Flask
    from tower.practices_routes import register_practices_routes
    app = Flask(__name__)
    (tmp_path / "memory").mkdir(exist_ok=True)
    sched = SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(memory_dir=str(tmp_path / "memory"))),
                            _loop=None)
    register_practices_routes(app, sched)
    return app.test_client()


def test_the_tower_reads_ticks_and_refuses_a_stale_tick(tmp_path):
    extensions.seed_builtin(tmp_path)
    _own(tmp_path)
    c = _client(tmp_path)
    view = c.get("/api/practices").get_json()
    assert [s["id"] for s in view["shelves"]] == ["steward", "dreamer"]
    mine = next(p for p in view["shelves"][0]["practices"] if p["source"] == "mine")
    assert mine["tick"] == "unticked" and "List what is in the bin" in mine["text"]
    assert "path" not in mine

    r = c.post("/api/practices/tick", json={"id": mine["id"], "ticked": True, "hash": "stale"})
    assert r.status_code == 409
    r = c.post("/api/practices/tick", json={"id": mine["id"], "ticked": True, "hash": mine["hash"]})
    assert r.status_code == 200
    ticked = next(p for p in r.get_json()["shelves"][0]["practices"] if p["id"] == mine["id"])
    assert ticked["tick"] == "ticked"
    assert c.post("/api/practices/tick", json={"id": mine["id"], "ticked": "yes"}).status_code == 400
    assert c.post("/api/practices/tick", json={"id": "nope", "ticked": False}).status_code == 404


def test_run_now_is_refused_until_ticked(tmp_path):
    _own(tmp_path)
    c = _client(tmp_path)
    r = c.post("/api/practices/run", json={"id": "mine/steward/empty-the-bin"})
    assert r.status_code == 409


def test_concurrent_run_of_same_practice_is_skipped_without_clearing_model(tmp_path, monkeypatch):
    _own(tmp_path, slug="one", model="claude-haiku-4-5")
    _own(tmp_path, slug="two", model="claude-haiku-4-5")
    p1 = _get(tmp_path, "mine/steward/one")
    p2 = _get(tmp_path, "mine/steward/two")
    pr.set_tick(tmp_path, p1["id"], True, p1["hash"])
    pr.set_tick(tmp_path, p2["id"], True, p2["hash"])

    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def fake_silent(scheduler, prompt, channel_id, shape=None):
            calls.append((channel_id, pr.model_for(channel_id)))
            if channel_id == p1["channel"]:
                started.set()
                await release.wait()
            return "done"

        monkeypatch.setattr("harness.practices.send_agent_silent", fake_silent)
        t1 = asyncio.create_task(pr.run(_sched(), p1, tmp_path))
        await started.wait()

        assert pr.is_running(p1["id"]) is True
        # Second concurrent run of the same practice is skipped and preserves _MODELS[channel]
        dup = await pr.run(_sched(), p1, tmp_path, why="run now, by you")
        assert dup["outcome"] == "skipped"
        assert "already running" in dup["note"].lower()
        assert pr.model_for(p1["channel"]) == "claude-haiku-4-5"

        # A different practice can still run concurrently
        other = await pr.run(_sched(), p2, tmp_path)
        assert other["outcome"] == "ran"

        release.set()
        first = await t1
        assert first["outcome"] == "ran"
        assert pr.is_running(p1["id"]) is False
        assert pr.model_for(p1["channel"]) is None
        assert len(calls) == 2

        # After completion, running p1 again succeeds
        again = await pr.run(_sched(), p1, tmp_path)
        assert again["outcome"] == "ran"

    asyncio.run(scenario())


def test_in_flight_lock_releases_after_error(tmp_path, monkeypatch):
    _own(tmp_path, slug="flaky")
    p = _get(tmp_path, "mine/steward/flaky")
    pr.set_tick(tmp_path, p["id"], True, p["hash"])

    async def boom(scheduler, prompt, channel_id, shape=None):
        raise RuntimeError("transient error")

    monkeypatch.setattr("harness.practices.send_agent_silent", boom)
    with pytest.raises(RuntimeError, match="transient error"):
        asyncio.run(pr.run(_sched(), p, tmp_path))
    assert pr.is_running(p["id"]) is False


def test_run_now_returns_409_while_practice_is_in_flight(tmp_path, monkeypatch):
    _own(tmp_path)
    p = _get(tmp_path)
    pr.set_tick(tmp_path, p["id"], True, p["hash"])
    c = _client(tmp_path)
    monkeypatch.setattr(pr, "is_running", lambda pid: pid == p["id"])
    r = c.post("/api/practices/run", json={"id": p["id"]})
    assert r.status_code == 409
    assert "already running" in r.get_json()["error"].lower()
