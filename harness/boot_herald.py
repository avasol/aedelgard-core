"""The Herald at the Gate — the body announces its own wake.

One short templated line, zero brain tokens, once per process life, suppressed
when a one-shot wake is armed, silent (not crashed) when no channel exists.
See SPEC_boot_herald.md.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger("aedelgard.herald")

DEFAULT_TEMPLATE = "⟡ {name} is awake — Mind {version} · brain {brain}"

_ENV_TEMPLATE = "AEDELGARD_HERALD_TEXT"

# Once-per-process life flag: reconnects, channel restarts or extension
# respawns within the same boot never re-herald.
_announced = False


class _SafeDict(dict):
    """Leave unknown placeholders intact instead of raising KeyError."""

    def __missing__(self, key):
        return "{" + key + "}"


def compose_herald(name, version, brain, template=None) -> str:
    """Compose the one-line herald. Pure: no I/O, no side effects."""
    if template is None:
        template = DEFAULT_TEMPLATE
    return template.format_map(
        _SafeDict(name=name, version=version, brain=brain)
    )


def _effective_template(template):
    if template is not None:
        return template
    env = os.environ.get(_ENV_TEMPLATE)
    if env is not None:
        return env
    return DEFAULT_TEMPLATE


def reset_for_tests() -> None:
    """Clear the once-per-process flag (tests only)."""
    global _announced
    _announced = False


async def announce(
    hub,
    *,
    name,
    version,
    brain,
    pending_wake,
    template=None,
    retries=24,
    delay=5.0,
) -> bool:
    """Deliver the herald once. Never raises into the boot path."""
    global _announced

    if pending_wake:
        return False

    effective = _effective_template(template)
    stripped = effective.strip()
    if stripped == "" or stripped == "off":
        return False

    if _announced:
        return False

    text = compose_herald(name, version, brain, template=effective)

    # Only hubs that understand the journal kwarg (the real ChannelHub) get it;
    # duck-typed hubs without it keep the old call shape.
    try:
        supports_journal = "journal" in inspect.signature(hub.deliver).parameters
    except (TypeError, ValueError):
        supports_journal = False

    for attempt in range(max(1, retries)):
        try:
            # Journal only on the first attempt: retries exist to catch a
            # channel still connecting, never to re-file the herald.
            if supports_journal:
                delivered = await hub.deliver(text, event="boot",
                                              journal=(attempt == 0))
            else:
                delivered = await hub.deliver(text, event="boot")
        except Exception:
            log.exception("herald delivery failed")
            return False
        if delivered:
            _announced = True
            return True
        if attempt < max(1, retries) - 1:
            await asyncio.sleep(delay)

    return False


def start_in_background(agent, scheduler, config_dir):
    """Spawn the herald in a daemon thread. Never raises into the boot path."""
    try:
        hub = getattr(agent, "channels", None)
        if hub is None:
            return None

        name = getattr(agent, "mind_name", None) or "Aedelgard"
        brain = getattr(agent, "model", None) or "?"

        version = "dev"
        try:
            vf = Path(config_dir).resolve().parent / "mind" / ".version"
            if vf.exists():
                version = vf.read_text(encoding="utf-8").strip() or "dev"
        except Exception:
            version = "dev"

        pending_wake = getattr(scheduler, "pending_wake", None)

        def _target():
            try:
                asyncio.run(announce(
                    hub,
                    name=name,
                    version=version,
                    brain=brain,
                    pending_wake=pending_wake,
                ))
            except Exception:
                log.exception("herald background thread failed")

        thread = threading.Thread(target=_target, daemon=True)
        thread.start()
        return thread
    except Exception:
        log.exception("herald start_in_background failed")
        return None
