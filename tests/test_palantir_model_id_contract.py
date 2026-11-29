"""Regression guard for the Palantír /v1/recommend key contract (2026-09-23).

A paying customer's body refused to boot with:

    KeyError: 'model_id'   at harness/agent.py:271  (_resolve_default_anthropic_model)

Root cause was server-side: commit c9b3328 (2026-09-18) renamed the recommend
row key "model_id" -> "id" without notifying any client. Every caller reads
"model_id". The server was fixed to emit BOTH keys; these tests pin the client
half so a boot can never again die on a malformed or renamed remote row.

Cross-boundary discipline (SCARS S001): a remote contract is a destination
boundary — verify the shape you actually consume, and never let a renamed field
raise past a boot path.
"""
from __future__ import annotations

from harness import agent


def test_ranked_model_id_reads_current_key():
    assert agent._ranked_model_id({"model_id": "claude-sonnet-5"}) == "claude-sonnet-5"


def test_ranked_model_id_reads_legacy_id_key():
    """The 2026-09-18 shape — no 'model_id', only 'id'. Must not raise."""
    assert agent._ranked_model_id({"id": "claude-sonnet-5"}) == "claude-sonnet-5"


def test_ranked_model_id_prefers_model_id_when_both_present():
    assert agent._ranked_model_id(
        {"id": "a", "model_id": "b"}) == "b"


def test_ranked_model_id_returns_none_on_empty_or_missing():
    assert agent._ranked_model_id({}) is None
    assert agent._ranked_model_id({"model_id": ""}) is None
    assert agent._ranked_model_id({"id": ""}) is None
    assert agent._ranked_model_id({"model_id": 123}) is None  # non-str
    assert agent._ranked_model_id(None) is None
    assert agent._ranked_model_id("not-a-dict") is None


def test_default_model_survives_a_legacy_row(monkeypatch):
    """THE BUG: a legacy row (only 'id') must NOT crash the boot path."""
    monkeypatch.setattr(agent, "_query_aedelsten",
                        lambda **k: [{"id": "claude-sonnet-5", "score": 10.0}])
    assert agent._resolve_default_anthropic_model() == "claude-sonnet-5"


def test_default_model_survives_a_malformed_row(monkeypatch):
    """A row with no id at all falls back to the literal, never raises."""
    monkeypatch.setattr(agent, "_query_aedelsten",
                        lambda **k: [{"score": 10.0, "provider": "anthropic"}])
    assert agent._resolve_default_anthropic_model() == "claude-sonnet-5"


def test_default_model_survives_empty_ranked(monkeypatch):
    monkeypatch.setattr(agent, "_query_aedelsten", lambda **k: [])
    assert agent._resolve_default_anthropic_model() == "claude-sonnet-5"
