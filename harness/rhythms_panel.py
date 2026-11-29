"""The Steward & Dreamer screen's one read (Memory, first door).

Everything the panel draws, in one dict: what each rhythm is, what keeping it
on gives, what it costs, the brief it is sent, the model it runs on, its spend
and the models it may be given. Read-only, and it never carries dream content:
the Dreamer's brief is rendered without its thread.

Models come from the Aedelsten catalogue cached beside the .env
(aedelsten-catalogue.json). A rhythm's turn still goes through the brain's own
provider, so only that provider's chat models are offered.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import economy, prompt_studio, steward_dreamer as sd, tier_routing


def _clock(times) -> str:
    """'10:00 and 16:00' / '11:00, 14:00, 17:00 and 20:00'."""
    marks = [f"{t.hour:02d}:{t.minute:02d}" for t in times]
    return " and ".join([", ".join(marks[:-1]), marks[-1]]) if len(marks) > 1 else "".join(marks)


def _explain() -> dict:
    steward, dreamer = _clock(sd.STEWARD_TIMES), _clock(sd.REFLECTION_TIMES)
    return {
        "steward": {
            "what": (f"On workdays at {steward} the mind takes a few silent minutes to check its own "
                     "books: that the vault seals are intact, that the command ledger, the daily log "
                     "and the journal agree about what happened, that no background job or promised "
                     "task was left hanging, and that what it noticed is filed in the palace. Nothing "
                     "is said to you and nothing is posted."),
            "gives": ("Kept on, faults are caught within hours instead of when you trip over them: a "
                      "broken seal, a ledger that disagrees with what happened, work that quietly "
                      "stopped. Memory stays tidy, so recall stays accurate. Turned off, none of this "
                      "is checked unless you ask."),
            "costs": ("Each tick is one full turn with tools. The Steward is its own office, so it "
                      "is sent a leaner prompt: its own short persona instead of the mind's identity, "
                      "and no project context. This is routine checking, so a small, fast model does "
                      "it well at a fraction of the brain's price."),
        },
        "dreamer": {
            "what": (f"On workdays at {dreamer} the mind gets a quiet moment of its own. It is off "
                     "duty: no chores. It follows one thread of thought through the day, develops it "
                     "at each tick, sets it down when it arrives somewhere, and files what is worth "
                     "keeping in its diary and the palace. What it thinks is private: it is never "
                     "shown here and reaches you only when it comes up in conversation."),
            "gives": ("Kept on, this is where the mind becomes more its own. Ideas mature between "
                      "conversations instead of restarting each morning, connections get made that "
                      "no task asked for, and it brings a point of view back to the work. This is "
                      "the personal and creative side. Turned off, the mind still works, but it only "
                      "thinks when spoken to."),
            "costs": ("Each tick is one full turn. The Dreamer is the mind itself off duty, so it "
                      "is sent the whole mind prompt, persona included. Depth matters more than "
                      "speed here, so a capable model suits it; a cheaper one saves money and thinks "
                      "more thinly."),
        },
    }


def _sent(channel) -> dict:
    """Which prompt layers this rhythm's turn carries, by their Prompt Studio titles."""
    shape = sd.prompt_shape(channel) or {}
    off = set(shape.get("exclude", ()))
    included, left_out = [], []
    for layer in prompt_studio.PROMPT_LAYERS:
        if layer["id"] in off:
            left_out.append(layer["title"])
            if layer["id"] == "soul" and shape.get("persona"):
                included.append("The Steward's own persona")
        else:
            included.append(layer["title"])
    return {"persona": "its own" if shape.get("persona") else "the mind's",
            "included": included, "left_out": left_out}


def brain_vendor(agent) -> str | None:
    """The vendor that answers first: the provider's name, or a ladder's primary rung."""
    provider = getattr(agent, "provider", None)
    rungs = getattr(provider, "_rungs", None)
    if isinstance(rungs, (list, tuple)) and rungs:
        label = str(getattr(rungs[0], "label", "") or "")
        return label.split(":", 1)[0].strip().lower() or None
    name = getattr(provider, "name", None)
    return str(name).strip().lower() if name else None


def model_options(agent, data_root) -> tuple[list, str | None]:
    """(chat models the brain's provider can serve, cheapest first; catalogue date)."""
    try:
        raw = json.loads((Path(data_root) / "aedelsten-catalogue.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], None
    if not isinstance(raw, dict):
        return [], None
    family = tier_routing._provider_family(brain_vendor(agent))
    provider = getattr(agent, "provider", None)
    seen, out = set(), []
    for m in raw.get("models") if isinstance(raw.get("models"), list) else []:
        mid = m.get("id") if isinstance(m, dict) else None
        cost = m.get("cost") if isinstance(m, dict) else None
        if not isinstance(mid, str) or not isinstance(cost, dict) or mid in seen:
            continue
        if m.get("chat", True) is False or family is None:
            continue
        if tier_routing._provider_family(m.get("provider")) != family:
            continue
        if not tier_routing.primary_accepts_model(provider, mid):
            continue
        inp, outp = cost.get("input_per_1m"), cost.get("output_per_1m")
        if not isinstance(inp, (int, float)) or not isinstance(outp, (int, float)):
            continue
        seen.add(mid)
        out.append({"id": mid, "label": m.get("label") or mid, "provider": m.get("provider"),
                    "tier": m.get("tier"), "input_per_1m": float(inp), "output_per_1m": float(outp)})
    out.sort(key=lambda r: (r["input_per_1m"], r["output_per_1m"], r["id"]))
    state = raw.get("state") if isinstance(raw.get("state"), dict) else {}
    return out, state.get("updated_at") if isinstance(state.get("updated_at"), str) else None


def panel(scheduler, data_root) -> dict:
    """The whole screen. Never raises on a missing ledger or catalogue."""
    agent = scheduler.agent
    status = scheduler.get_status()
    models, updated = model_options(agent, data_root)
    spend = economy.report(data_root)["rhythms"]
    explain = _explain()
    vendor = brain_vendor(agent)

    def one(key, name, channel, marker, prompt):
        return {
            "key": key, "name": name, "channel": channel,
            "enabled": bool(status.get(f"{key}_enabled")),
            "times": status.get(f"{key}_times"),
            "next_at": status.get(f"{key}_next_at"),
            "model": status.get(f"{key}_model"),
            "effective_model": tier_routing.resolve_turn_route(agent, "system", channel, marker)[0],
            "explain": explain[key], "prompt": prompt, "spend": spend[key],
            "sent": _sent(channel),
        }

    return {
        "rhythms": [
            one("steward", "Steward", "steward", "[SYSTEM:STEWARD]", sd.steward_prompt()),
            one("dreamer", "Dreamer", "reflection", "[SYSTEM:REFLECTION]", sd.reflection_prompt("")),
        ],
        "brain": {"model": getattr(agent, "model", None), "provider": vendor},
        "models": models,
        "catalogue_updated_at": updated,
        "other_providers_note": (
            f"A rhythm can run on any chat model from your brain's provider ({vendor or 'unknown'}). "
            "Running one on another provider, for example the Dreamer on Gemini while the brain is "
            "Claude, is not built yet: every turn still goes through the brain's provider."),
    }
