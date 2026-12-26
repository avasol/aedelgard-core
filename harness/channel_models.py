"""THE CHANNEL'S OWN BRAIN: a conversation channel may run on a cheaper model.

A casual channel (a Discord room, say) need not ride the flagship brain. Two
sources name a channel's model, both off by default:

- ``AGENT_CHANNEL_MODELS`` — ``<channel>=<model>`` pairs, comma-separated,
  e.g. ``100000000000000001=gemini-4-hydrogen``.
- ``<data>/channel_models.json`` — ``{"<channel>": "<model>"}``, written by the
  Tower route (tower/channel_model_routes.py). It wins over the env for the
  channels it names.

The turn router (harness/tier_routing.resolve_turn_route) asks ``model_for``
each turn and ignores a pick the brain's provider cannot serve, so a stale
choice after a brain switch never misroutes a turn. Never raises.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
from pathlib import Path

from . import tier_routing

log = logging.getLogger("aedelgard.channel_models")

ENV = "AGENT_CHANNEL_MODELS"
FILE_NAME = "channel_models.json"

# The chain a unified owner DM turn is asked for its model in: the scope keys
# set by the caller, then the Discord extension's own name, then 'tower'.
_SCOPE_KEYS: contextvars.ContextVar = contextvars.ContextVar(
    "aedelgard_channel_surface_scope", default=())


@contextlib.contextmanager
def owner_surface_scope(*legacy_keys):
    """Run this turn as the unified owner thread, keeping its own model.

    An inbound Discord DM turn now runs on ``channel_id="tower"`` (one thread on
    every surface), but the operator may have chosen a model for the DM channel
    itself. Inside this scope :func:`model_for` asks the legacy keys FIRST and
    only then 'tower', so the choice they made for Discord keeps answering their
    DM. Outside the scope 'tower' uses its own configured model again.
    """
    keys = tuple(str(k) for k in legacy_keys if k)
    token = _SCOPE_KEYS.set(keys)
    try:
        yield keys
    finally:
        try:
            _SCOPE_KEYS.reset(token)
        except ValueError:  # a different context — leave the var alone
            pass


def active_surface_conv() -> str | None:
    """The conversation id of the surface this turn is running on, if known.

    Inside :func:`owner_surface_scope` the first legacy key is the real conv of
    the surface that carried the turn (a Discord DM channel id, say). A caller
    that only has the unified journal key ``'tower'`` can use this to name the
    conversation the user is actually watching — never ``'tower'`` itself.

    Outside a scope, or when the scope is empty (or unreadable), returns
    ``None``. Never raises.
    """
    try:
        scope = tuple(_SCOPE_KEYS.get() or ())
    except Exception:  # pragma: no cover - a hostile context var
        return None
    if not scope:
        return None
    first = scope[0]
    if isinstance(first, str) and first:
        return first
    return None


def _scope_chain(key: str) -> tuple:
    """The keys consulted, in order, for ``key`` inside an owner-DM scope."""
    scope = tuple(_SCOPE_KEYS.get() or ())
    if key != "tower" or not scope:
        return (key,)          # outside the scope nothing is overridden
    try:
        from .channel_migration import DISCORD_EXT
    except Exception:  # pragma: no cover - import cycle guard
        DISCORD_EXT = "aedelgard-discord"
    chain = list(_SCOPE_KEYS.get() or ())
    chain.append(DISCORD_EXT)
    chain.append(key)
    return tuple(chain)


def _from_env(environ) -> dict:
    out = {}
    for pair in (environ.get(ENV) or "").split(","):
        channel, sep, model = pair.partition("=")
        if sep and channel.strip() and model.strip():
            out[channel.strip()] = model.strip()
    return out


def load(data_root) -> dict:
    """The Tower-set choices on disk (``{}`` when absent or unreadable)."""
    try:
        data = json.loads((Path(data_root) / FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v.strip() for k, v in data.items() if isinstance(v, str) and v.strip()}


def save(data_root, chosen: dict) -> None:
    """Write the Tower's choices atomically, creating ``data_root`` if missing."""
    root = Path(data_root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / FILE_NAME
    tmp = root / (FILE_NAME + ".tmp")
    try:
        tmp.write_text(json.dumps(chosen, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def all_for(agent, environ=None) -> dict:
    """Every channel's chosen model: the env, then the Tower's choices on top."""
    environ = os.environ if environ is None else environ
    chosen = _from_env(environ)
    tower = getattr(agent, "channel_models", None)
    if isinstance(tower, dict):
        chosen.update({str(k): v for k, v in tower.items() if isinstance(v, str) and v})
    return chosen


def model_for(agent, channel_id, environ=None) -> str | None:
    """The model chosen for this channel, or None for the brain's own.

    Inside an :func:`owner_surface_scope` (a unified owner DM turn running on
    'tower') the legacy keys win: the scope keys, then 'aedelgard-discord', then
    'tower' itself.
    """
    if channel_id is None:
        return None
    try:
        table = all_for(agent, environ)
        key = str(channel_id).strip()
        for candidate in _scope_chain(key):
            chosen = table.get(candidate)
            if isinstance(chosen, str) and chosen:
                return chosen
        return None
    except Exception:  # noqa: BLE001 - routing must never break a turn
        log.debug("channel model lookup failed", exc_info=True)
        return None


def brain_vendor(agent) -> str | None:
    """The vendor that answers first: the provider's name, or a ladder's primary rung."""
    provider = getattr(agent, "provider", None)
    rungs = getattr(provider, "_rungs", None)
    if isinstance(rungs, (list, tuple)) and rungs:
        label = str(getattr(rungs[0], "label", "") or "")
        return label.split(":", 1)[0].strip().lower() or None
    name = getattr(provider, "name", None)
    if not name and isinstance(provider, str):
        # A plain provider name is a supported shape everywhere else in the
        # router (`provider_accepts_model` takes one), so it must not read as
        # "no vendor" here — that silently emptied the offered model list.
        name = provider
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
    # A multi-vendor door (Nebius, Berget, an aggregator) has no model family:
    # its catalogue rows name it in `provider` and nothing else can tell which
    # models it serves. Treating "no family" as "no models" offered an empty
    # list for the primary brain, so no channel could ever be pointed at a
    # model the brain demonstrably runs.
    vendor = brain_vendor(agent)
    provider = getattr(agent, "provider", None)
    seen, out = set(), []
    for m in raw.get("models") if isinstance(raw.get("models"), list) else []:
        mid = m.get("id") if isinstance(m, dict) else None
        cost = m.get("cost") if isinstance(m, dict) else None
        if not isinstance(mid, str) or not isinstance(cost, dict) or mid in seen:
            continue
        if m.get("chat", True) is False:
            continue
        if family is None:
            if not vendor or str(m.get("provider") or "").strip().lower() != vendor:
                continue
        elif tier_routing._provider_family(m.get("provider")) != family:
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
