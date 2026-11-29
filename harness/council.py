"""COUNCIL_CONSULT — ask another model the user holds a key for.

SPEC_abilities.md §6. A second opinion, not a vote: the advisor sees ONLY the
question (plus optional context) and a neutral system prompt. It does not see
the conversation. The mind weighs the answer and decides.

Never raises past the tool: an unknown advisor, a missing key, a dead provider
or an empty answer all become a clear ``[council] …`` string.
"""

import asyncio
import os

from . import cost_ledger

ADVISOR_SLOTS = ("anthropic", "gemini", "openai", "mistral", "berget",
                 "nebius", "melious")

_LABELS = {
    "anthropic": "Claude (Anthropic)",
    "gemini": "Gemini (Google)",
    "openai": "GPT (OpenAI)",
    "mistral": "Mistral",
    "berget": "Berget",
    "nebius": "Nebius",
    "melious": "Melious",
}

_SYSTEM = (
    "You are being consulted by another AI agent working on behalf of its "
    "person. You do not see the conversation — only the question and any "
    "context handed to you. Give an honest, independent read and name "
    "disagreement plainly. This is a second opinion, not a vote: the agent "
    "weighs your answer and decides for itself."
)


def _label(slot: str) -> str:
    return _LABELS.get(slot, slot)


def held_advisors(environ=None) -> list:
    """Provider slots the user holds a key for, sorted."""
    env = os.environ if environ is None else environ
    from . import providers
    held = []
    for slot in ADVISOR_SLOTS:
        reqs, _hint = providers._PROVIDER_REQUIREMENTS.get(slot, ((), ""))
        if any(env.get(name) for name in reqs):
            held.append(slot)
    return sorted(held)


def _aedelsten_provider(slot: str) -> str:
    """The name Aedelsten knows this slot by (gemini is 'google' there)."""
    return "google" if slot == "gemini" else slot


# Old name, kept for one release cycle (SPEC_aedelsten §4).
_palantir_provider = _aedelsten_provider


def _default_ranker(slot: str) -> list:
    from . import agent
    name = _aedelsten_provider(slot)
    rows = agent._query_aedelsten(task="reasoning", providers=name,
                                  features="tool_use")
    return [r for r in rows if isinstance(r, dict)
            and r.get("provider") in (slot, name)]


def _default_factory(slot: str):
    from . import providers
    return providers._make_single(slot)


def _usage_dict(usage) -> dict:
    return {
        "input": getattr(usage, "input_tokens", 0) or 0,
        "output": getattr(usage, "output_tokens", 0) or 0,
        "cache_read": getattr(usage, "cache_read_input_tokens", 0) or 0,
        "cache_write": getattr(usage, "cache_creation_input_tokens", 0) or 0,
    }


async def consult(advisor, question, context="", *, environ=None,
                  memory_dir=None, _provider_factory=None, _ranker=None):
    env = os.environ if environ is None else environ
    held = held_advisors(env)

    if advisor not in ADVISOR_SLOTS:
        return (f"[council] Unknown advisor {advisor!r}. Held: {held}")

    from . import providers
    reqs, _hint = providers._PROVIDER_REQUIREMENTS.get(advisor, ((), ""))
    if not any(env.get(name) for name in reqs):
        return (f"[council] No key for {advisor}. Held: {held}")

    factory = _provider_factory or _default_factory
    ranker = _ranker or _default_ranker

    model = env.get(f"COUNCIL_MODEL_{advisor.upper()}")
    if not model:
        try:
            from . import agent
            rows = await asyncio.to_thread(ranker, advisor) or []
            for row in rows:
                mid = agent._ranked_model_id(row)
                if mid:
                    model = mid
                    break
        except Exception:
            model = None

    label = _label(advisor)
    user = question if not context else f"{question}\n\nContext:\n{context}"

    try:
        provider = factory(advisor)
        response = await provider.complete(
            model=model,
            max_tokens=6000,
            system=_SYSTEM,
            tools=[],
            messages=[{"role": "user", "content": user}],
        )
    except Exception as e:
        return f"[council] {label} did not answer: {e}"

    text = ""
    for block in getattr(response, "content", None) or []:
        if getattr(block, "type", None) == "text":
            text += getattr(block, "text", "") or ""
    if not text.strip():
        return f"[council] {label} did not answer: empty response"

    if memory_dir is not None:
        cost_ledger.record(memory_dir, model or "", advisor,
                           _usage_dict(getattr(response, "usage", None)))

    return f"{label} answers ({model}):\n\n{text}"
