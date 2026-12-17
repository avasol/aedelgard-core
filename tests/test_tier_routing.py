"""Acceptance tests for harness/tier_routing.py (Wave 1).

Spec: docs/SPEC_sol62_gemini4_tier_routing.md §2.3.
Protected contract — worker drones may never edit this file.
"""
from types import SimpleNamespace
import pytest

from harness import tier_routing as tr


def _agent(model="gemini-4-neon", provider_name="gemini", thinking=None, max_tokens=16384, rungs=None):
    prov = SimpleNamespace(name=provider_name)
    if rungs is not None:
        prov._rungs = rungs
    return SimpleNamespace(
        model=model,
        provider=prov,
        max_tokens=max_tokens,
        thinking_budget=4096 if thinking else 0,
        _thinking_param=lambda: thinking,
    )


# ── Tier classification ──────────────────────────────────────────────────────

@pytest.mark.parametrize("origin,channel_id,msg,want", [
    ("heartbeat", "default", "check status", "heartbeat"),
    ("system", "heartbeat", "tick", "heartbeat"),
    ("system", "tower", "[SYSTEM:HEARTBEAT:WATCH] check pid", "heartbeat"),
    ("system", "tower", [{"type": "text", "text": "[SYSTEM:HEARTBEAT] ping"}], "heartbeat"),
    ("reflection", "default", "reflect", "reflection"),
    ("dream", "default", "dream", "reflection"),
    ("goodnight", "default", "sleep", "reflection"),
    ("system", "goodnight", "wrap up", "reflection"),
    ("system", "reflection", "nightly", "reflection"),
    ("system", "tower", "[SYSTEM:REFLECTION] think deeply", "reflection"),
    ("system", "tower", "[SYSTEM:GOODNIGHT] goodnight", "reflection"),
    ("system", "tower", "[SYSTEM:DREAM] dream tick", "reflection"),
    ("user", "tower", "fix this bug", "interactive"),
    ("user", "discord-123", "hello", "interactive"),
    (None, None, "hello", "interactive"),
])
def test_classify_tier(origin, channel_id, msg, want):
    assert tr.classify_tier(origin, channel_id, msg) == want


# ── Provider family inference & cross-provider safety ────────────────────────

@pytest.mark.parametrize("model_id,family", [
    ("gemini-4-neon", "gemini"),
    ("models/gemini-4-hydrogen", "gemini"),
    ("claude-opus-5", "anthropic"),
    ("gpt-6.2-sol", "openai"),
    ("o3-mini", "openai"),
    ("mistral-large", "mistral"),
    ("amazon.nova-pro-v1:0", "bedrock"),
    ("custom/my-local-model", None),
    ("", None),
    (None, None),
])
def test_infer_provider_family(model_id, family):
    assert tr.infer_provider_family(model_id) == family


def test_provider_accepts_model_blocks_cross_vendor():
    assert tr.provider_accepts_model(SimpleNamespace(name="gemini"), "gemini-4-hydrogen") is True
    assert tr.provider_accepts_model(SimpleNamespace(name="anthropic"), "gemini-4-hydrogen") is False
    assert tr.provider_accepts_model(SimpleNamespace(name="openai"), "claude-haiku-4-5") is False
    assert tr.provider_accepts_model(SimpleNamespace(name="openai"), "gpt-6.2-sol") is True
    assert tr.provider_accepts_model(SimpleNamespace(name="aedelgard"), "gemini-4-hydrogen") is True
    assert tr.provider_accepts_model(SimpleNamespace(name="custom"), "my-model") is True


def test_provider_accepts_model_fallback_checks_rungs():
    fb_ok = SimpleNamespace(name="fallback", _rungs=[
        SimpleNamespace(label="anthropic", model="claude-opus-5"),
        SimpleNamespace(label="gemini", model="gemini-4-neon"),
    ])
    fb_no = SimpleNamespace(name="fallback", _rungs=[
        SimpleNamespace(label="anthropic", model="claude-opus-5"),
    ])
    assert tr.provider_accepts_model(fb_ok, "gemini-4-hydrogen") is True
    assert tr.provider_accepts_model(fb_no, "gemini-4-hydrogen") is False


# ── Turn route resolution ────────────────────────────────────────────────────

def test_unset_env_is_noop_and_never_mutates_agent():
    base_t = {"type": "enabled", "budget_tokens": 4096}
    a = _agent(model="gemini-4-neon", provider_name="gemini", thinking=base_t)
    m, t = tr.resolve_turn_route(a, "heartbeat", "heartbeat", "[SYSTEM:HEARTBEAT] tick", env={})
    assert m == "gemini-4-neon"
    assert t == base_t
    assert a.model == "gemini-4-neon"
    assert a.thinking_budget == 4096


