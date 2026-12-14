"""THE MEASURED CEILING — per-model history ceiling, deep cut, fit once per rung.

No network, no provider. Run:
    python -m pytest tests/test_measured_ceiling.py -q
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from harness import context_ceiling as cc  # noqa: E402
from harness.agent import (  # noqa: E402
    GaladrielAgent,
    _estimate_msg_tokens,
    _is_request_too_large_error,
    _resolve_history_token_budget,
)
from harness.provider_routing import place_responses_system  # noqa: E402

ASTRA = {"id": "gpt-6.3-astra", "context_window": 1_050_000,
         "context_window_source": "models.dev",
         "cost_ladder": {"context_step": {"above_tokens": 272_000}}}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("AGENT_HISTORY_TOKEN_BUDGET", raising=False)
    monkeypatch.delenv("AEDELGARD_ROLLOVER_IDLE_S", raising=False)
    monkeypatch.setattr(cc, "_ROWS", {})


# ── the ceiling ─────────────────────────────────────────────────────


def test_no_catalogue_row_keeps_the_old_rule():
    assert _resolve_history_token_budget(1_000_000) == 150_000
    assert _resolve_history_token_budget(200_000, "unknown-model") == 140_000
    assert cc.budget(100_000)[1] == "default"


def test_price_step_sets_the_ceiling_under_it():
    cc.remember("gpt-6.3-astra", ASTRA)
    value, source = cc.budget(200_000, "GPT-6.3-astra")
    assert (value, source) == (204_000, "price_step")
    assert value < 272_000


def test_placeholder_window_is_unknown():
    row = {"context_window": 128_000, "context_window_source": "placeholder"}
    assert cc.real_window(row) is None
    # falls back to the caller's window and the old default
    assert cc.budget(200_000, row=row) == (140_000, "default")


def test_known_real_window_without_step_uses_a_share_of_it():
    row = {"context_window": 1_000_000, "context_window_source": "provider_api"}
    assert cc.budget(200_000, row=row) == (250_000, "catalogue_window")
    small = {"context_window": 200_000}
    assert cc.budget(200_000, row=small)[0] == 140_000  # 70% clamp still binds


def test_env_still_wins(monkeypatch):
    monkeypatch.setenv("AGENT_HISTORY_TOKEN_BUDGET", "90000")
    assert cc.budget(1_050_000, row=ASTRA) == (90_000, "env")


def test_flattened_context_step_is_read_too():
    assert cc.price_step({"context_step": {"above_tokens": 100_000}}) == 100_000
    assert cc.price_step({"cost_ladder": {}}) is None


def test_cache_idle_follows_provider_ttl(monkeypatch):
    monkeypatch.delenv("AEDELGARD_CACHE_TTL", raising=False)
    assert cc.cache_idle_s("anthropic", 300.0) == 3600.0
    monkeypatch.setenv("AEDELGARD_CACHE_TTL", "5m")
    assert cc.cache_idle_s("anthropic", 300.0) == 300.0
    assert cc.cache_idle_s("openai", 300.0) == 1800.0
    assert cc.cache_idle_s("gemini", 300.0) == 300.0
    monkeypatch.setenv("AEDELGARD_ROLLOVER_IDLE_S", "120")
    assert cc.cache_idle_s("openai", 120.0) == 120.0


def test_fingerprint_ignores_cache_control():
    a = {"role": "user", "content": [{"type": "text", "text": "x"}]}
    b = {"role": "user", "content": [{"type": "text", "text": "x",
                                       "cache_control": {"type": "ephemeral"}}]}
    assert cc.fingerprint(a) == cc.fingerprint(b)


# ── deep cut at the turn boundary ───────────────────────────────────


def _bare_agent(budget):
    a = object.__new__(GaladrielAgent)
    a.history_token_budget = budget
    a.history_max_messages = 1000
    a._post_recovery_archive_tag = {}
    return a


def _turns(n, size=4000):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"q{i} " + "x" * size})
        out.append({"role": "assistant", "content": f"a{i} " + "y" * size})
    return out


def test_trim_cuts_to_low_water_not_just_under_the_ceiling():
    msgs = _turns(20)
    total = sum(_estimate_msg_tokens(m) for m in msgs)
    ceiling = int(total * 0.9)
    a = _bare_agent(ceiling)
    a._trim_history(msgs)
    kept = sum(_estimate_msg_tokens(m) for m in msgs)
    bridge = _estimate_msg_tokens(msgs[0])  # the context bridge rides the head
    assert kept - bridge <= cc.low_water(ceiling)
    assert kept < ceiling // 2
    assert msgs[0]["role"] == "user"
    # the next turn adds a little and does NOT trim again
    before = list(msgs)
    msgs += _turns(1)
    a._trim_history(msgs)
    assert msgs[:len(before)] == before


# ── fallback ladder: fit once per rung ──────────────────────────────


class _Rung:
    name = "openai"


def _ladder_agent(capacity):
    a = object.__new__(GaladrielAgent)
    a.capacity_resolver = lambda model, prov: capacity
    a._staged = []
    a._stage_fallback_archive = lambda dropped, ch: a._staged.append(len(dropped))
    return a


def test_ladder_reuses_its_cut_while_the_front_is_unchanged():
    history = _turns(30)
    total = sum(_estimate_msg_tokens(m) for m in history)
    a = _ladder_agent(capacity=int(total * 1.2))
    kw = dict(system=[], tools=[], max_tokens=10, channel_id="c")
    first = a._prepare_fallback_history(_Rung(), "m", history, **kw)
    assert len(first) < len(history)
    front = first[0]
    grown = history + _turns(2)
    second = a._prepare_fallback_history(_Rung(), "m", grown, **kw)
    assert second[0] is front               # same front: the cached prefix holds
    assert a._staged == [len(history) - len(first)]  # archived once, not per call


def test_ladder_untouched_when_history_fits():
    history = _turns(3)
    a = _ladder_agent(capacity=1_000_000)
    out = a._prepare_fallback_history(_Rung(), "m", history, system=[], tools=[],
                                      max_tokens=10, channel_id="c")
    assert out == history and a._staged == []


# ── emergency path catches every provider's context refusal ─────────


@pytest.mark.parametrize("text", [
    "Error code: 400 - {'error': {'code': 'context_length_exceeded'}}",
    "This model's maximum context length is 128000 tokens",
    "The input token count (1100000) exceeds the maximum number of tokens allowed (1048576).",
    "prompt is too long: 1000001 tokens > 1000000 maximum",
])
def test_context_refusals_are_caught(text):
    assert _is_request_too_large_error(Exception(text))


def test_rate_limits_are_not_context_refusals():
    assert not _is_request_too_large_error(Exception("Rate limit exceeded"))


# ── GPT-6.2+: system as a cached developer message ──────────────────


@pytest.mark.parametrize("model", ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-7-astra",
                                   "gpt-6.3-astra-2026-12-11"])
def test_system_rides_a_leading_developer_message(model):
    body = {"input": [{"role": "user", "content": "hi"}]}
    place_responses_system(body, model, "SOUL")
    assert "instructions" not in body
    assert body["input"][0] == {"role": "developer",
                                "content": [{"type": "input_text", "text": "SOUL"}]}
    assert body["input"][1]["role"] == "user"


@pytest.mark.parametrize("model", ["gpt-6.1-terra", "gpt-6-luna", "gpt-5.6-sol"])
def test_older_models_keep_instructions(model):
    body = {"input": []}
    place_responses_system(body, model, "SOUL")
    assert body["instructions"] == "SOUL" and body["input"] == []
