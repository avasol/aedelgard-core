"""THE MEASURED CEILING — how much history a turn opens with, per model.

Cache economics (Dec 2026): a cache read costs 0.025-0.05x of input, a cache
write 1.25-2.5x. A trim on a warm cache moves the front of the conversation,
so the next call re-writes everything after it. Small trims never pay back.
Three rules follow:

  1. Trim only at a turn boundary (or at a hard limit), never on a warm cache
     mid-turn.
  2. The ceiling is per model, from the Aedelsten catalogue: under the price
     step when the model has one (gpt-6.3-astra doubles above 272k input),
     else a fraction of the REAL window.
  3. When the ceiling is hit, cut DEEP (to LOW_WATER of it), so the next turns
     append to a stable, cached prefix instead of trimming again.

Rows come from the Aedelsten model list (agent discovery remembers them).
Fields read: context_window, context_window_source ("placeholder" = unknown),
cost_ladder.context_step.above_tokens (or a flattened context_step). Absent
fields fall back to the old rule: min(150k, 70% of the window).

Pure apart from an in-process row registry. Never raises.
"""
from __future__ import annotations

import hashlib
import json
import os

DEFAULT_BUDGET = 150_000      # the old default, kept when the catalogue says nothing
WINDOW_CLAMP = 0.70           # headroom for system, tools and output
WINDOW_SHARE = 0.25           # share of a known real window used as the ceiling
STEP_SHARE = 0.75             # history under a price step: room for system + the turn's growth
LOW_WATER = 0.30              # a deep cut keeps this share of the ceiling
FLOOR = 8_192

_ROWS: dict[str, dict] = {}


def remember(model_id, row) -> None:
    """Keep a catalogue row for later lookups (first row for an id wins)."""
    if isinstance(model_id, str) and model_id and isinstance(row, dict):
        _ROWS.setdefault(model_id.lower(), row)


def row_for(model) -> dict | None:
    return _ROWS.get(model.lower()) if isinstance(model, str) and model else None


def real_window(row) -> int | None:
    """The catalogue's total window, unless it is a placeholder."""
    if not isinstance(row, dict) or row.get("context_window_source") == "placeholder":
        return None
    ctx = row.get("context_window")
    return ctx if isinstance(ctx, int) and ctx > 0 else None


def price_step(row) -> int | None:
    """Input tokens above which the whole request is billed at a higher rate."""
    if not isinstance(row, dict):
        return None
    step = row.get("context_step")
    if not isinstance(step, dict):
        ladder = row.get("cost_ladder")
        step = ladder.get("context_step") if isinstance(ladder, dict) else None
    above = step.get("above_tokens") if isinstance(step, dict) else None
    return above if isinstance(above, int) and above > 0 else None


def budget(context_window: int, model=None, row=None) -> tuple[int, str]:
    """(history ceiling in estimated tokens, where it came from)."""
    env = os.environ.get("AGENT_HISTORY_TOKEN_BUDGET")
    row = row if row is not None else row_for(model)
    window = real_window(row) or context_window
    clamp = int(window * WINDOW_CLAMP) if window > 0 else None
    step = price_step(row)
    if env and env.isdigit():
        value, source = int(env), "env"
    elif step:
        value, source = int(step * STEP_SHARE), "price_step"
    elif real_window(row):
        value, source = max(DEFAULT_BUDGET, int(window * WINDOW_SHARE)), "catalogue_window"
    else:
        value, source = DEFAULT_BUDGET, "default"
    if clamp is not None:
        value = min(value, clamp)
    return max(FLOOR, value), source


def low_water(ceiling: int) -> int:
    """Where a deep cut stops."""
    return max(1, int(ceiling * LOW_WATER))


def cache_idle_s(provider_name, default: float) -> float:
    """Seconds after which the provider's prompt cache is presumed cold.

    AEDELGARD_ROLLOVER_IDLE_S wins when set. Anthropic follows the TTL the body
    stamps (1 h by default); OpenAI GPT-5.6+ keeps 30 min by default. Others
    keep ``default``.
    """
    if os.environ.get("AEDELGARD_ROLLOVER_IDLE_S"):
        return default
    name = (provider_name or "").lower()
    if name == "anthropic":
        from . import cache_ttl
        return 3600.0 if cache_ttl.ttl() == "1h" else default
    if name == "openai":
        return 1800.0
    return default


def fingerprint(msg) -> str:
    """A stable hash of a message (or a list of them), ignoring cache_control."""
    def strip(o):
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if k != "cache_control"}
        if isinstance(o, list):
            return [strip(v) for v in o]
        return o
    try:
        raw = json.dumps(strip(msg), sort_keys=True, default=str)
    except Exception:
        raw = repr(msg)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16]
