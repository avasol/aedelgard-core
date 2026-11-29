"""K1 — the thinking level (docs/SPEC_convoy7.md).

Pure module: no I/O. Maps between a thinking level, the token budget sent to
the provider, and the levels a given brain's reasoning contract actually
offers. The level thresholds mirror the OpenAI effort mapping, so a level is
byte-for-byte the effort the runtime would send.
"""
from __future__ import annotations

from harness import reasoning_contract

__all__ = ["LEVELS", "BUDGETS", "budget_for", "level_for", "offered"]

LEVELS = ("off", "low", "medium", "high")
BUDGETS = {"off": 0, "low": 1024, "medium": 4096, "high": 16384}


def budget_for(level, max_tokens) -> int:
    """The thinking budget for ``level``, clamped to fit ``max_tokens``.

    ``off`` is always 0; every other level is at least 1024 and never more
    than ``max_tokens - 1024`` (leaving room for the answer). Unknown level
    raises ``ValueError``.
    """
    if level not in BUDGETS:
        raise ValueError(f"unknown thinking level: {level!r}")
    if level == "off":
        return 0
    try:
        room = int(max_tokens) - 1024
    except (TypeError, ValueError):
        room = 0
    return max(1024, min(BUDGETS[level], room))


def level_for(budget) -> str:
    """The coarsest level that names ``budget`` (falsy/≤0 → off)."""
    try:
        b = int(budget or 0)
    except (TypeError, ValueError):
        b = 0
    if b <= 0:
        return "off"
    if b <= 2048:
        return "low"
    if b <= 8192:
        return "medium"
    return "high"


def offered(contract, max_tokens, dialect=None) -> list[str]:
    """The levels a picker may offer for ``contract`` at ``max_tokens``.

    Always starts with ``off``. An adaptive brain decides its own depth (a
    budget would not be sent), so it offers ``auto`` instead of levels. Each
    other level is offered only if the contract attests it AND the clamp would
    not collapse it into a different level.
    """
    if dialect == "adaptive":
        return ["off", "auto"]
    levels = ["off"]
    try:
        options = reasoning_contract.options(contract)
    except Exception:
        options = reasoning_contract.options(reasoning_contract.normalize({}))
    for level in ("low", "medium", "high"):
        if level in options and level_for(budget_for(level, max_tokens)) == level:
            levels.append(level)
    return levels
