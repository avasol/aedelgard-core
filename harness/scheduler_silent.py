"""Silent-tick detection for scheduled turns.

A scheduled tick may legitimately have nothing to say. Claude says that with
zero visible tokens; other providers cannot always do that, so they emit a
sentinel string or a short suppression artifact instead. Those are envelope
text, never something a person asked to see, so they are logged and not
delivered.
"""
from __future__ import annotations

import re

SILENT_SENTINEL = "[SILENT]"

# Explicit, model-emitted "say nothing" markers (compared after strip/lower and
# with an optional trailing period).
SILENT_SENTINELS = frozenset({"[silent]", "heartbeat_ok"})

# Channels driven by the scheduler rather than by a person. Only these may be
# silenced by a bare sentinel: a chat reply of "[SILENT]" from a human-shaped
# conversation must still be spoken.
SCHEDULED_CHANNEL_IDS = frozenset({"heartbeat", "morning", "goodnight", "dead_drop", "github", "azure"})

# Non-Claude providers often refuse to emit 0 tokens after thinking and leak a
# suppression artifact instead. Keep the window small so a real update that
# merely mentions the word is still delivered.
_SUPPRESSION_ARTIFACT_MAX_CHARS = 80
_SUPPRESSION_ARTIFACT = "抑制"
_NO_CONTENT_RE = re.compile(r"no content", re.IGNORECASE)


def is_scheduled_channel(channel_id: str) -> bool:
    """True for channels the scheduler speaks on (never a person's chat)."""
    cid = (channel_id or "").strip().lower()
    return cid in SCHEDULED_CHANNEL_IDS or cid.startswith("ext:")


# "[SILENT] reason" is still silent on a scheduled channel when it stays short:
# the words after the sentinel are the mind's reason, logged with the wake's
# outcome (harness/wake_outcomes.py) and never delivered.
SILENT_REASON_MAX_CHARS = 300


def silent_reason(spoken: str, channel_id: str) -> str | None:
    """The reason after a leading [SILENT] on a scheduled channel ("" when
    bare), or None when the reply is not a reasoned silence."""
    text = (spoken or "").strip()
    if (not is_scheduled_channel(channel_id) or len(text) > SILENT_REASON_MAX_CHARS
            or not text.lower().startswith(SILENT_SENTINEL.lower())):
        return None
    return text[len(SILENT_SENTINEL):].strip(" \t\r\n.:-—")


def is_silent_tick(spoken: str, channel_id: str, empty_placeholder: str) -> bool:
    """True when a scheduled turn produced nothing worth delivering.

    Covers three cases: (1) empty/whitespace or the provider's empty-reply
    placeholder — silent on ANY channel, since that is envelope text; (2) an
    explicit sentinel ([SILENT], HEARTBEAT_OK, case-insensitive, optional
    trailing period) on a scheduler-driven channel; (3) on the heartbeat
    channel, the non-Claude suppression artifacts ("No content." or a short
    string carrying "抑制").
    """
    text = (spoken or "").strip()
    if not text or text == empty_placeholder:
        return True
    if not is_scheduled_channel(channel_id):
        return False
    normalized = text.lower().rstrip(".").strip()
    if normalized in SILENT_SENTINELS or silent_reason(text, channel_id) is not None:
        return True
    if (channel_id or "").strip().lower() != "heartbeat":
        return False
    if _NO_CONTENT_RE.fullmatch(normalized):
        return True
    return _SUPPRESSION_ARTIFACT in text and len(text) <= _SUPPRESSION_ARTIFACT_MAX_CHARS
