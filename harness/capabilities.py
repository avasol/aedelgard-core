"""CAPABILITIES — keys declared by extensions, held by the keyring, granted by
approval. SPEC_extensions.md §13.2–§13.5.

Stdlib only. This module may import ``keyring`` at the top (for the reserved
brain slots); ``keyring`` must import this module only inside functions, so the
import graph stays acyclic.
"""
from __future__ import annotations

import os
import re

from harness import keyring

SLOT_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")

RESERVED = set(keyring.PROVIDER_SLOTS) | {"discord", "aedk", "edge", "github"}

# Slots a ``kind: channel`` extension may declare (SPEC_channels.md §8).
CHANNEL_SLOTS = {"discord"}

LEGACY_ENV = {
    "elevenlabs": "ELEVENLABS_API_KEY",
    "firecrawl": "FIRECRAWL_API_KEY",
    "tavily": "TAVILY_API_KEY",
}

_ENV_PREFIX = "AEDELGARD_KEY_"


def is_reserved(slot) -> bool:
    """True for brain slots, comms slots and anything starting with ``_``."""
    if not isinstance(slot, str):
        return False
    return slot in RESERVED or slot.startswith("_")


def env_var(slot: str) -> str:
    """The process variable that carries a capability slot's key."""
    return _ENV_PREFIX + slot.upper().replace("-", "_")


def validate_slots(value, kind=None):
    """``None`` when ``value`` is a valid ``keyring_slots`` list, else an error.

    A slot in ``CHANNEL_SLOTS`` is accepted (not "reserved") when ``kind`` is
    ``"channel"`` (SPEC_channels.md §8).
    """
    if not isinstance(value, list):
        return "keyring_slots must be a list"
    seen = set()
    for entry in value:
        if not isinstance(entry, dict):
            return "each keyring slot must be an object"
        slot = entry.get("slot")
        if not isinstance(slot, str):
            return "each keyring slot needs a 'slot' string"
        if is_reserved(slot) and not (kind == "channel" and slot in CHANNEL_SLOTS):
            return f"slot {slot!r} is reserved"
        if not SLOT_RE.match(slot):
            return f"slot {slot!r} is not a valid service id"
        if slot in seen:
            return f"duplicate slot {slot!r}"
        seen.add(slot)
        label = entry.get("label")
        if not isinstance(label, str) or not label or len(label) > 80:
            return f"slot {slot!r} needs a label of 1-80 characters"
        why = entry.get("why")
        if why is not None and (not isinstance(why, str) or len(why) > 200):
            return f"slot {slot!r} has an invalid 'why'"
        prefix = entry.get("prefix")
        if prefix is not None and (not isinstance(prefix, str) or len(prefix) > 16):
            return f"slot {slot!r} has an invalid 'prefix'"
        get_url = entry.get("get_url")
        if get_url is not None and (not isinstance(get_url, str)
                                    or not get_url.startswith("https://")):
            return f"slot {slot!r} has an invalid 'get_url'"
    return None


def ring_env(ring) -> dict:
    """``{env_var(slot): key}`` for every non-reserved ring entry with a key.

    Channel slots (``CHANNEL_SLOTS``) are exported too, even though they are
    reserved in general (SPEC_channels.md §8).
    """
    out = {}
    if not isinstance(ring, dict):
        return out
    for slot, entry in ring.items():
        if not isinstance(slot, str):
            continue
        if is_reserved(slot) and slot not in CHANNEL_SLOTS:
            continue
        if not isinstance(entry, dict):
            continue
        key = entry.get("key")
        if key:
            out[env_var(slot)] = key
    return out


def present(environ=None) -> set:
    """The set of capability slots whose key is present in the environment."""
    if environ is None:
        environ = os.environ
    out = set()
    for key, value in environ.items():
        if not value or not isinstance(key, str):
            continue
        if key.startswith(_ENV_PREFIX):
            out.add(key[len(_ENV_PREFIX):].lower().replace("_", "-"))
    for slot, var in LEGACY_ENV.items():
        if environ.get(var):
            out.add(slot)
    return out


def secret(slot, environ=None, kind=None):
    """The key for ``slot``, or ``None``. Reserved slots never yield a secret."""
    if is_reserved(slot) and not (slot in CHANNEL_SLOTS and kind == 'channel'):
        return None
    if environ is None:
        environ = os.environ
    value = environ.get(env_var(slot))
    if value:
        return value
    legacy = LEGACY_ENV.get(slot)
    if legacy:
        value = environ.get(legacy)
        if value:
            return value
    return None


def missing(record, present_set) -> list:
    """Declared slot ids, in declared order, that are absent from ``present_set``."""
    slots = record.get("keyring_slots") if isinstance(record, dict) else None
    if not isinstance(slots, list):
        return []
    out = []
    for entry in slots:
        if not isinstance(entry, dict):
            continue
        slot = entry.get("slot")
        if isinstance(slot, str) and slot not in present_set:
            out.append(slot)
    return out


def capability_cards(records, ring_masked) -> list:
    """The capability cards shown by ``/keys`` and the Lodge, sorted by slot."""
    ring_masked = ring_masked if isinstance(ring_masked, dict) else {}
    declaring = {}
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        if rec.get("state") not in ("enabled", "disabled", "awaiting_approval"):
            continue
        name = rec.get("name", "")
        for entry in rec.get("keyring_slots") or []:
            if not isinstance(entry, dict):
                continue
            slot = entry.get("slot")
            if not isinstance(slot, str):
                continue
            declaring.setdefault(slot, []).append((name, entry))

    slots = set(declaring)
    for slot in ring_masked:
        if not isinstance(slot, str) or is_reserved(slot):
            continue
        slots.add(slot)

    cards = []
    for slot in sorted(slots):
        entries = declaring.get(slot, [])
        first = entries[0][1] if entries else {}
        ring_entry = ring_masked.get(slot) or {}
        cards.append({
            "slot": slot,
            "label": first.get("label") or slot,
            "why": first.get("why") or "",
            "prefix": first.get("prefix") or "",
            "get_url": first.get("get_url") or "",
            "used_by": sorted(n for n, _ in entries),
            "present": bool(ring_entry.get("present")),
        })
    return cards
