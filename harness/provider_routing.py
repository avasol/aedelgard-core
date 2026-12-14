"""Provider routing helpers for Sol 6.2 `/v1/responses` and Gemini 4.

Pure module: zero network, zero disk I/O, no environment reads. Four groups of
helpers live here (docs/SPEC_sol62_gemini4_tier_routing.md §2.1–2.2):

1. OpenAI ``/v1/responses`` routing — the shipped api.openai.com families whose
   ``/v1/chat/completions`` refuses function tools even with no explicit
   reasoning effort (the model applies a default effort of its own), plus the
   400 detector used to notice that refusal.
2. Gemini 4 implicit caching — ``gemini-4*`` caches the stable prefix on its own,
   so an explicit ``cachedContents`` handle is unnecessary, and the stable
   prefix must stay volatile-free for the implicit cache key to hit.
3. Gemini ``thinkingConfig`` mapping — ``gemini-4*`` speaks
   ``thinkingLevel`` (off/low/medium/high/xhigh) while ``2.5`` models keep the
   byte-identical ``thinkingBudget`` shape, and the 400 detector that learns
   which models mandate thinking.
4. The Anthropic end of that seam — ``sanitize_anthropic_thinking`` strips
   foreign dialect keys from a hybrid thinking dict so a Gemini→Anthropic
   failover can't 400 the request.
"""
from __future__ import annotations

import re

from harness.thinking_level import level_for

__all__ = [
    "SHIPPED_TOOLS_RESPONSES_RE",
    "is_shipped_tools_responses_model",
    "is_chat_tools_responses_400",
    "uses_gemini_implicit_cache",
    "build_gemini_prompt_parts",
    "gemini_thinking_config",
    "is_gemini_thinking_400",
    "sanitize_anthropic_thinking",
    "place_responses_system",
]

#: Shipped api.openai.com families whose /v1/chat/completions refuses function
#: tools even with no reasoning effort, so a request carrying tools must go to
#: /v1/responses:
#:
#: * ``gpt-5.6-{sol,terra,astra}`` — the whole 5.6 line but ``luna``, which
#:   still serves tools on chat and keeps that route.
#: * ``gpt-{6+,6.x+,7+}-{sol,terra,luna,astra}`` — major version 6 or newer.
#:
#: Whole-ID match only: ``gpt-5-test``, ``gpt-5.6-unknown``, ``gpt-6-sol-mini``,
#: ``o3-mini``, ``gpt-4o`` and third-party compatible endpoints stay untouched.
SHIPPED_TOOLS_RESPONSES_RE = re.compile(
    r"gpt-(?:5\.6-(?:sol|terra|astra)"
    r"|(?:[6-9]|[1-9]\d+)(?:\.\d+)?-(?:sol|terra|luna|astra))",
    re.IGNORECASE,
)

#: The thinking levels gemini-4* accepts in ``generationConfig.thinkingConfig``.
_GEMINI_THINKING_LEVELS = frozenset({"low", "medium", "high", "xhigh"})

#: Values that mean "do not think at all" wherever they appear.
_OFF_WORDS = frozenset({"off", "none", "disabled", "disable", "false", "auto_off"})

#: Budget at (or above) which gemini-4* is asked for its deepest level.
_XHIGH_BUDGET = 32768

#: The only keys Anthropic accepts under ``thinking``. Anything else — Gemini's
#: ``level``/``thinkingLevel``, an OpenAI ``effort`` — is an HTTP 400.
_ANTHROPIC_THINKING_KEYS = frozenset({"type", "budget_tokens", "display"})


def _text(value) -> str:
    """``value`` as a non-None string (``None``/non-str → ``""``)."""
    return value if isinstance(value, str) else ""


def is_shipped_tools_responses_model(model) -> bool:
    """True when ``model`` is a whole-ID match for the shipped /v1/responses set."""
    name = _text(model)
    if not name:
        return False
    return SHIPPED_TOOLS_RESPONSES_RE.fullmatch(name) is not None


