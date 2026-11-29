"""THE LONG TIDE — 1-hour prompt cache on Anthropic (docs/SPEC_cache_ttl.md)."""
import asyncio
import copy
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

EPH = {"type": "ephemeral"}
H1 = {"type": "ephemeral", "ttl": "1h"}


def _sample():
    system = [{"type": "text", "text": "soul", "cache_control": dict(EPH)},
              {"type": "text", "text": "dyn"}]
    tools = [{"name": "a"}, {"name": "b", "cache_control": dict(EPH)}]
    messages = [
        {"role": "user", "content": "plain string"},
        {"role": "assistant", "content": [{"type": "text", "text": "x"}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t", "content": "ok",
             "cache_control": dict(EPH)},
            {"type": "text", "text": "tail", "cache_control": dict(EPH)}]},
    ]
    return system, tools, messages


# --- ttl() -------------------------------------------------------------

def test_ttl_defaults_to_one_hour(monkeypatch):
    from harness import cache_ttl
    monkeypatch.delenv("AEDELGARD_CACHE_TTL", raising=False)
    assert cache_ttl.ttl() == "1h"
    monkeypatch.setenv("AEDELGARD_CACHE_TTL", "1h")
    assert cache_ttl.ttl() == "1h"


def test_ttl_off_values_return_none(monkeypatch):
    from harness import cache_ttl
    for v in ("5m", "0", "off", "banana"):
        monkeypatch.setenv("AEDELGARD_CACHE_TTL", v)
        assert cache_ttl.ttl() is None, v


# --- apply() -----------------------------------------------------------

def test_apply_stamps_every_ephemeral_breakpoint():
    from harness import cache_ttl
    s, t, m = cache_ttl.apply(*_sample(), "1h")
    assert s[0]["cache_control"] == H1
    assert "cache_control" not in s[1]
    assert t[1]["cache_control"] == H1 and "cache_control" not in t[0]
    assert m[2]["content"][0]["cache_control"] == H1
    assert m[2]["content"][1]["cache_control"] == H1
    assert m[0]["content"] == "plain string"


def test_apply_never_mutates_inputs():
    from harness import cache_ttl
    sample = _sample()
    before = copy.deepcopy(sample)
    cache_ttl.apply(*sample, "1h")
    assert sample == before


def test_apply_none_returns_same_objects():
    from harness import cache_ttl
    s, t, m = _sample()
    out = cache_ttl.apply(s, t, m, None)
    assert out[0] is s and out[1] is t and out[2] is m


def test_apply_leaves_existing_ttl_and_none_parts():
    from harness import cache_ttl
    system = [{"type": "text", "text": "s",
               "cache_control": {"type": "ephemeral", "ttl": "5m"}}]
    s, t, m = cache_ttl.apply(system, None, None, "1h")
    assert s[0]["cache_control"] == {"type": "ephemeral", "ttl": "5m"}
    assert t is None and m is None


# --- agent call site ---------------------------------------------------

def _run_agent(tmp_path, monkeypatch, provider_name, env=None):
    if env is None:
        monkeypatch.delenv("AEDELGARD_CACHE_TTL", raising=False)
    else:
        monkeypatch.setenv("AEDELGARD_CACHE_TTL", env)
    stored_blocks = []

    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm:
        mm.return_value.memory_dir = tmp_path
        mm.return_value.config_dir = tmp_path

        def _blocks(volatile_tail=False):
            b = [{"type": "text", "text": "soul", "cache_control": dict(EPH)}]
            if not volatile_tail:
                b.append({"type": "text", "text": "dyn"})
            stored_blocks.append(b)
            return b
        mm.return_value.build_system_blocks.side_effect = _blocks
        mm.return_value.build_dynamic_text.return_value = "dyn"
        calls = []

        async def fake(**kwargs):
            calls.append(copy.deepcopy({k: kwargs.get(k) for k in
                                        ("system", "messages", "tools")}))
            return SimpleNamespace(stop_reason="end_turn", usage=None,
                                   content=[SimpleNamespace(type="text", text="hi")])
        provider = MagicMock()
        provider.complete = fake
        provider.name = provider_name
        mk.return_value = provider
        from harness.agent import GaladrielAgent
        agent = GaladrielAgent(api_key="test", config_dir=str(tmp_path),
                               memory_dir=str(tmp_path))
        asyncio.run(agent.respond("hello", channel_id="tower"))
        return agent, calls, stored_blocks


def _all_cache_controls(call):
    found = []
    for b in call["system"] or []:
        if "cache_control" in b:
            found.append(b["cache_control"])
    for t in call["tools"] or []:
        if "cache_control" in t:
            found.append(t["cache_control"])
    for msg in call["messages"] or []:
        c = msg.get("content")
        if isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and "cache_control" in b:
                    found.append(b["cache_control"])
    return found


def test_anthropic_brain_sends_one_hour_breakpoints(tmp_path, monkeypatch):
    _, calls, stored = _run_agent(tmp_path, monkeypatch, "anthropic")
    ccs = _all_cache_controls(calls[0])
    assert ccs, "expected at least one breakpoint"
    assert all(cc == H1 for cc in ccs), ccs
    # the memory's own system blocks are never mutated
    assert all(b[0]["cache_control"] == EPH for b in stored)


def test_anthropic_with_5m_is_unchanged(tmp_path, monkeypatch):
    _, calls, _ = _run_agent(tmp_path, monkeypatch, "anthropic", env="5m")
    ccs = _all_cache_controls(calls[0])
    assert ccs and all(cc == EPH for cc in ccs), ccs


def test_other_providers_are_untouched(tmp_path, monkeypatch):
    for name in ("fallback", "aedelgard", "openai"):
        _, calls, _ = _run_agent(tmp_path, monkeypatch, name)
        ccs = _all_cache_controls(calls[0])
        assert all(cc == EPH for cc in ccs), (name, ccs)


def test_conversation_history_is_never_stamped(tmp_path, monkeypatch):
    agent, _, _ = _run_agent(tmp_path, monkeypatch, "anthropic")
    for conv in agent.conversations.values():
        for msg in conv:
            c = msg.get("content")
            if isinstance(c, list):
                for b in c:
                    if isinstance(b, dict):
                        assert "ttl" not in (b.get("cache_control") or {})


# --- usage log ---------------------------------------------------------

def test_log_usage_reports_ttl_split(caplog):
    from harness.agent import GaladrielAgent
    agent = GaladrielAgent.__new__(GaladrielAgent)
    usage = SimpleNamespace(
        input_tokens=2, cache_read_input_tokens=100,
        cache_creation_input_tokens=9117, output_tokens=1,
        cache_creation=SimpleNamespace(ephemeral_1h_input_tokens=9117,
                                       ephemeral_5m_input_tokens=0))
    with patch("harness.agent.record_response_status", create=True):
        with caplog.at_level(logging.INFO):
            try:
                agent._log_usage(SimpleNamespace(usage=usage))
            except Exception:
                pass
    text = caplog.text
    assert "Tokens | input=2 cache_read=100 cache_write=9117 output=1" in text
    assert "Cache TTL | write_1h=9117 write_5m=0" in text
