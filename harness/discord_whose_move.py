"""Track G4 Discord 4-surface whose-move formatter."""


def format_discord_whose_move(lease_snapshot: dict) -> dict:
    """
    Format Discord whose-move signals from a lease snapshot.

    Args:
        lease_snapshot: Snapshot from ActivityLeaseRegistry.snapshot() containing
            'busy' (bool), 'whose_move' (str), and optionally 'discord' (dict).

    Returns:
        Dict with 4 Discord surfaces:
        - reaction: '⏳' if busy else '✅'
        - typing: bool(busy)
        - typing_refresh_seconds: 8 if busy else 0
        - footer_chip: '⏳ Mind working' if busy else '🟢 Your move'
        - dm_status: 'Working on turn' if busy else 'Ready — your move'
        - whose_move: lease_snapshot.get('whose_move', 'user')
    """
    busy = lease_snapshot.get("busy", False)

    return {
        "reaction": "⏳" if busy else "✅",
        "typing": bool(busy),
        "typing_refresh_seconds": 8 if busy else 0,
        "footer_chip": "⏳ Mind working" if busy else "🟢 Your move",
        "dm_status": "Working on turn" if busy else "Ready — your move",
        "whose_move": lease_snapshot.get("whose_move", "user"),
    }