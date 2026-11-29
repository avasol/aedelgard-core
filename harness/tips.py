"""TIPS — one thing worth knowing, once in a while (docs/SPEC_tips.md).

A body has more in it than a new person finds by looking: things they know
from other tools or subscriptions under another name, and things a key they
hold (or lack) decides. The catalogue ships in the Mind (`tower/tips.json`).
This module picks at most one tip at a time:

* nothing during a body's first day, then one, then the next a few days after
  the last was seen;
* fitted to the facts the caller gives (the key slots held, "aedk");
* never the same tip twice, and silent once every fitting tip was seen;
* the next one straight away when the person asks for another (`eager`);
* silent for a month after `pause`, and always when AEDELGARD_TIPS=0.

State is one small file, `<data>/config/tips_state.json`. Nothing here raises:
a missing or damaged catalogue or state file means no tip, and a damaged state
file is never overwritten.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

CATALOGUE = Path(__file__).resolve().parent.parent / "tower" / "tips.json"
FIRST_AFTER_S = 86400            # a new body is left alone for a day
EVERY_S = 3 * 86400              # then at most one tip every three days
PAUSE_S = 30 * 86400             # "Pause tips" keeps them away for a month
_STATE_FILE = "tips_state.json"

# The tips are also the curriculum: every slash command the body registers has
# a tip that teaches it (its `command` field), or stands here with the reason
# it is deliberately not taught. tests/test_tips.py holds this to the registry.
NOT_TAUGHT = {
    "kin": "experimental two-mind dead drop; not a product feature (docs/KIN_DROP.md)",
}


def load_catalogue(path=None) -> list:
    """The tips, in the order they are offered; ``[]`` when there are none."""
    try:
        raw = json.loads(Path(path or CATALOGUE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = raw.get("tips") if isinstance(raw, dict) else None
    return [t for t in items if isinstance(t, dict) and t.get("id")] if isinstance(items, list) else []


def _state_path(data_root) -> Path:
    return Path(data_root) / "config" / _STATE_FILE


def _load_state(data_root):
    """The state dict; ``{}`` when there is no file yet, ``None`` when unreadable."""
    try:
        raw = json.loads(_state_path(data_root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _save_state(data_root, state: dict) -> None:
    path = _state_path(data_root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    except OSError:
        return
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state, indent=2, sort_keys=True))
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _fits(tip: dict, facts: set) -> bool:
    when = tip.get("when") or {}
    has_any, has_none = when.get("has_any"), when.get("has_none")
    if has_any and not (set(has_any) & facts):
        return False
    return not (has_none and (set(has_none) & facts))


def next_tip(data_root, facts, now=None, catalogue=None, env=None, eager=False):
    """The tip to show now, or None. `facts` is the set of key slots held, plus
    "aedk" when the body has an Aedelgard key. `eager` is the person asking for
    another: the wait between tips is skipped, a pause or the off switch is not."""
    env = os.environ if env is None else env
    if (env.get("AEDELGARD_TIPS") or "").strip() == "0":
        return None
    now = time.time() if now is None else now
    state = _load_state(data_root)
    if state is None:
        return None
    if "started" not in state:
        _save_state(data_root, {**state, "started": now})
        return None
    if now < state.get("paused_until", 0):
        return None
    seen = state.get("seen") or {}
    if not eager and (now < state["started"] + FIRST_AFTER_S
                      or (seen and now < max(seen.values()) + EVERY_S)):
        return None
    facts = set(facts)
    for tip in load_catalogue(catalogue):
        if tip["id"] not in seen and _fits(tip, facts):
            return tip
    return None


def mark_seen(data_root, tip_id: str, now=None, catalogue=None) -> bool:
    """Record that the person has seen `tip_id`; False for an unknown tip."""
    state = _load_state(data_root)
    if state is None or tip_id not in {t["id"] for t in load_catalogue(catalogue)}:
        return False
    seen = dict(state.get("seen") or {})
    seen[tip_id] = time.time() if now is None else now
    _save_state(data_root, {**state, "seen": seen})
    return True


def pause(data_root, now=None) -> None:
    """Keep tips away for PAUSE_S."""
    state = _load_state(data_root)
    if state is None:
        return
    now = time.time() if now is None else now
    _save_state(data_root, {**state, "paused_until": now + PAUSE_S})
