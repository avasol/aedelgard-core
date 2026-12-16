"""Palace overview polish: wings side by side across the opening view, small
wings in a gallery beneath, "wing_" captions without the doubled prefix."""
from __future__ import annotations

import math

from _palace import run, settle, state


def room(wing, name, n):
    return {"wing": wing, "room": name, "count": n, "halls": {"projects": n}}


def palace(rooms, wings):
    return {"total": sum(c for _, c in wings), "wings": [{"name": w, "count": c} for w, c in wings],
            "rooms": rooms, "halls": [{"name": "projects", "count": 1}], "kg": {"truncated": False, "triples": []}}


def test_large_wings_stand_side_by_side_as_the_palace_opens():
    api = {"/api/palace/map": palace([room("galadriel", "decision", 17795), room("agent", "decision", 13718)],
                                     [("galadriel", 17795), ("agent", 13718)])}

    def fn(page):
        settle(page)
        return state(page, "S.rooms.map(r => [r.wing, r.pos, r.r])")
    rooms, errors, _ = run(fn, api=api)
    assert errors == []
    (_, a, ra), (_, b, rb) = rooms
    d = [b[i] - a[i] for i in range(3)]
    # the opening camera looks along (sin .6, 0, cos .6): nothing between them lies in depth
    assert abs(d[0] * math.sin(0.6) + d[2] * math.cos(0.6)) < 1e-6
    assert math.hypot(*d) >= ra + rb


def test_small_wings_wait_beneath_and_wing_prefix_is_not_doubled():
    api = {"/api/palace/map": palace([room("agent", "decision", 5000), room("wing_agent", "decision", 3)],
                                     [("agent", 5000), ("wing_agent", 3)])}

    def fn(page):
        settle(page)
        out = state(page, "({rooms: S.rooms.map(r => [r.wing, r.pos[1], r.r])})")
        out["wings"] = page.locator(".pl-wing").all_inner_texts()
        out["titles"] = page.locator(".pl-room").evaluate_all("els => els.map(e => e.title)")
        return out
    out, errors, _ = run(fn, api=api)
    assert errors == []
    big, small = out["rooms"]
    assert small[1] + small[2] < big[1] - big[2]          # the whole small wing sits below the large one
    assert [w.lower() for w in out["wings"]] == ["wing · agent", "wing · agent diary"]
    assert any("agent › decision" in t for t in out["titles"])
    assert any("agent diary › decision" in t for t in out["titles"])
