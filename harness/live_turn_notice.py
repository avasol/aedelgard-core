"""LIVE TURN NOTICE (docs/SPEC_live_turn_notice.md).

The reverse race of SPEC_turn_exclusion: a user turn opens while a drone-bell
review turn is already live, and the two review the same job. The bell was made
to wait; here the USER turn is instead TOLD — from machine truth — what the
other turn is doing. The user never waits.

Pure module: no state, no I/O, deterministic, never raises.
"""

NOTICE_HEADER = "## Another turn of yours is live"

INTERRUPTED_HEADER = "## A turn was cut off in another channel"

INTERRUPTED_DUTY = ("It never replied. Tell the user it was cut off, then "
                    "finish it here or say why not; do not wait for them to "
                    "repeat it.")

DO_NOT_TOUCH = ("Do not review, merge, commit or push those jobs in this turn; "
                "that turn delivers their result.")

CAUTION = ("Check git log before committing to a repository that turn may be "
           "using.")


def reviewing_ids(projection) -> list[str]:
    """Sorted ids of records whose ``phase == "reviewing"``.

    Tolerates ``None`` and non-dict items (skipped). Never raises.
    """
    out = []
    try:
        for rec in projection:
            if not isinstance(rec, dict):
                continue
            if rec.get("phase") != "reviewing":
                continue
            rid = rec.get("id")
            if rid is None:
                continue
            out.append(rid)
    except Exception:
        return []
    try:
        return sorted(out)
    except Exception:
        return []


def _other_channels(current_channel, live_channels):
    others = set()
    for ch in live_channels:
        if ch == current_channel:
            continue
        others.add(ch)
    return others


def build_interrupted(records) -> str | None:
    """A prompt block telling this turn that a turn in another channel was cut
    off mid-work, so it takes it on. ``None`` for no records; bad input -> None.

    One line per record: ``- channel <channel>: "<user_head>" (<N> actions
    done; trail: <_path>)`` followed by the fixed ``INTERRUPTED_DUTY`` line.
    Deterministic; never raises.
    """
    try:
        if not records:
            return None
        lines = [INTERRUPTED_HEADER]
        for rec in records:
            if not isinstance(rec, dict):
                return None
            channel = rec.get("channel")
            head = rec.get("user_head") or ""
            steps = rec.get("steps") or []
            n = len(steps)
            path = rec.get("_path", "")
            lines.append(f'- channel {channel}: "{head}" '
                         f'({n} actions done; trail: {path})')
        lines.append(INTERRUPTED_DUTY)
        return "\n".join(lines)
    except Exception:
        return None


def build(current_channel, live_channels, reviewing) -> str | None:
    """A prompt block telling this turn that another turn is live, or ``None``.

    ``None`` when there is no live channel other than ``current_channel``.
    Deterministic; bad input -> ``None``.
    """
    try:
        others = _other_channels(current_channel, live_channels)
    except Exception:
        return None
    if not others:
        return None
    try:
        lines = [NOTICE_HEADER,
                 "Other live channels: " + ", ".join(sorted(others))]
        ids = sorted(reviewing or [])
        if ids:
            lines.append("Jobs under review elsewhere: " + ", ".join(ids))
            lines.append(DO_NOT_TOUCH)
        else:
            lines.append(CAUTION)
        return "\n".join(lines)
    except Exception:
        return None