def test_heartbeat_tier_routes_to_hydrogen_and_defaults_thinking_off():
    base_t = {"type": "enabled", "budget_tokens": 4096}
    a = _agent(model="gemini-4-neon", provider_name="gemini", thinking=base_t)
    env = {"AGENT_HEARTBEAT_MODEL": "gemini-4-hydrogen"}
    m, t = tr.resolve_turn_route(a, "system", "heartbeat", "[SYSTEM:HEARTBEAT:WATCH] check", env=env)
    assert m == "gemini-4-hydrogen"
    assert t is None
    assert a.model == "gemini-4-neon"  # unchanged


def test_heartbeat_tier_honours_explicit_thinking_level():
    a = _agent(model="gemini-4-neon", provider_name="gemini", thinking=None)
    env = {
        "AGENT_HEARTBEAT_MODEL": "gemini-4-hydrogen",
        "AGENT_HEARTBEAT_THINKING_LEVEL": "low",
    }
    m, t = tr.resolve_turn_route(a, "heartbeat", "heartbeat", "ping", env=env)
    assert m == "gemini-4-hydrogen"
    assert t["level"] == "low"
    assert t["budget_tokens"] == 1024


def test_reflection_tier_routes_to_carbon_with_xhigh():
    a = _agent(model="gemini-4-neon", provider_name="gemini", thinking=None, max_tokens=32768)
    env = {
        "AGENT_REFLECTION_MODEL": "gemini-4-carbon",
        "AGENT_REFLECTION_THINKING_LEVEL": "xhigh",
    }
    m, t = tr.resolve_turn_route(a, "system", "reflection", "[SYSTEM:REFLECTION] ponder", env=env)
    assert m == "gemini-4-carbon"
    assert t["level"] == "xhigh"
    assert t["budget_tokens"] >= 32768
    assert a.model == "gemini-4-neon"


def test_interactive_tier_stays_on_agent_model_and_applies_optional_level():
    a = _agent(model="gemini-4-neon", provider_name="gemini", thinking=None)
    env = {
        "AGENT_HEARTBEAT_MODEL": "gemini-4-hydrogen",
        "AGENT_REFLECTION_MODEL": "gemini-4-carbon",
        "AGENT_INTERACTIVE_THINKING_LEVEL": "medium",
    }
    m, t = tr.resolve_turn_route(a, "user", "tower", "build this feature", env=env)
    assert m == "gemini-4-neon"
    assert t["level"] == "medium"
    assert t["budget_tokens"] == 4096


def test_cross_vendor_tier_env_is_ignored_safely():
    base_t = {"type": "enabled", "budget_tokens": 4096}
    a = _agent(model="claude-opus-5", provider_name="anthropic", thinking=base_t)
    env = {
        "AGENT_HEARTBEAT_MODEL": "gemini-4-hydrogen",
        "AGENT_REFLECTION_MODEL": "gemini-4-carbon",
    }
    m_hb, t_hb = tr.resolve_turn_route(a, "heartbeat", "heartbeat", "tick", env=env)
    m_ref, _ = tr.resolve_turn_route(a, "reflection", "reflection", "think", env=env)
    assert m_hb == "claude-opus-5"
    assert t_hb == base_t
    assert m_ref == "claude-opus-5"


# ── Supreme model override helper ────────────────────────────────────────────

def test_supreme_model_override_prefers_supreme_then_reflection_within_vendor():
    assert tr.supreme_model_override("google", env={
        "AGENT_REFLECTION_MODEL": "gemini-4-carbon",
    }) == "gemini-4-carbon"
    assert tr.supreme_model_override("gemini", env={
        "AGENT_SUPREME_MODEL": "gemini-4-neon",
        "AGENT_REFLECTION_MODEL": "gemini-4-carbon",
    }) == "gemini-4-neon"
    # Cross-vendor ignored
    assert tr.supreme_model_override("anthropic", env={
        "AGENT_REFLECTION_MODEL": "gemini-4-carbon",
    }) is None
    assert tr.supreme_model_override("gemini", env={}) is None


def test_rhythm_model_supports_heartbeat_and_outranks_env():
    """heartbeat is a first-class rhythm channel: agent.rhythm_models['heartbeat']
    outranks AGENT_HEARTBEAT_MODEL, keeps thinking off, and refuses cross-vendor."""
    a = _agent(model="gemini-4-neon", provider_name="gemini",
               thinking={"type": "enabled", "budget_tokens": 4096})
    a.rhythm_models = {"heartbeat": "gemini-4-hydrogen"}
    assert tr.rhythm_model(a, "heartbeat") == "gemini-4-hydrogen"

    m, t = tr.resolve_turn_route(
        a, "system", "heartbeat", "[SYSTEM:HEARTBEAT]",
        env={"AGENT_HEARTBEAT_MODEL": "gemini-4-carbon"},
    )
    assert m == "gemini-4-hydrogen"
    assert t is None

    # Cross-vendor rhythm pick is refused and falls back cleanly.
    a.rhythm_models = {"heartbeat": "claude-haiku-5-5"}
    assert tr.rhythm_model(a, "heartbeat") is None
    m2, _ = tr.resolve_turn_route(a, "system", "heartbeat", "[SYSTEM:HEARTBEAT]", env={})
    assert m2 == "gemini-4-neon"
