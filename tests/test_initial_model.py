"""The model the agent asks for at boot belongs to the brain it talks to.
Planner-written, protected.

Field bug (2026-10-08, found on an Edge twin): setup writes BERGET_MODEL (or
MISTRAL_MODEL, NEBIUS_MODEL, ...) but not AGENT_MODEL, so the agent booted with
the Claude literal and sent 'claude-sonnet-5' to Berget: every turn failed with
model_not_found. AGENT_MODEL is optional. When it is unset or names a Claude
model, a non-Claude brain with its own default uses that default. Claude-scoped
brains (anthropic, the aedelgard broker) keep the Palantír-recommended default.
"""
from types import SimpleNamespace

import pytest

from harness import agent as agent_mod
from harness.agent import _initial_model


@pytest.fixture(autouse=True)
def _claude_default(monkeypatch):
    monkeypatch.setattr(agent_mod, "_resolve_default_anthropic_model", lambda: "claude-live-default")
    monkeypatch.setattr(agent_mod, "_aedelsten_provider_scope", lambda: "anthropic")


def prov(name, default=None):
    p = SimpleNamespace(name=name)
    if default is not None:
        p.default_model = default
    return p


def test_explicit_model_always_wins():
    assert _initial_model("x-1", "claude-sonnet-5", prov("berget", "g")) == "x-1"


def test_claude_brains_use_agent_model_or_the_live_default():
    assert _initial_model(None, "claude-opus-5-5", prov("anthropic")) == "claude-opus-5-5"
    assert _initial_model(None, "", prov("anthropic")) == "claude-live-default"
    assert _initial_model(None, None, prov("aedelgard", "whatever")) == "claude-live-default"


def test_scope_not_anthropic_falls_back_to_the_literal(monkeypatch):
    monkeypatch.setattr(agent_mod, "_aedelsten_provider_scope", lambda: "other")
    assert _initial_model(None, None, prov("bedrock-nova")) == "claude-sonnet-5"


@pytest.mark.parametrize("name,default", [
    ("berget", "google/gemma-4-31B-it"), ("mistral", "mistral-medium-latest"),
    ("nebius", "deepseek-ai/DeepSeek-V3"), ("openai", "gpt-5.5"), ("gemini", "gemini-2.5-flash"),
    ("melious", "m-1"), ("local", "llama-4"),
])
def test_other_brain_without_agent_model_uses_its_default(name, default):
    assert _initial_model(None, None, prov(name, default)) == default
    assert _initial_model(None, "  ", prov(name, default)) == default


def test_claude_id_on_another_brain_is_replaced_by_its_default():
    assert _initial_model(None, "claude-sonnet-5", prov("berget", "g-1")) == "g-1"
    assert _initial_model(None, "Claude-Opus-5-5", prov("mistral", "m-1")) == "m-1"


def test_a_non_claude_agent_model_is_kept_on_another_brain():
    assert _initial_model(None, "mistral-large-latest", prov("mistral", "mistral-medium-latest")) == "mistral-large-latest"


def test_brain_without_a_default_keeps_the_old_behaviour():
    assert _initial_model(None, "claude-sonnet-5", prov("fallback")) == "claude-sonnet-5"
    assert _initial_model(None, None, prov("fallback")) == "claude-live-default"


def test_the_agent_uses_it():
    src = (agent_mod.__file__)
    text = open(src, encoding="utf-8").read()
    assert "self.model = _initial_model(model, os.environ.get(\"AGENT_MODEL\"), self.provider)" in text
