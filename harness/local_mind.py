"""Is this mind fully local? One honest answer for the Tower to show.

Fully local means the words of a conversation reach no one else's computer:
the brain is the local slot, it has no cloud fallback (fallback_ladder.derive
gives a local brain none), and the drone, if one is chosen, is local too.
Where a local endpoint lives is read from its address: this computer
(localhost), your network (a private address), or elsewhere (any other host,
for example a rented GPU box), which is not local.

Pure and never raises.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

THIS_COMPUTER = "this computer"
YOUR_NETWORK = "your network"


def place(base_url) -> str | None:
    """'this computer', 'your network', or None for anywhere else."""
    try:
        host = (urlsplit(str(base_url or "")).hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    if host == "localhost" or host.endswith(".localhost"):
        return THIS_COMPUTER
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return YOUR_NETWORK if host.endswith((".local", ".lan", ".home.arpa")) else None
    if ip.is_loopback:
        return THIS_COMPUTER
    if ip.is_private or ip.is_link_local:
        return YOUR_NETWORK
    return None


def verdict(brain_name, brain_base_url, drone=None) -> dict:
    """``{"fully_local", "brain", "drone", "leaves"}``.

    ``brain_name`` is the live provider's name ("fallback" for a ladder);
    ``drone`` is ``(source, base_url)`` or None when no drone is chosen.
    ``brain`` / ``drone`` say where each runs; ``leaves`` names, in words a
    person reads on their own, each part whose words leave your machines."""
    leaves = []
    brain = place(brain_base_url) if brain_name == "local" else None
    if brain is None:
        leaves.append(f"Brain: {brain_name or 'unknown'}")
    where_drone = None
    if drone:
        source, base = drone
        where_drone = place(base) if source == "local" else None
        if where_drone is None:
            leaves.append(f"Drone: {source}")
    return {"fully_local": not leaves, "brain": brain, "drone": where_drone,
            "leaves": leaves}
