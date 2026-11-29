"""THE RING REMEMBERS — a content fingerprint of the ring a body boots on.

The ring a body boots on is chosen by a chain of DERIVED paths, never by a
stored choice:

    user_data_dir() -> AEDELGARD_DOTENV -> Path(dotenv).resolve().parent
      -> local-keyring.enc if it exists, else keyring.enc (under the aedk)

Every link is derived, and the store decision has never been *recorded*. This
module records WHICH ring it was: a 16-hex fingerprint over the things that
make a ring *this* ring — the store that was opened, the resolved ``.env``
path, the active brain, the sorted names of slots holding an attached key, and
the recorded ``model`` per attached slot.

Reasoning (docs/SPEC_ring_identity.md §2):
  * A fingerprint is over *content*, not bytes. ``seal_keyring`` re-seals with
    a fresh nonce, so the bytes differ on every save while the content does
    not — a re-save must keep the same identity.
  * Presence is what identity needs; MATERIAL is not. No key bytes and no
    key-derived hash ever enter the fingerprint: a fingerprint of a secret is
    an oracle for the secret, and the record is written to disk in the clear.

Pure stdlib (hashlib/json) and no harness imports. Never raises.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

__all__ = ["identity", "attached_slots"]


def _attached(ring) -> dict:
    """The attached slots of ``ring`` mapped to their recorded model.

    A slot is attached when its record is a dict carrying a truthy ``"key"``.
    The key MATERIAL is never read beyond that truth test. Non-dict rings yield
    an empty mapping; a slot whose record is not a dict is skipped. Never
    raises.
    """
    out: dict = {}
    if not isinstance(ring, dict):
        return out
    for name, rec in ring.items():
        try:
            if isinstance(rec, dict) and rec.get("key"):
                slot = name if isinstance(name, str) else str(name)
                out[slot] = rec.get("model") or ""
        except Exception:
            continue
    return out


def attached_slots(ring) -> list:
    """The sorted names of slots holding an attached key. Never raises."""
    try:
        return sorted(_attached(ring))
    except Exception:
        return []


def identity(ring, store: str, dotenv_path) -> str:
    """The first 16 hex chars of a sha256 over this ring's canonical content.

    Covers the store that was opened, the resolved dotenv path, ``_active``,
    the sorted attached-slot names, and the model recorded per attached slot.
    Key material is never included. Coerces non-str ``store``/``dotenv_path``
    with ``str()`` and treats a non-dict ``ring`` as ``{}``. Never raises.
    """
    try:
        attached = _attached(ring)
        try:
            dotenv = str(Path(dotenv_path).resolve())
        except Exception:
            dotenv = str(dotenv_path)
        active = (ring.get("_active") or "") if isinstance(ring, dict) else ""
        payload = {
            "store": str(store),
            "dotenv": dotenv,
            "active": active,
            "slots": sorted(attached),
            "models": {slot: attached[slot] for slot in sorted(attached)},
        }
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
    except Exception:
        return ""
