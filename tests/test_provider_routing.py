"""Acceptance tests for harness/provider_routing.py (Wave 1).

Spec: docs/SPEC_sol62_gemini4_tier_routing.md §2.1 & §2.2.
Protected contract — worker drones may never edit this file.
"""
import pytest

from harness import provider_routing as pr


# ── OpenAI /v1/responses family regex & 400 fallback detection ───────────────

@pytest.mark.parametrize("model", [
    "gpt-5.6-sol",
    "gpt-5.6-terra",
    "gpt-5.6-astra",
    "gpt-6-sol",
    "gpt-6-terra",
    "gpt-6-luna",
    "gpt-6-astra",
    "gpt-6.1-sol",
    "gpt-6.1-terra",
    "gpt-6.2-sol",
    "gpt-6.2-terra",
    "gpt-6.2-luna",
    "gpt-6.2-astra",
    "gpt-6.3-sol",
    "gpt-7-sol",
    "gpt-7.1-astra",
    "gpt-10.2-sol",
    "GPT-6.2-Sol",
])
def test_shipped_tools_responses_matches_supported_families(model):
    assert pr.is_shipped_tools_responses_model(model) is True
    assert pr.SHIPPED_TOOLS_RESPONSES_RE.fullmatch(model) is not None


@pytest.mark.parametrize("model", [
    "",
    None,
    "gpt-5-test",
    "gpt-5.6-luna",
    "gpt-5.6-unknown",
    "gpt-6-sol-mini",
    "o3-mini",
    "gpt-4o",
    "claude-opus-5",
    "gemini-4-neon",
])
def test_shipped_tools_responses_excludes_other_models(model):
    assert pr.is_shipped_tools_responses_model(model) is False


def test_is_chat_tools_responses_400_detects_exact_openai_refusal():
    msg = (
        "Function tools with reasoning_effort are not supported for gpt-6.5-nova "
        "in /v1/chat/completions. To use function tools, use /v1/responses or set "
        "reasoning_effort to 'none'."
    )
    assert pr.is_chat_tools_responses_400(400, msg) is True
    assert pr.is_chat_tools_responses_400(400, "Use /v1/responses for function tools") is True
    assert pr.is_chat_tools_responses_400(500, msg) is False
    assert pr.is_chat_tools_responses_400(400, "Invalid JSON payload") is False
    assert pr.is_chat_tools_responses_400(400, None) is False


# ── Gemini 4 implicit caching ────────────────────────────────────────────────

@pytest.mark.parametrize("model", [
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-4-carbon",
    "gemini-4-argon",
    "models/gemini-4-neon",
    "GEMINI-4-NEON",
])
def test_uses_gemini_implicit_cache_true_for_gemini_4(model):
    assert pr.uses_gemini_implicit_cache(model) is True


@pytest.mark.parametrize("model", [
    None,
    "",
    "gemini-3.1-pro-preview",
    "gemini-3.5-flash-lite",
    "gemini-2.5-pro",
    "gemini-2.5-flash",
    "gpt-6.2-sol",
])
def test_uses_gemini_implicit_cache_false_for_older_or_other_models(model):
    assert pr.uses_gemini_implicit_cache(model) is False


# ── Volatile-free Gemini systemInstruction & dynamic injection ───────────────

def test_build_gemini_prompt_parts_uncached_stable_never_embeds_dynamic():
    sys_inst, injection = pr.build_gemini_prompt_parts("STABLE_PREFIX", "VOLATILE_TIME", None)
    assert sys_inst == {"parts": [{"text": "STABLE_PREFIX"}]}
    assert "VOLATILE_TIME" not in sys_inst["parts"][0]["text"]
    assert injection is not None
    assert "VOLATILE_TIME" in injection
    assert "STABLE_PREFIX" not in injection


def test_build_gemini_prompt_parts_explicit_cached_omits_system_instruction():
    sys_inst, injection = pr.build_gemini_prompt_parts("STABLE_PREFIX", "VOLATILE_TIME", "cachedContents/abc")
    assert sys_inst is None
    assert injection is not None
    assert "VOLATILE_TIME" in injection


def test_build_gemini_prompt_parts_plain_system_not_duplicated():
    sys_inst, injection = pr.build_gemini_prompt_parts("", "PLAIN_SYSTEM", None)
    assert sys_inst == {"parts": [{"text": "PLAIN_SYSTEM"}]}
    assert injection is None


def test_build_gemini_prompt_parts_both_empty():
    sys_inst, injection = pr.build_gemini_prompt_parts("", "", None)
    assert sys_inst is None
    assert injection is None


# ── Gemini 4 thinkingLevel & Gemini 2.5 thinkingBudget parity ────────────────

@pytest.mark.parametrize("thinking,want", [
    (None, None),
    ({"type": "disabled"}, None),
    ({"level": "off"}, None),
    ({"level": "low"}, {"thinkingLevel": "low"}),
    ({"level": "medium"}, {"thinkingLevel": "medium"}),
    ({"level": "high"}, {"thinkingLevel": "high"}),
    ({"level": "xhigh"}, {"thinkingLevel": "xhigh"}),
    ({"type": "enabled", "budget_tokens": 1024}, {"thinkingLevel": "low"}),
    ({"type": "enabled", "budget_tokens": 4096}, {"thinkingLevel": "medium"}),
    ({"type": "enabled", "budget_tokens": 16384}, {"thinkingLevel": "high"}),
    ({"type": "enabled", "budget_tokens": 32768}, {"thinkingLevel": "xhigh"}),
    ({"type": "enabled", "budget_tokens": 0}, None),
    ({"type": "adaptive"}, {"thinkingLevel": "medium"}),
])
def test_gemini4_thinking_config_maps_thinking_level(thinking, want):
    assert pr.gemini_thinking_config("gemini-4-neon", thinking, 0, set()) == want


def test_gemini4_thinking_config_respects_requires_thinking_suppression():
    assert pr.gemini_thinking_config("gemini-4-neon", {"level": "high"}, 0, {"gemini-4-neon"}) is None


def test_gemini25_keeps_thinking_budget_byte_identical():
    assert pr.gemini_thinking_config("gemini-2.5-pro", None, 0, set()) == {"thinkingBudget": 0}
    assert pr.gemini_thinking_config("gemini-2.5-flash", {"level": "high"}, 2048, set()) == {"thinkingBudget": 2048}
    assert pr.gemini_thinking_config("gemini-2.5-pro", None, 0, {"gemini-2.5-pro"}) is None


def test_gemini3_returns_none_thinking_config():
    assert pr.gemini_thinking_config("gemini-3.1-pro-preview", {"level": "high"}, 0, set()) is None


def test_is_gemini_thinking_400_matches_thinking_rejections():
    assert pr.is_gemini_thinking_400(400, "this model only works in thinking mode") is True
    assert pr.is_gemini_thinking_400(400, "Unknown field 'thinkingLevel' in generationConfig") is True
    assert pr.is_gemini_thinking_400(400, "Invalid thinkingConfig value") is True
    assert pr.is_gemini_thinking_400(500, "thinkingLevel") is False
    assert pr.is_gemini_thinking_400(400, "quota exceeded") is False
