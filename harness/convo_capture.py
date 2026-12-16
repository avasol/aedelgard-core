"""THE STEADY CAPTURE: file a live conversation into the palace as it runs.

Before this, a conversation reached the palace only when context was dropped
(trim, 413, /compress, /new, rollover). A thread that never grew large enough
to trim, or a body that stopped before it did, left nothing in the palace but
the journal. Upstream MemPalace's own hooks (hooks_cli.py) mine every 15 human
messages, on PreCompact and on SessionEnd; G3's best arm (stock convo_miner,
exchange mode, periodic capture) was that shape. This is Aedelgard's version:

- every ``AEDELGARD_CAPTURE_EVERY`` finished turns per channel (default 15,
  upstream's ``SAVE_INTERVAL``; 0 turns it off), and
- on the first finished turn of each channel after boot, which files whatever
  the journal replay restored but an unclean stop never archived (the body
  has no reliable shutdown hook, so this stands in for SessionEnd).

Only complete exchanges are present at a turn's end. The archive itself is
`palace.archive_conversation`: exchange format, the open Compass heading's
wing, automated channels refused, and the exchange-key ledger so the trims
and rollovers that later drop the same exchanges do not file them again.
"""

from __future__ import annotations

import asyncio
import logging
import os

log = logging.getLogger("aedelgard.convo_capture")

DEFAULT_EVERY = 15


def every() -> int:
    """Turns between captures; 0 means off."""
    raw = os.environ.get("AEDELGARD_CAPTURE_EVERY", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_EVERY
    except ValueError:
        return DEFAULT_EVERY


def due(counts: dict, channel_id: str) -> bool:
    """Count one finished turn; True when the channel should be captured now."""
    n = every()
    if n <= 0 or os.environ.get("AEDELGARD_NO_PALACE", "0") == "1":
        return False
    if channel_id not in counts:
        counts[channel_id] = 0
        return True
    counts[channel_id] += 1
    if counts[channel_id] >= n:
        counts[channel_id] = 0
        return True
    return False


def capture(channel_id: str, messages: list) -> bool:
    """Schedule a fire-and-forget archive of the thread's new exchanges."""
    try:
        from . import palace
        if not messages or palace.is_excluded_archive_channel(channel_id):
            return False
        asyncio.get_running_loop().create_task(palace.archive_conversation(
            channel_id, list(messages), agent="convo-capture"))
        log.info("Steady capture queued (channel=%s, messages=%d)",
                 channel_id, len(messages))
        return True
    except Exception as e:  # noqa: BLE001 — capture must never break a turn
        log.warning("Steady capture failed to queue (channel=%s): %s", channel_id, e)
        return False
