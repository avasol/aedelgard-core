"""compass_profile.py — heading profile loader.

Each COMPASS heading may have a companion JSON profile at:
    config/visions/{slug}.json

A profile carries the mechanics that switch with the heading:

    {
        "model":      "claude-sonnet-4-6",   // optional — overrides AGENT_MODEL
        "skills":     ["@garden", "@all"],    // skill heading tags active here
        "scope":      "garden",              // palace hall scope (defaults to slug)
        "bearing":    "Client website…"      // shown in banner (optional)
    }

If no profile exists, defaults are used (current env model, all untagged skills).
The profile is read by the harness before each turn — never cached across turns
so a profile edit takes effect on the very next message.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .atomic_write import write_text_atomic

log = logging.getLogger("aedelgard.compass")

_DEFAULTS: dict[str, Any] = {
    "model":   None,    # None = keep current AGENT_MODEL
    "skills":  ["@all"],
    "scope":   None,    # None = use heading slug
    "bearing": "",
    "repos":   [],      # slugs of repos bound to this heading (1-to-many shoulders)
    "primary_repo": None,  # filesystem path of the main working tree for this heading
}


def load(config_dir: str | Path, heading_slug: str) -> dict[str, Any]:
    """Load the profile for the given heading slug.

    Returns a dict with keys: model, skills, scope, bearing.
    Missing keys fall back to _DEFAULTS. Never raises.
    """
    config_dir = Path(config_dir)
    profile_path = config_dir / "visions" / f"{heading_slug}.json"
    data: dict = {}
    if profile_path.exists():
        try:
            data = json.loads(profile_path.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning("compass_profile: could not load %s: %s", profile_path, e)
    result = dict(_DEFAULTS)
    result.update({k: v for k, v in data.items() if k in _DEFAULTS})
    if result["scope"] is None:
        result["scope"] = heading_slug
    return result


def save(config_dir: str | Path, heading_slug: str, profile: dict[str, Any]) -> None:
    """Persist a profile. Creates config/visions/ if needed."""
    config_dir = Path(config_dir)
    visions_dir = config_dir / "visions"
    visions_dir.mkdir(parents=True, exist_ok=True)
    path = visions_dir / f"{heading_slug}.json"
    write_text_atomic(path, json.dumps(profile, indent=2, ensure_ascii=False))
    log.info("compass_profile: saved profile for heading '%s' → %s", heading_slug, path)


def active_profile(config_dir: str | Path) -> tuple[str | None, dict[str, Any]]:
    """Return (heading_slug, profile) for the current compass corridor.

    Returns (None, defaults) when drifting (no open corridor).
    """
    try:
        from . import compass
        c = compass.current()
        if not c:
            return None, dict(_DEFAULTS)
        s = compass.slug(c.get("name", ""))
        return s, load(config_dir, s)
    except Exception as e:
        log.debug("compass_profile.active_profile: %s", e)
        return None, dict(_DEFAULTS)
