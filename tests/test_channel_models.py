"""A channel's own brain: env pairs, Tower choices, routing and the route."""
import json
from types import SimpleNamespace

from harness import channel_models as cm
from harness import tier_routing as tr

DISCORD = "100000000000000001"


def _agent(**kw):
    base = dict(model="gemini-4-neon", provider=SimpleNamespace(name="gemini"),
                max_tokens=16384, thinking_budget=0, _thinking_param=lambda: None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_unset_changes_nothing():
    assert tr.resolve_turn_route(_agent(), "user", DISCORD, "hi", env={}) == ("gemini-4-neon", None)


def test_env_pair_routes_the_channel_and_only_that_channel():
    env = {cm.ENV: f" {DISCORD}=gemini-4-hydrogen , junk, x= "}
    assert tr.resolve_turn_route(_agent(), "user", DISCORD, "hi", env=env)[0] == "gemini-4-hydrogen"
    assert tr.resolve_turn_route(_agent(), "user", "tower", "hi", env=env)[0] == "gemini-4-neon"


def test_tower_choice_wins_over_env_and_cross_vendor_is_ignored():
    env = {cm.ENV: f"{DISCORD}=gemini-4-hydrogen"}
    a = _agent(channel_models={DISCORD: "gemini-4-carbon"})
    assert tr.resolve_turn_route(a, "user", DISCORD, "hi", env=env)[0] == "gemini-4-carbon"
    a = _agent(channel_models={DISCORD: "claude-haiku-5-5"})
    assert tr.resolve_turn_route(a, "user", DISCORD, "hi", env={})[0] == "gemini-4-neon"


def test_heartbeat_channel_pick_runs_without_thinking():
    a = _agent(
        channel_models={"heartbeat": "gemini-4-hydrogen"},
        thinking_budget=8000,
        _thinking_param=lambda: {"type": "enabled", "budget_tokens": 8000},
    )
    assert tr.resolve_turn_route(a, "system", "heartbeat", "tick", env={}) == ("gemini-4-hydrogen", None)


def test_heartbeat_channel_pick_outranks_legacy_rhythm_model():
    a = _agent(
        channel_models={"heartbeat": "gemini-4-hydrogen"},
        rhythm_models={"heartbeat": "gemini-4-carbon"},
        thinking_budget=8000,
        _thinking_param=lambda: {"type": "enabled", "budget_tokens": 8000},
    )
    assert tr.resolve_turn_route(a, "system", "heartbeat", "tick", env={}) == ("gemini-4-hydrogen", None)


def test_load_save_round_trip_and_bad_file(tmp_path):
    assert cm.load(tmp_path) == {}
    (tmp_path / cm.FILE_NAME).write_text("not json", encoding="utf-8")
    assert cm.load(tmp_path) == {}
    nested = tmp_path / "sub"
    cm.save(nested, {DISCORD: "gemini-4-hydrogen"})
    assert cm.load(nested) == {DISCORD: "gemini-4-hydrogen"}
    assert [p.name for p in nested.iterdir()] == [cm.FILE_NAME]


def test_route_sets_and_clears_a_channel(tmp_path, monkeypatch):
    from flask import Flask
    from tower.channel_model_routes import register_channel_models

    monkeypatch.setattr(cm, "model_options",
                        lambda agent, root: ([{"id": "gemini-4-hydrogen"}], None))
    monkeypatch.delenv(cm.ENV, raising=False)
    agent = _agent()
    app = Flask(__name__)
    register_channel_models(app, agent, tmp_path)
    c = app.test_client()

    r = c.post("/api/channel-models", json={"channel": DISCORD, "model": "gemini-4-hydrogen"})
    assert r.status_code == 200 and agent.channel_models == {DISCORD: "gemini-4-hydrogen"}
    assert json.loads((tmp_path / cm.FILE_NAME).read_text())[DISCORD] == "gemini-4-hydrogen"
    assert tr.resolve_turn_route(agent, "user", DISCORD, "hi", env={})[0] == "gemini-4-hydrogen"

    assert c.post("/api/channel-models", json={"channel": DISCORD, "model": "gpt-9"}).status_code == 400
    assert c.post("/api/channel-models", json={"model": None}).status_code == 400

    r = c.post("/api/channel-models", json={"channel": DISCORD, "model": None})
    assert r.status_code == 200 and agent.channel_models == {}
    assert c.get("/api/channel-models").get_json()["chosen"] == {}


def test_route_lists_channels_seen_in_the_cost_ledger(tmp_path, monkeypatch):
    from flask import Flask
    from harness import cost_ledger
    from tower.channel_model_routes import register_channel_models

    monkeypatch.setattr(cm, "model_options", lambda agent, root: ([], None))
    mem = tmp_path / "memory"
    for ch in ("tower", DISCORD, "heartbeat", DISCORD):
        cost_ledger.record(mem, "m", "p", {}, channel=ch)
    cost_ledger.record(mem, "m", "p", {})
    agent = _agent(memory=SimpleNamespace(memory_dir=str(mem)))
    app = Flask(__name__)
    register_channel_models(app, agent, tmp_path)
    assert app.test_client().get("/api/channel-models").get_json()["seen"] == [DISCORD, "heartbeat", "tower"]
