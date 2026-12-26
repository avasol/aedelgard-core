"""Tier turn routing (docs/SPEC_sol62_gemini4_tier_routing.md §2.3).

Every turn the runtime serves belongs to one of four tiers:

``interactive``
    A human is on the other end — the agent's own brain, at full depth.
``heartbeat``
    A cheap autonomous poll. Latency and cost matter, depth does not, so
    thinking is off unless explicitly asked for.
``reflection``
    A slow nightly ponder (reflection / dream / goodnight). Depth matters more
    than price, so a deeper model is the right default.
``wake``
    A one-shot self-wake the mind set for itself (harness/wake_control.py).
    No human is waiting on it, so it may run on a cheaper model; unset, it
    stays on the agent's own brain like an interactive turn.

This module is pure: it reads a mapping (``os.environ`` by default) and the
attributes of the caller's ``agent`` — it never writes either. In particular it
never mutates ``agent.model`` or ``agent.thinking_budget``: it *returns* the
route for one turn and the caller decides what to dial. With the tier env vars
unset the route is exactly the agent's own ``(model, _thinking_param())``, so a
deployment that never sets them behaves byte-identically to before.

Tier env vars (per tier, ``TIER`` = ``INTERACTIVE`` / ``HEARTBEAT`` /
``REFLECTION`` / ``WAKE``):

- ``AGENT_<TIER>_MODEL`` — model to use for that tier.
- ``AGENT_<TIER>_THINKING_LEVEL`` — ``off`` / ``low`` / ``medium`` / ``high`` /
  ``xhigh``.

A tier model is only honoured when the running provider could actually serve it
(``provider_accepts_model``) — a Gemini heartbeat model must not be handed to an
Anthropic or OpenAI endpoint. A rejected tier is ignored *whole* (its thinking
level too), because the level was written for a model this agent cannot reach.
"""

from __future__ import annotations

import os

__all__ = [
    "TIERS",
    "LEVEL_BUDGETS",
    "classify_tier",
    "infer_provider_family",
    "provider_accepts_model",
    "thinking_param_for_level",
    "resolve_turn_route",
    "primary_accepts_model",
    "rhythm_model",
    "supreme_model_override",
]

# ── Tiers ────────────────────────────────────────────────────────────────────

TIERS = ("interactive", "heartbeat", "reflection", "wake")

# Origins / channels that name a tier outright.
_REFLECTION_LABELS = frozenset({"reflection", "dream", "goodnight"})

# System markers a scheduler puts at the head of the prompt.
_HEARTBEAT_MARKERS = ("[SYSTEM:HEARTBEAT",)
_REFLECTION_MARKERS = ("[SYSTEM:REFLECTION", "[SYSTEM:GOODNIGHT", "[SYSTEM:DREAM")

# Enough of the prompt to see any marker above; keeps the check O(1).
_MARKER_WINDOW = 64


def _label(value) -> str:
    """A lowercased, stripped origin/channel/provider name (``""`` for None)."""
    if value is None:
        return ""
    return str(value).strip().lower()


def _prompt_text(user_message) -> str:
    """The prompt as text — a string, a list of content blocks, or a block."""
    if user_message is None:
        return ""
    if isinstance(user_message, str):
        return user_message
    if isinstance(user_message, dict):
        text = user_message.get("text")
        return text if isinstance(text, str) else ""
    if isinstance(user_message, (list, tuple)):
        parts = []
        for block in user_message:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    return str(user_message)


def classify_tier(origin, channel_id, user_message) -> str:
    """Which tier this turn belongs to: ``heartbeat`` / ``reflection`` / ``wake`` / ``interactive``.

    Heartbeat wins over reflection: a heartbeat tick that arrives on the
    reflection channel is still a heartbeat (the narrower classification), and a
    ``[SYSTEM:HEARTBEAT`` prompt is never a nightly ponder.
    """
    origin = _label(origin)
    channel = _label(channel_id)
    head = _prompt_text(user_message).lstrip()[:_MARKER_WINDOW].upper()
    if (origin == "heartbeat" or channel == "heartbeat"
            or head.startswith(_HEARTBEAT_MARKERS)):
        return "heartbeat"
    if (origin in _REFLECTION_LABELS or channel in _REFLECTION_LABELS
            or head.startswith(_REFLECTION_MARKERS)):
        return "reflection"
    if origin == "wake" or channel == "wake":
        return "wake"
    return "interactive"


