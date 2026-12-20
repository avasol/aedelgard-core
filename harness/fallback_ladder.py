"""The fallback ladder — derive an ``AGENT_MODEL_FALLBACKS`` chain from the ring.

docs/SPEC_fallback_ladder_arming.md §2a. `FallbackProvider` and the ladder
already existed and were already tested; nothing ever *set* the chain, so a dry
key (Gemini HTTP 402, 2026-11-01) still reached the operator as silence. This
module derives the chain from the brains already attached to the ring.

A slot whose recorded key-health status is ``"failed"`` (docs/SPEC_key_health.md)
is never a rung: a defunct credential behind the new brain is silence with extra
steps. ``"ok"``, ``"unreachable"`` and untested (``None``) slots stay eligible —
"unreachable" is a transient network verdict, not a verdict on the key.

Pure stdlib — deliberately no import from ``harness.providers``: this is the
rule that decides what the provider layer will be built from, so it must be
usable before (and independently of) that layer. Never raises.
"""
from __future__ import annotations

import os
from pathlib import Path

from harness import key_health, keyring, provider_table

DEFAULT_LIMIT = 2

_DOTENV_ENV = "AEDELGARD_DOTENV"
_FAILED = "failed"


def _health_root(data_root):
    """Where the key-health store lives: explicit root, else the dotenv's dir.

    ``data_root`` wins when given; otherwise ``AEDELGARD_DOTENV``'s parent is the
    data root every other seam already uses. No dotenv in the environment → no
    root → no health lookups (callers that never opted in keep old behaviour).
    """
    if data_root is not None:
        return data_root
    dotenv = os.environ.get(_DOTENV_ENV)
    if not dotenv:
        return None
    return Path(dotenv).resolve().parent


def _failed_slots(root) -> frozenset:
    """The slots whose stored key-health status is exactly ``"failed"``.

    Loaded once per call. A missing or corrupt ``key_health.json`` degrades to
    "nothing is known to be failed", so a broken store never empties the ladder.
    """
    if root is None:
        return frozenset()
    try:
        health = key_health.load(root)
    except Exception:
        return frozenset()
    if not isinstance(health, dict):
        return frozenset()
    failed = set()
    for slot, rec in health.items():
        if not isinstance(rec, dict):
            continue
        if rec.get("status") == _FAILED:
            failed.add(slot)
    return frozenset(failed)


def derive(ring: dict, primary_slot: str, *, slots=None, limit: int = DEFAULT_LIMIT,
           data_root=None) -> str:
    """Return ``"slot:model,slot:model"`` for the rungs beneath ``primary_slot``.

    Candidate slots come from ``harness.keyring.provider_slots()`` (the pinned
    table order, then Aedelsten's extra rows, then the body-only slots) unless
    ``slots`` narrows and orders them. A slot is a rung when it is not the
    primary, holds an attached key (``keyring.slot_attached``), carries a truthy
    recorded ``model`` and is not recorded as ``"failed"`` in key-health. The
    chain is capped at ``limit`` entries.

    The key-health store is resolved from ``data_root`` when given, else from
    ``AEDELGARD_DOTENV``'s parent, so every existing caller benefits without
    passing it. Only ``status == "failed"`` is skipped; ``"ok"``,
    ``"unreachable"`` and untested slots remain eligible.

    ``local`` and ``custom`` are **never** auto-derived — a rung pointing at a
    local server that may not be running is worse than no rung. This holds
    however the candidates are supplied: an explicit ``slots`` narrows and
    orders the list, it never re-admits a body-only slot, so BODY_ONLY is
    filtered out in BOTH branches.

    A ``local`` primary gets **no** rungs at all: a local brain is chosen so
    that the words stay on the machine, and a ladder would send them to a cloud
    provider the moment the local server is slow or down.

    Never raises: a malformed ring, a non-dict record, a non-str
    ``primary_slot`` or an unreadable key-health store simply yields ``""`` (or
    an unshortened ladder).
    """
    try:
        if primary_slot == "local":
            return ""
        if slots is None:
            candidates = keyring.provider_slots()
        else:
            candidates = slots
        failed = _failed_slots(_health_root(data_root))
        rungs = []
        for slot in candidates:
            if not isinstance(slot, str):
                continue
            if slot in provider_table.BODY_ONLY:
                continue
            if slot == primary_slot:
                continue
            if slot in failed:
                continue
            if not keyring.slot_attached(ring, slot):
                continue
            rec = ring.get(slot)
            if not isinstance(rec, dict):
                continue
            model = rec.get("model")
            if not model:
                continue
            rungs.append(f"{slot}:{model}")
            if len(rungs) >= limit:
                break
        return ",".join(rungs)
    except Exception:
        return ""
