"""Corridors meet tunnels: "this chapter, plus related rooms in other wings".

Two ideas, two owners:

* Tunnels are MemPalace's (Milla Jovovich, Ben Sigman and the MemPalace
  contributors): a room whose name appears in more than one wing is the same
  idea met in two domains, and explicit tunnels link two places by hand. They
  are computed by upstream's public ``mempalace.palace_graph`` API
  (``build_graph``, ``follow_tunnels``); nothing here re-implements them.
* Corridors are Aedelgard's (harness/compass.py): the heading the mind chose,
  stamped on every drawer filed while it was open.

``palace_search(corridor=..., follow_tunnels=true)`` first recalls the corridor
as always, then looks up which of the corridor's rooms are tunnels, and recalls
the best few drawers from the same room in the other wings. Those come in a
separate, labelled section: the corridor's own results are never reordered.
Read-only: following a tunnel here is not recorded as a traversal.
"""
from __future__ import annotations

import logging

log = logging.getLogger("aedelgard.palace.tunnels")

MAX_PLACES = 5     # other (wing, room) places visited per search
PER_PLACE = 2      # drawers taken from each


def related_places(palace_path: str, places: list[tuple[str, str]],
                   max_places: int = MAX_PLACES) -> list[dict]:
    """(wing, room) places reachable by a tunnel from *places*, nearest first:
    the same room in another wing (passive tunnel), then explicit tunnels."""
    from mempalace.config import MempalaceConfig
    from mempalace.palace_graph import build_graph, follow_tunnels, invalidate_graph_cache

    from . import palace_io

    cfg = MempalaceConfig(palace_path=str(palace_path))
    seen = set(places)
    out: list[dict] = []
    # Upstream palace_graph reads chroma.sqlite3 with plain sqlite3, so every
    # call below must hold palace_io.LOCK (see harness/palace_io.py).
    with palace_io.LOCK:
        invalidate_graph_cache()  # its cache ignores which palace was asked for
        nodes, _ = build_graph(config=cfg)
        for wing, room in places:
            for other in sorted((nodes.get(room) or {}).get("wings") or ()):
                if (other, room) not in seen:
                    seen.add((other, room))
                    out.append({"wing": other, "room": room, "via": room, "kind": "shared room"})
            for c in follow_tunnels(wing, room, config=cfg, record=False):
                place = (c.get("connected_wing"), c.get("connected_room"))
                if all(place) and place not in seen:
                    seen.add(place)
                    out.append({"wing": place[0], "room": place[1], "via": c.get("label") or room,
                                "kind": "explicit tunnel"})
    return out[:max_places]


def tunnel_lines(palace_path: str, drawers: list[dict], recall) -> list[str]:
    """The labelled "through tunnels" section for a corridor search.

    *recall(wing, room)* returns ranked drawer dicts for one place (the caller
    passes its own scoped search, so health checks and the lifecycle filter
    are the same as for the corridor itself). Never raises: a tunnel lookup
    must not cost the corridor recall it extends.
    """
    places = []
    for d in drawers:
        p = (d.get("wing"), d.get("room"))
        if all(p) and p not in places:
            places.append(p)
    try:
        targets = related_places(palace_path, places)
    except Exception as e:
        log.warning("tunnel lookup skipped: %s: %s", type(e).__name__, e)
        return []
    have = {d.get("id") for d in drawers}
    lines: list[str] = []
    for t in targets:
        try:
            found = [d for d in recall(t["wing"], t["room"]) if d.get("id") not in have][:PER_PLACE]
        except Exception as e:
            log.warning("tunnel recall in %s/%s skipped: %s", t["wing"], t["room"], e)
            continue
        for d in found:
            have.add(d.get("id"))
            head = f"### ↔ {t['wing']} / {t['room']}  (tunnel: {t['via']}, {t['kind']})"
            if isinstance(d.get("distance"), (int, float)):
                head += f"  _(d={d['distance']:.3f})_"
            lines += [head, (d.get("content") or d.get("text") or "").strip(), ""]
    if lines:
        lines = ["**Through tunnels** (MemPalace): the same rooms in other wings.", ""] + lines
    return lines
