"""Anthropic adaptive thinking dialect negotiation.

Newer Claude models refuse ``thinking.type="enabled"`` ("thinking.type.enabled
is not supported for this model. Use thinking.type.adaptive and
output_config.effort."). That rejection is a 400 — NOT fallback-worthy, so the
ladder would die rather than step down. The provider therefore learns the
dialect per model: the first 400 teaches it, the request is retried once
immediately in the adaptive dialect, and every later call on that model goes
out adaptive from the start.
"""
from __future__ import annotations

from .provider_routing import sanitize_anthropic_thinking

#: The effort values ``output_config.effort`` accepts.
ADAPTIVE_EFFORTS = frozenset({"low", "medium", "high", "max"})


def adaptive_models(provider) -> set:
    """The provider's per-model set of adaptive-only models (lazy, ``__new__``-safe)."""
    models = getattr(provider, "_adaptive_models", None)
    if not isinstance(models, set):
        models = set()
        provider._adaptive_models = models
    return models


def is_adaptive_thinking_400(exc: Exception) -> bool:
    """True when ``exc`` is Anthropic rejecting ``thinking.type="enabled"`` and
    naming the adaptive dialect as the replacement."""
    text = str(exc).lower()
    return "thinking.type.enabled" in text and "adaptive" in text


def anthropic_thinking_kwargs(provider, model, thinking) -> dict:
    """The ``thinking``/``output_config`` kwargs for one Anthropic call.

    Adaptive dialect (the model is known adaptive-only, or the caller already
    asked for adaptive): ``thinking={"type": "adaptive"}`` with any ``display``
    preserved, and ``output_config={"effort": level}`` when a level is known.
    Otherwise the byte-identical sanitized ``enabled`` dict (a hybrid Gemini
    dict's foreign ``level``/``effort`` keys stripped).
    """
    if isinstance(thinking, dict) and thinking.get("type") == "adaptive" \
            or model in adaptive_models(provider):
        out = {"thinking": {"type": "adaptive"}}
        if isinstance(thinking, dict) and thinking.get("display"):
            out["thinking"]["display"] = thinking["display"]
        level = thinking.get("level") if isinstance(thinking, dict) else None
        if isinstance(level, str) and level.strip().lower() in ADAPTIVE_EFFORTS:
            out["output_config"] = {"effort": level.strip().lower()}
        return out
    cleaned = sanitize_anthropic_thinking(thinking)
    return {"thinking": cleaned} if cleaned else {}


async def complete_with_adaptive_retry(provider, model, thinking, kwargs,
                                       create_fn, log):
    """Call ``create_fn(**kwargs)``; on an adaptive-thinking 400, learn and retry once."""
    kwargs.update(anthropic_thinking_kwargs(provider, model, thinking))
    try:
        return await create_fn(**kwargs)
    except Exception as e:
        if not is_adaptive_thinking_400(e):
            raise
        log.warning("Anthropic model %s requires adaptive thinking — "
                    "retrying once with thinking.type=adaptive", model)
        adaptive_models(provider).add(model)
        retry = {k: v for k, v in kwargs.items()
                 if k not in ("thinking", "output_config")}
        retry.update(anthropic_thinking_kwargs(provider, model, thinking))
        return await create_fn(**retry)