# ── Provider families ────────────────────────────────────────────────────────


def _model_key(model_id) -> str:
    """Normalized model id — lowercase, no Gemini ``models/`` prefix."""
    if model_id is None:
        return ""
    key = str(model_id).strip().lower()
    if key.startswith("models/"):
        key = key[len("models/"):].strip()
    return key


# Vendor ids that only exist on Bedrock; checked before the bare families below
# because "anthropic.claude-…" is a Bedrock model, not an Anthropic one.
_BEDROCK_PREFIXES = (
    "amazon.", "us.amazon", "eu.amazon", "apac.",
    "anthropic.claude", "us.anthropic", "eu.anthropic", "apac.anthropic",
    "cohere.", "ai21.", "meta.llama", "mistral.", "deepseek.",
)

_FAMILY_PREFIXES = (
    ("anthropic", ("claude", "anthropic")),
    ("deepseek", ("deepseek",)),
    ("gemini", ("gemini", "gemma")),
    ("openai", ("gpt", "chatgpt", "codex", "o1", "o3", "o4", "o5", "davinci")),
    ("mistral", ("mistral", "mixtral", "codestral", "magistral", "pixtral")),
)


def infer_provider_family(model_id) -> str | None:
    """The vendor a model id belongs to, or ``None`` when it cannot be told.

    ``None`` means "unknown", never "no vendor": an id from a private or
    OpenAI-compatible endpoint (``custom/my-local-model``) is unclassifiable, and
    callers must stay permissive rather than guess and block a valid route.
    """
    key = _model_key(model_id)
    if not key:
        return None
    if key.startswith(_BEDROCK_PREFIXES):
        return "bedrock"
    for family, prefixes in _FAMILY_PREFIXES:
        if key.startswith(prefixes):
            return family
    return None


# Provider names that map onto a model family.
_PROVIDER_FAMILY_ALIASES = {
    "gemini": "gemini",
    "google": "gemini",
    "googleai": "gemini",
    "google-ai": "gemini",
    "vertex": "gemini",
    "vertexai": "gemini",
    "vertex-ai": "gemini",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "openai": "openai",
    "oai": "openai",
    "azure": "openai",
    "azureopenai": "openai",
    "azure-openai": "openai",
    "bedrock": "bedrock",
    "bedrocknova": "bedrock",
    "bedrock-nova": "bedrock",
    "aws": "bedrock",
    "mistral": "mistral",
    # DeepSeek ships its own weights and is served by its own API as well as by
    # multi-vendor doors (Nebius, Berget). Naming the family lets a
    # `deepseek`-labelled provider be pinned to a DeepSeek model instead of
    # falling through the permissive "unknown family" branch.
    "deepseek": "deepseek",
    "deepseek-ai": "deepseek",
}

# Providers that may legitimately serve any vendor: a routing/registry brain, a
# local server, or a multi-vendor gateway. Their family is deliberately None.
_MULTI_VENDOR_PROVIDERS = frozenset({
    "", "aedelgard", "aedelsten", "aggregator", "compatible", "custom",
    "litellm", "llamacpp", "lmstudio", "local", "ollama", "openai-compatible",
    "openrouter", "router", "unknown", "vllm",
})

# Provider names that hide a ladder of rungs (see providers.FallbackProvider).
_LADDER_PROVIDERS = frozenset({"fallback", "chain", "ladder"})


def _provider_family(provider_scope) -> str | None:
    """The family a provider name/label may serve, or ``None`` if it serves any."""
    name = _label(provider_scope)
    # A FallbackProvider rung label is colon-qualified — "openai:<primary>" names
    # the vendor before the colon and the credential slot after it.
    vendor = name.split(":", 1)[0].strip()
    if vendor:
        name = vendor
    if name in _MULTI_VENDOR_PROVIDERS:
        return None
    if name in _PROVIDER_FAMILY_ALIASES:
        return _PROVIDER_FAMILY_ALIASES[name]
    return infer_provider_family(name)


