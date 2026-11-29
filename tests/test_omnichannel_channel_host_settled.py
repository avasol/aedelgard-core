"""Acceptance tests for Gap 4: losing channel extensions receive winning surface on approval_closed."""
from __future__ import annotations

import asyncio

from harness.channel_host import ProcessChannel


class _FakeOwners:
    def conv_for(self, name):
        return "conv-123"


def test_cancelled_channel_sends_winning_surface_in_approval_closed():
    async def _run():
        ch = ProcessChannel.__new__(ProcessChannel)
        ch.name = "discord"
        ch.owners = _FakeOwners()
        ch._approvals = {}
        ch.approval_timeout = 30.0
        ch._settled_surface = None
        ch.connected = lambda: True

        sent = []

        async def _fake_notify(method, params):
            sent.append((method, params))

        ch.notify = _fake_notify

        task = asyncio.create_task(ch.ask_approval_outcome("git push --force", "red"))
        await asyncio.sleep(0.05)

        assert sent and sent[0][0] == "ask_approval"
        assert hasattr(ch, "set_settled_surface")
        ch.set_settled_surface("edge")
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        closed_msgs = [p for m, p in sent if m == "approval_closed"]
        assert len(closed_msgs) == 1
        assert closed_msgs[0]["outcome"] == "answered_elsewhere"
        assert closed_msgs[0].get("surface") == "edge"

    asyncio.run(_run())
