"""knock_policy.py - THE LEAST PRIVILEGE (KIN stage 3, 2026-09-30).

KIN LINK proves WHO knocks; this bounds WHAT a knock can do. A turn spawned by
/api/knock (channel 'knock-<visitor>') is READ-ONLY by construction: palace
reads, read_file / look on non-secret paths, and the plan checklist. Anything
that writes, executes or installs is withheld at the single execution
chokepoint in agent.py - not merely hidden from the tools array (that would
cost a prompt-cache miss on every knock and forbid nothing).

"Authentication without least privilege is a locked house with the toolbox
still inside." - Galadriel. A withheld request is not lost: the answering mind
names it in its reply, and the companion can run it in the live channel.
"""
from __future__ import annotations

from pathlib import PureWindowsPath, PurePosixPath

KNOCK_PREFIX = "knock-"

READ_TOOLS = frozenset({
    "palace_search", "palace_kg_query", "palace_kg_timeline", "palace_diary_read",
    "palace_taxonomy", "palace_wake_up", "read_file", "look", "plan",
})

_SECRET_NAMES = frozenset({"identity.key", "nonces.json", "peers.json",
                           ".local-keyring-secret", "local-keyring.enc"})


def is_knock_channel(channel_id) -> bool:
    return str(channel_id or "").startswith(KNOCK_PREFIX)


def is_secret_path(path: str) -> bool:
    """A file a visitor must never read: .env*, keyrings, the kin directory."""
    p = str(path or "")
    pure = PureWindowsPath(p) if ("\\" in p or ":" in p[:3]) else PurePosixPath(p)
    parts = [x.lower() for x in pure.parts]
    name = parts[-1] if parts else ""
    if name.startswith(".env") or name.endswith(".env") or name.startswith("keyring"):
        return True
    if name in _SECRET_NAMES:
        return True
    return any(a == "config" and b == "kin" for a, b in zip(parts, parts[1:]))


def withheld(channel_id, tool_name: str, tool_input) -> str | None:
    """None if the tool may run on this channel, else the refusal text."""
    if not is_knock_channel(channel_id):
        return None
    if tool_name not in READ_TOOLS:
        return (f"[WITHHELD] `{tool_name}` is not available on a knock turn "
                f"({channel_id}): knock turns are read-only by construction. "
                f"If the visitor's request needs it, say so in your reply - your "
                f"companion can run it in the live channel.")
    if tool_name in ("read_file", "look"):
        path = (tool_input or {}).get("path", "") if isinstance(tool_input, dict) else ""
        if is_secret_path(path):
            return (f"[WITHHELD] `{tool_name}` on a secret-bearing file is never "
                    f"available on a knock turn ({channel_id}).")
    return None