def _family_accepts(family: str | None, model_id) -> bool:
    """Could a provider of ``family`` serve ``model_id``?

    Permissive in both unknown directions: an unknown provider family accepts
    everything, and an unclassifiable model id is never blocked.
    """
    if family is None:
        return True
    model_family = infer_provider_family(model_id)
    if model_family is None:
        return True
    return model_family == family


def _rung_accepts(rung, model_id) -> bool:
    """Could one FallbackProvider rung serve ``model_id``?

    The rung's label names its vendor; a rung without a usable label falls back
    to the family of its pinned model.
    """
    family = _provider_family(getattr(rung, "label", None))
    if family is None:
        family = infer_provider_family(getattr(rung, "model", None))
    return _family_accepts(family, model_id)


def provider_accepts_model(provider, model_id) -> bool:
    """True when ``provider`` could serve ``model_id`` without a cross-vendor error.

    ``provider`` may be a live provider object (anything with a ``name``), a
    plain provider name, or a ``FallbackProvider`` — for a ladder the question is
    "could any rung serve this?", since the ladder picks the rung that answers.
    """
    if isinstance(provider, str):
        name = _label(provider)
        rungs = None
    else:
        name = _label(getattr(provider, "name", None))
        rungs = getattr(provider, "_rungs", None)

    if name in _LADDER_PROVIDERS or isinstance(rungs, (list, tuple)):
        if not isinstance(rungs, (list, tuple)) or not rungs:
            return True  # nothing to compare against — do not block
        return any(_rung_accepts(rung, model_id) for rung in rungs)

    return _family_accepts(_provider_family(name), model_id)


def primary_accepts_model(provider, model_id) -> bool:
    """True when the provider that answers FIRST could serve ``model_id``.

    Stricter than ``provider_accepts_model`` for a ladder: there "any rung" is
    enough, but a rung below the primary is pinned to its own model, so only
    the primary can run a model picked for one turn.
    """
    rungs = getattr(provider, "_rungs", None)
    if isinstance(rungs, (list, tuple)) and rungs:
        return _rung_accepts(rungs[0], model_id)
    return provider_accepts_model(provider, model_id)


# The channels a rhythm may run on its own model: the heartbeat tick
# (heartbeat_model in scheduler_state.json).
_RHYTHM_CHANNELS = frozenset({"heartbeat"})


def rhythm_model(agent, channel_id) -> str | None:
    """The model chosen for this rhythm's channel, if the brain can serve it.

    ``agent.rhythm_models`` maps a rhythm channel to a model id; the scheduler
    publishes it. A choice the primary provider cannot serve is ignored, so a
    stale pick after a brain switch never misroutes a turn.
    """
    channel = _label(channel_id)
    chosen = getattr(agent, "rhythm_models", None)
    if channel.startswith("practice:"):  # a ticked practice names its own (harness/practices.py)
        from .practices import model_for
        chosen = {channel: model_for(channel_id)}
    elif channel not in _RHYTHM_CHANNELS or not isinstance(chosen, dict):
        return None
    model = chosen.get(channel)
    if not isinstance(model, str) or not model.strip():
        return None
    model = model.strip()
    return model if primary_accepts_model(getattr(agent, "provider", None), model) else None


# ── Thinking levels ──────────────────────────────────────────────────────────

# Token budgets per level. Low/medium/high mirror harness/thinking_level.py;
# ``xhigh`` is the reflection-tier ceiling and is never clamped below 32768 for
# a turn that can afford it.
LEVEL_BUDGETS = {"off": 0, "low": 1024, "medium": 4096, "high": 16384, "xhigh": 32768}

_LEVEL_OFF = frozenset({"off", "none", "disabled", "0"})


