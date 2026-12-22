"""THE ROUTINE SWITCHES: the morning and goodnight turns may be switched off.

``<data>/routine_switches.json`` holds ``{"morning": bool, "goodnight": bool}``,
written by the Tower (tower/app_controls.py, ``POST /api/scheduler/routine``).
Both are ON when the file or the key is absent, so a body nobody touched
behaves as before. Off skips only the mind's turn (the greeting); the
housekeeping around it (palace glean, ledger digest, reaper, extension hooks,
a heartbeat that opted into ending at goodnight) still runs. Never raises.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

FILE_NAME = "routine_switches.json"
NAMES = ("morning", "goodnight")


def load(data_root) -> dict:
    """``{"morning": bool, "goodnight": bool}``; absent or unreadable means on."""
    out = {name: True for name in NAMES}
    if data_root is None:
        return out
    try:
        data = json.loads((Path(data_root) / FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return out
    if isinstance(data, dict):
        out.update({k: v for k, v in data.items() if k in NAMES and isinstance(v, bool)})
    return out


def enabled(data_root, name: str) -> bool:
    return load(data_root).get(name, True)


def save(data_root, name: str, on: bool) -> dict:
    """Set one routine on or off, atomically. Returns the whole state."""
    if name not in NAMES:
        raise ValueError(f"routine must be one of {', '.join(NAMES)}")
    state = load(data_root)
    state[name] = bool(on)
    root = Path(data_root)
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / (FILE_NAME + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, root / FILE_NAME)
    return state
