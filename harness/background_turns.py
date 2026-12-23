"""BACKGROUND TURNS: which running turns are the conversation, and which are
the body's own rhythms.

The Steward and the Dreamer run silent turns on their own channels. They are
work the person did not ask for in this moment and cannot read as chat, so the
Tower shows them apart from the conversation: GET /api/activity reports them in
`background`, and `brain_busy` stays the conversation's alone.

Every other channel speaks to the person (the Tower chat, morning, goodnight,
heartbeat, wake, drone reviews, a kin letter), and so does a turn whose channel
is unknown: when in doubt, it is the conversation.

A background turn is also NON-INTERACTIVE: it can never page a person for a
red or DEFCON approval. `background_refusal_message` is the verdict its gate
returns instead of an approval card.

Read from the agent's own live maps (`_running_turns`, `_running_channels`,
both maintained in Agent.respond). Nothing here raises: it is polled.
"""
from __future__ import annotations

# channel id -> the name the person knows it by
BACKGROUND = {"steward": "Steward", "reflection": "Dreamer"}


def is_background_channel(channel) -> bool:
    """True only for a named silent rhythm (the Steward or the Dreamer turn) or
    a ticked practice (``practice:...``, harness/practices.py).

    An empty, unknown or non-string channel is NOT background: when in doubt a
    turn is the conversation."""
    return isinstance(channel, str) and (channel in BACKGROUND or channel.startswith("practice:"))


def background_name(channel) -> str:
    """The name a background turn is shown under: 'Steward', 'Dreamer'."""
    if channel in BACKGROUND:
        return BACKGROUND[channel]
    from .practices import shelf_name
    return shelf_name(channel)


def background_refusal_message(channel, tier, command) -> str:
    """The fail-closed verdict a silent rhythm gets instead of an approval card.

    A background turn is non-interactive: it cannot page a person for a red or
    DEFCON approval, so the gate refuses at once and tells the mind what to do."""
    return (f"[BLOCKED] Background turn ({channel}) is non-interactive — cannot "
            f"request {tier}-tier human approval. Skip this check or file a "
            f"palace note for the mind: {command}")

# foreground channel id -> the name the person knows it by
FOREGROUND = {
    "tower": "Tower",
    "edge": "Edge",
    "morning": "Morning",
    "goodnight": "Goodnight",
    "heartbeat": "Heartbeat",
    "wake": "Wake",
    "drone": "Drone",
    "dead_drop": "Dead drop",
    "github": "GitHub",
    "azure": "Azure DevOps",
}

# Discord reaches us as the bare channel name, a `discord:...` suffix, or a raw
# snowflake id. The id is an address, not a name: it is never shown to the person.
DISCORD = "Discord"


def _foreground_name(channel) -> str | None:
    """The name a running channel is shown under, or None for background/unknown.

    Background rhythms and a missing/empty channel say nothing about the
    conversation; a known foreground channel names it; every Discord shape
    collapses to one pill, so a raw snowflake id can never leak into the UI."""
    if not isinstance(channel, str) or not channel:
        return None
    if is_background_channel(channel):
        return None
    if channel in FOREGROUND:
        return FOREGROUND[channel]
    if channel == "discord" or channel.startswith("discord:") or channel.isdigit():
        return DISCORD
    return None


def active_channels(agent) -> list[str]:
    """The foreground channels holding the brain right now, by public name.

    Read from the same live maps as split(), with the same fail-closed guard:
    anything unexpected is an idle body, never a traceback. Names are
    deduplicated (two Discord turns are one Discord pill) and sorted."""
    try:
        running = getattr(agent, "_running_turns", None)
        if not isinstance(running, (set, frozenset, list, tuple, dict)):
            return []
        channels = getattr(agent, "_running_channels", None)
        if not isinstance(channels, dict):
            return []
        names = set()
        for turn_id in list(running):
            name = _foreground_name(channels.get(turn_id))
            if name is not None:
                names.add(name)
        return sorted(names)
    except Exception:
        return []


def split(agent) -> tuple[bool, list[dict]]:
    """(brain_busy, background) for the turns running right now."""
    try:
        running = getattr(agent, "_running_turns", None)
        if not isinstance(running, (set, frozenset, list, tuple, dict)):
            return bool(running), []
        channels = getattr(agent, "_running_channels", None)
        if not isinstance(channels, dict):
            channels = {}
        background = [{"channel": channels[t], "name": background_name(channels[t]), "turn_id": t}
                      for t in list(running) if is_background_channel(channels.get(t))]
        background.sort(key=lambda b: (b["name"], b["turn_id"]))
        return len(background) < len(running), background
    except Exception:
        return False, []


def busy_reason(agent) -> str:
    """Why a model switch must wait, in words that name what is running."""
    brain_busy, background = split(agent)
    if background and not brain_busy:
        name = background[0]["name"]
        return f"The {name} is at work. Wait for it to finish, or stop it, before changing models."
    return "A response is running. Finish or stop it before changing models."
