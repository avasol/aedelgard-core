"""Acceptance tests for harness/pill_sync.py — cross-surface pill retirement registry."""
from __future__ import annotations

import threading

import pytest

from harness import pill_sync


@pytest.fixture(autouse=True)
def _clean_registry():
    pill_sync.reset()
    yield
    pill_sync.reset()


def test_register_and_active_group_lifecycle():
    assert pill_sync.active_group("tower") is None
    assert pill_sync.register_group([], channel="tower") == ""
    assert pill_sync.active_group("tower") is None

    gid = pill_sync.register_group(["Ship release", "Hold"], channel="tower")
    assert isinstance(gid, str) and len(gid) >= 8
    active = pill_sync.active_group("tower")
    assert active is not None
    assert active["id"] == gid
    assert active["options"] == ["Ship release", "Hold"]
    assert isinstance(active["created_at"], float)


def test_registering_new_group_supersedes_prior_unsettled_group():
    events = []
    pill_sync.on_settled(events.append)

    g1 = pill_sync.register_group(["Alpha", "Beta"], channel="tower")
    g2 = pill_sync.register_group(["Gamma", "Delta"], channel="tower")
    assert g1 != g2
    assert pill_sync.active_group("tower")["id"] == g2

    assert len(events) == 1
    assert events[0]["id"] == g1
    assert events[0]["channel"] == "tower"
    assert events[0]["outcome"] == "superseded"
    assert events[0]["choice"] is None


def test_first_tap_wins_and_duplicate_taps_are_rejected_idempotently():
    events = []
    pill_sync.on_settled(events.append)

    gid = pill_sync.register_group(["Approve", "Defer"], channel="tower")
    first = pill_sync.claim(gid, choice="Approve", surface="discord")
    assert first == {
        "accepted": True,
        "already_settled": False,
        "id": gid,
        "choice": "Approve",
        "surface": "discord",
        "outcome": "chosen",
    }
    assert pill_sync.active_group("tower") is None
    assert len(events) == 1
    assert events[0]["id"] == gid
    assert events[0]["choice"] == "Approve"
    assert events[0]["surface"] == "discord"
    assert events[0]["outcome"] == "chosen"

    # Second tap from another surface is rejected ($0.00 duplicate guard)
    second = pill_sync.claim(gid, choice="Defer", surface="tower")
    assert second == {
        "accepted": False,
        "already_settled": True,
        "id": gid,
        "choice": "Approve",
        "surface": "discord",
        "outcome": "chosen",
    }
    assert len(events) == 1


def test_claim_resolves_choice_from_index_and_handles_concurrent_racers():
    gid = pill_sync.register_group(["One", "Two", "Three"], channel="tower")
    winners = []
    barrier = threading.Barrier(6)

    def racer(idx: int, surf: str):
        barrier.wait()
        res = pill_sync.claim(gid, index=idx, surface=surf)
        if res["accepted"]:
            winners.append(res)

    threads = [
        threading.Thread(target=racer, args=(i % 3, surf))
        for i, surf in enumerate(("tower", "discord", "edge", "tower", "discord", "edge"))
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(winners) == 1
    assert winners[0]["choice"] in ("One", "Two", "Three")


def test_unknown_or_legacy_claim_is_accepted_for_restart_compatibility():
    legacy = pill_sync.claim("", choice="Continue", surface="discord")
    assert legacy["accepted"] is True
    assert legacy["already_settled"] is False
    assert legacy["outcome"] == "legacy"

    orphan = pill_sync.claim("postrestart99", choice="Retry", surface="discord")
    assert orphan["accepted"] is True
    assert orphan["already_settled"] is False
    assert orphan["outcome"] == "unknown"


def test_settle_for_freeform_retires_active_group_and_records_settled_view():
    events = []
    pill_sync.on_settled(events.append)

    gid = pill_sync.register_group(["Yes", "No"], channel="tower")
    closed = pill_sync.settle_for_freeform("tower", surface="edge")
    assert closed is not None
    assert closed["id"] == gid
    assert closed["outcome"] == "freeform"
    assert closed["choice"] is None
    assert closed["surface"] == "edge"
    assert pill_sync.active_group("tower") is None
    assert pill_sync.settle_for_freeform("tower", surface="edge") is None

    state = pill_sync.state_view("tower")
    assert state["active"] is None
    assert any(
        s["id"] == gid and s["outcome"] == "freeform" and s["surface"] == "edge"
        for s in state["settled"]
    )
    assert len(events) == 1


def test_listener_exception_never_breaks_claim_or_off_settled():
    seen = []

    def boom(_ev):
        raise RuntimeError("broken listener")

    def good(ev):
        seen.append(ev["id"])

    pill_sync.on_settled(boom)
    pill_sync.on_settled(good)
    gid = pill_sync.register_group(["Ok"], channel="tower")
    res = pill_sync.claim(gid, choice="Ok", surface="tower")
    assert res["accepted"] is True
    assert seen == [gid]

    pill_sync.off_settled(boom)
    pill_sync.off_settled(good)
    gid2 = pill_sync.register_group(["Next"], channel="tower")
    pill_sync.claim(gid2, choice="Next", surface="tower")
    assert seen == [gid]


def test_parse_custom_id_supports_legacy_and_grouped_buttons():
    assert pill_sync.parse_custom_id("pill:0") == (None, 0)
    assert pill_sync.parse_custom_id("pill:12") == (None, 12)
    assert pill_sync.parse_custom_id("pill:abc123def456:2") == ("abc123def456", 2)
    assert pill_sync.parse_custom_id("approve:1") is None
    assert pill_sync.parse_custom_id("") is None