def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def thinking_param_for_level(level, max_tokens=None, default_thinking=None):
    """Translate a thinking level into the provider thinking dict for one turn.

    The dict carries both dialects the providers understand — ``budget_tokens``
    (Anthropic/Gemini continuous budget) and ``level`` (Gemini 4
    ``thinkingLevel`` / OpenAI effort) — so the same route works on any vendor.

    ``off`` disables thinking (returns ``None``); an unset or unrecognized level
    means "no opinion" and returns ``default_thinking`` unchanged. A budget is
    capped by ``max_tokens`` so a level never claims more room than the turn has.

    An ADAPTIVE ``default_thinking`` (``{"type": "adaptive"}``) is preserved
    as-is: the model negotiates its own depth, so the level rides along as
    ``level`` (plus any ``display`` the caller asked for) and NO
    ``budget_tokens`` is claimed — writing ``type: "enabled"`` back over an
    adaptive default would 400 the very models that only speak adaptive.
    """
    key = _label(level)
    if key in _LEVEL_OFF:
        return None
    if key not in LEVEL_BUDGETS:
        return default_thinking

    if isinstance(default_thinking, dict) and \
            default_thinking.get("type") == "adaptive":
        adaptive = {"type": "adaptive", "level": key}
        if "display" in default_thinking:
            adaptive["display"] = default_thinking["display"]
        return adaptive

    budget = LEVEL_BUDGETS[key]
    cap = _as_int(max_tokens)
    if cap > 0:
        budget = min(budget, max(1024, cap))
    return {"type": "enabled", "budget_tokens": budget, "level": key}


# ── Per-turn routing ─────────────────────────────────────────────────────────


def _env_value(env, name: str) -> str:
    """A stripped env value from ``env`` (empty string when unset/blank)."""
    try:
        raw = env.get(name)
    except AttributeError:
        return ""
    if raw is None:
        return ""
    return str(raw).strip()


def _agent_thinking(agent):
    """The agent's own thinking param — the no-op route's thinking half."""
    getter = getattr(agent, "_thinking_param", None)
    if callable(getter):
        return getter()
    budget = _as_int(getattr(agent, "thinking_budget", 0))
    if budget <= 0:
        return None
    return {"type": "enabled", "budget_tokens": budget}


def resolve_turn_route(agent, origin, channel_id, user_message, *, env=None):
    """``(model, thinking)`` for one turn — read-only, safe to call every turn.

    With the tier env vars unset this is exactly ``(agent.model,
    agent._thinking_param())``. Otherwise the tier's model is used when the
    running provider can serve it and the tier's thinking level is applied on
    top. A heartbeat that names a model but no level runs with thinking off;
    every other tier inherits the agent's own thinking unless it says otherwise.
    """
    environ = os.environ if env is None else env
    tier = classify_tier(origin, channel_id, user_message)

    base_model = getattr(agent, "model", None)
    base_thinking = _agent_thinking(agent)

    # A channel's own brain (harness/channel_models.py), e.g. a casual Discord
    # room on a cheaper model, outranks the tier env and the legacy rhythm
    # pick: it is the choice the user made last. Like a rhythm's pick, only the
    # primary provider may run it; otherwise the channel keeps the brain.
    from .channel_models import model_for as _channel_model
    picked = _channel_model(agent, channel_id, environ)
    if picked and not primary_accepts_model(getattr(agent, "provider", None), picked):
        picked = None

    # A rhythm's legacy own model (agent.rhythm_models) is the fallback for a
    # channel the Tower was not given a model for; it also outranks the env.
    if not picked:
        picked = rhythm_model(agent, channel_id)

    prefix = "AGENT_" + tier.upper()
    requested_model = picked or _env_value(environ, prefix + "_MODEL")
    level = _env_value(environ, prefix + "_THINKING_LEVEL")
    if not requested_model and not level:
        return base_model, base_thinking

    if requested_model and not provider_accepts_model(
            getattr(agent, "provider", None), requested_model):
        # Cross-vendor tier: ignore the whole tier rather than misroute the turn.
        return base_model, base_thinking

    model = requested_model or base_model
    if level:
        return model, thinking_param_for_level(
            level, getattr(agent, "max_tokens", None), base_thinking)
    if requested_model and tier == "heartbeat":
        return model, None
    return model, base_thinking


def supreme_model_override(provider_scope, *, env=None) -> str | None:
    """The vendor-compatible override for a "supreme" (deepest) turn, if any.

    ``AGENT_SUPREME_MODEL`` wins over ``AGENT_REFLECTION_MODEL``; each candidate
    is only returned when a provider of ``provider_scope`` could serve it, so a
    cross-vendor pin can never be forced onto the dialed-in brain.
    """
    environ = os.environ if env is None else env
    family = _provider_family(provider_scope)
    for name in ("AGENT_SUPREME_MODEL", "AGENT_REFLECTION_MODEL"):
        candidate = _env_value(environ, name)
        if candidate and _family_accepts(family, candidate):
            return candidate
    return None