def is_chat_tools_responses_400(status_code, text) -> bool:
    """True for OpenAI's "use /v1/responses" refusal of tools on chat.

    The refusal is a 400 whose body names ``/v1/responses`` next to either
    ``reasoning_effort`` or ``function tools``. Any other 400 (bad JSON, quota,
    an unrelated 5xx) is not a routing signal.
    """
    try:
        if int(status_code) != 400:
            return False
    except (TypeError, ValueError):
        return False
    body = _text(text).lower()
    if not body or "/v1/responses" not in body:
        return False
    return "reasoning_effort" in body or "function tools" in body


# ── Gemini 4 implicit caching ────────────────────────────────────────────────

def _gemini_model_key(model) -> str:
    """Normalised Gemini model id: lowercased, ``models/`` prefix stripped."""
    name = _text(model).strip().lower()
    if name.startswith("models/"):
        name = name[len("models/"):]
    return name


def uses_gemini_implicit_cache(model) -> bool:
    """True for ``gemini-4*`` — implicit caching replaces explicit cachedContents."""
    return _gemini_model_key(model).startswith("gemini-4")


def _dynamic_injection(dynamic_text) -> str | None:
    """The volatile system block, injected into ``contents[0]`` (or None)."""
    body = _text(dynamic_text).strip()
    if not body:
        return None
    return f"--- SYSTEM CONTEXT (DYNAMIC) ---\n{body}\n\n"


def build_gemini_prompt_parts(stable_text, dynamic_text, cache_name):
    """Split the Anthropic system prompt into ``(systemInstruction, injection)``.

    The stable (cache-eligible) prefix is the only thing that may travel in
    ``systemInstruction``; volatile text is injected as the first user part so
    the implicit cache key stays stable turn after turn.

    * ``cache_name`` set → ``(None, injection)``: Google already holds the
      stable prefix in the cached content.
    * ``cache_name`` None, stable non-empty → ``({"parts": [stable]}, injection)``;
      the volatile text is never appended into ``systemInstruction``.
    * ``cache_name`` None, stable empty → a plain string system prompt becomes
      the instruction itself (``(None, None)`` if empty), never duplicated
      into ``contents[0]``.
    """
    injection = _dynamic_injection(dynamic_text)
    stable = _text(stable_text)

    if cache_name:
        return None, injection
    if stable:
        return {"parts": [{"text": stable}]}, injection

    # Un-cached plain system prompt: keep it as the instruction, not as content.
    dynamic = _text(dynamic_text)
    if dynamic:
        return {"parts": [{"text": dynamic}]}, None
    return None, None


# ── Gemini 4 thinkingLevel & Gemini 2.5 thinkingBudget ───────────────────────

def _level_from_budget(budget):
    """Map a token budget to a gemini-4 ``thinkingLevel`` (``None`` when off)."""
    try:
        tokens = int(budget)
    except (TypeError, ValueError):
        return None
    if tokens <= 0:
        return None
    if tokens >= _XHIGH_BUDGET:
        return "xhigh"
    level = level_for(tokens)
    return level if level in _GEMINI_THINKING_LEVELS else None


def _level_from_thinking(thinking, default_budget):
    """Resolve the gemini-4 ``thinkingLevel`` (``None`` when thinking is off)."""
    if thinking is None or thinking is False:
        return None
    if isinstance(thinking, str):
        level = thinking.strip().lower()
        if not level or level in _OFF_WORDS:
            return None
        return level if level in _GEMINI_THINKING_LEVELS else None
    if not isinstance(thinking, dict):
        return None

    kind = _text(thinking.get("type")).strip().lower()
    if kind in _OFF_WORDS:
        return None

    level = thinking.get("level")
    if isinstance(level, str) and level.strip():
        level = level.strip().lower()
        if level in _OFF_WORDS:
            return None
        if level in _GEMINI_THINKING_LEVELS:
            return level
        # An unknown level name carries no signal; fall through to the budget.

    budget = thinking.get("budget_tokens")
    if budget is None:
        budget = thinking.get("budgetTokens")
    if budget is None:
        budget = thinking.get("thinking_budget")
    if budget is not None:
        return _level_from_budget(budget)

    if kind == "adaptive":
        # The model decides its own depth; ask for a middle ground.
        return "medium"
    if kind == "enabled":
        return _level_from_budget(default_budget) or "medium"
    return None


