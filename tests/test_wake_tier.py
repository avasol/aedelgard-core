"""The wake tier: a one-shot self-wake may run on its own model (AGENT_WAKE_MODEL).

Unset, a wake stays on the agent's own brain, exactly as before."""
from types import SimpleNamespace

from harness import tier_routing as tr


def _agent(model="gemini-4-neon", provider_name="gemini"):
    return SimpleNamespace(model=model, provider=SimpleNamespace(name=provider_name),
                           max_tokens=16384, thinking_budget=0, _thinking_param=lambda: None)


def test_wake_channel_is_its_own_tier():
    assert tr.classify_tier("system", "wake", "[wake] carry on") == "wake"
    assert tr.classify_tier("wake", "tower", "carry on") == "wake"
    # A heartbeat marker still wins: the narrower classification.
    assert tr.classify_tier("system", "wake", "[SYSTEM:HEARTBEAT] tick") == "heartbeat"


def test_wake_without_env_stays_on_the_agents_brain():
    a = _agent()
    assert tr.resolve_turn_route(a, "system", "wake", "carry on", env={}) == ("gemini-4-neon", None)


def test_wake_model_is_honoured_and_cross_vendor_ignored():
    a = _agent()
    assert tr.resolve_turn_route(
        a, "system", "wake", "carry on", env={"AGENT_WAKE_MODEL": "gemini-4-carbon"})[0] == "gemini-4-carbon"
    assert tr.resolve_turn_route(
        a, "system", "wake", "carry on", env={"AGENT_WAKE_MODEL": "claude-haiku-5-5"})[0] == "gemini-4-neon"


def test_ledger_records_the_model_that_ran(tmp_path):
    """A tier model must be priced as itself, not as the agent's own brain."""
    import json
    from harness import agent as ag

    a = ag.GaladrielAgent.__new__(ag.GaladrielAgent)
    a.model = "gemini-4-neon"
    a.provider = SimpleNamespace(name="gemini")
    a.memory = SimpleNamespace(memory_dir=tmp_path)
    usage = SimpleNamespace(input_tokens=10, cache_read_input_tokens=0,
                            cache_creation_input_tokens=0, output_tokens=5)
    a._turn_model = "gemini-4-carbon"
    a._log_usage(SimpleNamespace(usage=usage), channel_id="heartbeat")
    a._log_usage(SimpleNamespace(usage=usage), channel_id="heartbeat")
    rows = [json.loads(l) for l in (tmp_path / "cost_ledger.jsonl").read_text().splitlines()]
    assert [r["model"] for r in rows] == ["gemini-4-carbon", "gemini-4-neon"]
