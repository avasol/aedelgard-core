"""Owner gate for the in-core Discord adapter (SPEC_guides §3.4).

A user is the owner if their id equals ``DISCORD_AUTHORIZED_USER_ID`` or if
``Owners(root).is_owner("aedelgard-discord", id)``. A DM from a non-owner is
passed to ``Owners.try_pair``; on success the user is the owner from then on,
otherwise the stranger is counted with ``note_stranger``.
"""

from harness.channel_owners import Owners

EXT = "aedelgard-discord"


def is_owner(root, uid, authorized_id) -> bool:
    """True when ``uid`` is the configured owner or a paired owner."""
    if authorized_id and int(uid) == int(authorized_id):
        return True
    return Owners(root).is_owner(EXT, str(uid))


def owner_id(root, authorized_id) -> int:
    """Resolve the owner's numeric id for outbound DMs.

    Returns ``int(authorized_id)`` when set, else the first paired owner whose
    sender id is numeric, else 0.
    """
    if authorized_id:
        return int(authorized_id)
    for entry in Owners(root).bound(EXT):
        sender = str(entry.get("sender", ""))
        if sender.isdigit():
            return int(sender)
    return 0


def handle_stranger(root, uid, text, conv=None, name=None) -> bool:
    """Try to pair a stranger with the pending code.

    Returns True when the code matched (the user is now an owner); otherwise
    counts the stranger and returns False.
    """
    owners = Owners(root)
    if owners.try_pair(EXT, str(uid), text, conv=conv, name=name):
        return True
    owners.note_stranger(EXT, str(uid))
    return False