def _requires_thinking(requires_thinking, model_key, raw_model) -> bool:
    """True when this model has already told us it mandates thinking."""
    if not requires_thinking:
        return False
    try:
        candidates = set(requires_thinking)
    except TypeError:
        return False
    if raw_model in candidates:
        return True
    return any(_gemini_model_key(entry) == model_key for entry in candidates)


def gemini_thinking_config(gem_model, thinking, default_budget, requires_thinking):
    """The ``generationConfig.thinkingConfig`` dict for a Gemini model, or None.

    * ``gemini-4*`` (unless it mandates thinking) → ``{"thinkingLevel": level}``,
      where ``budget_tokens >= 32768`` or an explicit ``"xhigh"`` maps to
      ``"xhigh"``. Thinking None/off/disabled → ``None`` (send no config).
    * ``2.5`` models (unless they mandate thinking) → ``{"thinkingBudget":
      default_budget}``, byte-identical to the pre-Gemini-4 shape.
    * Anything else → ``None``.
    """
    model_key = _gemini_model_key(gem_model)
    if not model_key:
        return None
    if _requires_thinking(requires_thinking, model_key, gem_model):
        return None

    if model_key.startswith("gemini-4"):
        level = _level_from_thinking(thinking, default_budget)
        return {"thinkingLevel": level} if level else None

    if "2.5" in model_key:
        try:
            budget = int(default_budget)
        except (TypeError, ValueError):
            budget = 0
        return {"thinkingBudget": budget}

    return None


def is_gemini_thinking_400(status_code, text) -> bool:
    """True for Gemini's 400 rejecting the thinking config.

    Some models "only work in thinking mode"; others don't know
    ``thinkingLevel``/``thinking_level``/``thinkingConfig`` at all. Both are a
    400 naming one of those tokens, and both are learned per model.
    """
    try:
        if int(status_code) != 400:
            return False
    except (TypeError, ValueError):
        return False
    body = _text(text).lower()
    if not body:
        return False
    return any(
        token in body
        for token in ("thinking mode", "thinkinglevel", "thinking_level", "thinkingconfig")
    )


# ── Anthropic thinking dialect (the failover seam) ───────────────────────────

def sanitize_anthropic_thinking(thinking):
    """The Anthropic-legal subset of ``thinking``, or ``None``.

    A hybrid dict built for Gemini (or OpenAI) can carry foreign dialect keys —
    ``level``, ``thinkingLevel``, ``effort`` — that Anthropic rejects with a
    non-fallback-worthy HTTP 400. Keep only ``type``/``budget_tokens``/
    ``display`` in a fresh dict; the caller's dict is never mutated. ``None`` is
    returned when nothing legal is left (input None, non-dict, or foreign-only),
    so the caller omits the ``thinking`` key entirely.
    """
    if not isinstance(thinking, dict):
        return None
    cleaned = {key: value for key, value in thinking.items()
               if key in _ANTHROPIC_THINKING_KEYS}
    return cleaned or None


#: OpenAI families that append top-level ``instructions`` AFTER ``input`` and bill
#: them uncached on every request (GPT-6.2 and later, Astra and Sol included).
_INSTRUCTIONS_UNCACHED_RE = re.compile(
    r"gpt-(?:6\.(?:[2-9]|\d{2,})|(?:[7-9]|[1-9]\d+)(?:\.\d+)?)-[a-z]+(?:-[\w.]+)*", re.IGNORECASE)


def place_responses_system(body: dict, model, sys_text: str) -> None:
    """Put the system text where the provider caches it (/v1/responses body).

    GPT-6.2+ bills ``instructions`` at the uncached rate on every call, so the
    system goes in as a leading ``developer`` message instead: it then opens
    the cached prefix (the implicit breakpoint sits on the last message of
    the initial developer group). Older models keep ``instructions``.
    """
    if _INSTRUCTIONS_UNCACHED_RE.fullmatch(_text(model)):
        dev = {"role": "developer", "content": [{"type": "input_text", "text": sys_text}]}
        body["input"] = [dev] + list(body.get("input") or [])
    else:
        body["instructions"] = sys_text
