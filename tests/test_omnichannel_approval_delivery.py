"""Acceptance tests for Gaps 2 & 3 core: delivery ledger & closed surface in harness/ui_approval.py."""
from __future__ import annotations

import asyncio

from harness import ui_approval


class _SlowChannel:
    name = "discord"

    def __init__(self):
        self.settled_surface = None
        self.started = asyncio.Event()

    def set_settled_surface(self, surface):
        self.settled_surface = surface

    async def ask_approval_outcome(self, command: str, tier: str) -> str:
        self.started.set()
        await asyncio.sleep(30)
        return "timed_out"


class _StubHub:
    def __init__(self, channels):
        self._channels = list(channels)

    def asking_channels(self):
        return list(self._channels)


def test_pending_tracks_delivered_surfaces_and_closed_records_winner_surface():
    async def _run():
        emitted = []

        async def emit(**kw):
            emitted.append(kw)

        ch = _SlowChannel()
        hub = _StubHub([ch])
        task = asyncio.create_task(
            ui_approval.ask_everywhere("git push --force", "red", emit=emit, hub=hub)
        )
        await asyncio.wait_for(ch.started.wait(), timeout=2.0)

        rows = ui_approval.pending()
        assert len(rows) == 1
        row = rows[0]
        aid = row["approval_id"]
        assert "delivered" in row
        assert row["delivered"].get("tower") == "sent"
        assert row["delivered"].get("edge") == "registered"
        assert row["delivered"].get("discord") == "sent"

        # mark_seen with surface updates delivered["edge"] to "seen"
        assert ui_approval.mark_seen(aid, surface="edge") is True
        rows2 = ui_approval.pending()
        assert rows2[0]["delivered"]["edge"] == "seen"

        # Resolve from edge
        assert ui_approval.resolve(aid, True, surface="edge") is True
        outcome = await asyncio.wait_for(task, timeout=2.0)
        assert outcome == "allowed"

        # Losing channel was told the winning surface
        assert ch.settled_surface == "edge"

        # Emitted approval_resolved carries surface
        resolved_evs = [e for e in emitted if e.get("type") == "approval_resolved"]
        assert resolved_evs and resolved_evs[-1].get("surface") == "edge"

        # closed() carries surface
        closed_map = {c["id"]: c for c in ui_approval.closed()}
        assert aid in closed_map
        assert closed_map[aid]["outcome"] == "approved"
        assert closed_map[aid]["surface"] == "edge"

    asyncio.run(_run())


def test_mark_seen_backward_compatible_without_surface():
    async def _run():
        task = asyncio.create_task(
            ui_approval.ask_everywhere("rm -rf /tmp/x", "red", emit=None, hub=None)
        )
        await asyncio.sleep(0.05)
        rows = ui_approval.pending()
        aid = rows[0]["approval_id"]
        assert rows[0]["delivered"].get("tower") == "registered"
        assert ui_approval.mark_seen(aid) is True
        assert ui_approval.resolve(aid, False, surface="tower") is True
        assert await asyncio.wait_for(task, timeout=2.0) == "denied"
        closed_map = {c["id"]: c for c in ui_approval.closed()}
        assert closed_map[aid]["surface"] == "tower"

    asyncio.run(_run())
