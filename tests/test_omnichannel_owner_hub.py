"""Acceptance tests for unified owner Discord DM routing, 3-surface fan-out & turn mirroring."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from harness import channel_migration as cm
from harness import channel_models
from harness import journal_replay
from harness import pill_sync
from harness.channel_owners import InboundRouter, Owners
from harness.channels import ChannelHub
from harness.journal import ConversationJournal


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture(autouse=True)
def _reset_pills():
    pill_sync.reset()
    yield
    pill_sync.reset()


def test_owner_dm_unifies_to_tower_while_guild_and_other_extensions_stay_separate(tmp_path):
    owners = Owners(tmp_path)
    # Before binding a conv, bare Discord ids stay separate (guild / unbound conv)
    owners.bind(cm.DISCORD_EXT, "42")
    assert cm.is_owner_dm(cm.DISCORD_EXT, "999000", owners) is False
    assert cm.owner_journal_key(cm.DISCORD_EXT, "999000", owners) == "999000"

    # Once paired/bound with an owner DM conv, that DM (and dm:<sender>) maps to 'tower'
    owners.bind(cm.DISCORD_EXT, "42", conv="555111222")
    owners.set_default_place(cm.DISCORD_EXT, "555111222")
    assert cm.is_owner_dm(cm.DISCORD_EXT, "555111222", owners) is True
    assert cm.is_owner_dm(cm.DISCORD_EXT, "dm:42", owners) is True
    assert cm.owner_journal_key(cm.DISCORD_EXT, "555111222", owners) == "tower"
    assert cm.owner_journal_key(cm.DISCORD_EXT, "dm:42", owners) == "tower"

    # A separate Discord server channel still stays isolated from 'tower'
    assert cm.is_owner_dm(cm.DISCORD_EXT, "888777666", owners) is False
    assert cm.owner_journal_key(cm.DISCORD_EXT, "888777666", owners) == "888777666"

    # Non-Discord extensions keep their existing journal key
    owners.bind("fx", "42", conv="dm")
    assert cm.is_owner_dm("fx", "dm", owners) is False
    assert cm.owner_journal_key("fx", "dm", owners) == "fx:dm"

    aliases = cm.owner_channel_aliases(tmp_path)
    assert "tower" in aliases
    assert "555111222" in aliases
    assert "dm:42" in aliases


def test_inbound_owner_dm_routes_to_tower_syncs_pills_and_guards_duplicates(tmp_path):
    owners = Owners(tmp_path)
    owners.bind(cm.DISCORD_EXT, "42", conv="555111222")
    owners.set_default_place(cm.DISCORD_EXT, "555111222")

    respond_calls = []
    sent_calls = []
    owner_turns = []

    async def fake_respond(content, channel_id):
        respond_calls.append((content, channel_id))
        if content == "freeform reply":
            return "Understood, taking the manual path."
        return "Choose next step.\n\n[[options: Merge PR | Hold]]"

    async def fake_send(conv, text, attachments=None, reply_to=None, pill_group_id=None):
        sent_calls.append(
            {"conv": conv, "text": text, "reply_to": reply_to, "pill_group_id": pill_group_id}
        )

    def on_turn(**kw):
        owner_turns.append(kw)

    router = InboundRouter(
        cm.DISCORD_EXT,
        owners,
        respond=fake_respond,
        send=fake_send,
        on_owner_turn=on_turn,
    )

    _run(
        router.on_message(
            {"conv": "555111222", "sender": "42", "text": "status?", "message_id": "10"}
        )
    )
    assert respond_calls == [("status?", "tower")]
    assert len(sent_calls) == 1
    gid = sent_calls[0]["pill_group_id"]
    assert isinstance(gid, str) and len(gid) >= 8
    assert pill_sync.active_group("tower")["id"] == gid
    assert len(owner_turns) == 1
    assert owner_turns[0]["origin_surface"] == "discord"
    assert owner_turns[0]["pill_group_id"] == gid

    # Suppose the operator already tapped that pill on Tower first:
    claim_tower = pill_sync.claim(gid, choice="Merge PR", surface="tower")
    assert claim_tower["accepted"] is True

    # A racing duplicate tap arriving from Discord with the same pill_group_id is dropped ($0.00):
    _run(
        router.on_message(
            {
                "conv": "555111222",
                "sender": "42",
                "text": "Hold",
                "message_id": "11",
                "pill_group_id": gid,
            }
        )
    )
    assert len(respond_calls) == 1
    assert len(sent_calls) == 1

    # A fresh group followed by a freeform Discord message retires the active group:
    gid2 = pill_sync.register_group(["One", "Two"], channel="tower")
    _run(router.on_message({"conv": "555111222", "sender": "42", "text": "freeform reply"}))
    assert pill_sync.active_group("tower") is None
    settled = {s["id"]: s for s in pill_sync.settled_view("tower")}
    assert settled[gid2]["outcome"] == "freeform"
    assert settled[gid2]["surface"] == "discord"

    # And when a freeform answer leads to a NEW assistant question with options,
    # the old group still retires as freeform AND the new reply opens its own group:
    gid3 = pill_sync.register_group(["Alpha", "Beta"], channel="tower")
    _run(router.on_message({"conv": "555111222", "sender": "42", "text": "next question?"}))
    active_after = pill_sync.active_group("tower")
    assert active_after is not None and active_after["id"] != gid3
    assert sent_calls[-1]["pill_group_id"] == active_after["id"]
    settled2 = {s["id"]: s for s in pill_sync.settled_view("tower")}
    assert settled2[gid3]["outcome"] == "freeform"
    assert settled2[gid3]["surface"] == "discord"


def test_journal_replay_merges_legacy_owner_dm_rows_into_tower(tmp_path):
    mem_dir = tmp_path / "memory"
    journal_dir = mem_dir / "journal"
    journal_dir.mkdir(parents=True)
    owners = Owners(tmp_path)
    owners.bind(cm.DISCORD_EXT, "42", conv="555111222")

    journal = ConversationJournal(str(journal_dir))
    journal.append("user", "from tower", channel="tower")
    journal.append("assistant", "reply tower", channel="tower")
    journal.append("user", "from discord dm", channel="555111222")
    journal.append("assistant", "reply discord dm", channel="555111222")
    journal.append("user", "from guild channel", channel="999888777")

    class _FakeAgent:
        def __init__(self):
            self.journal = journal
            self.memory = SimpleNamespace(memory_dir=str(mem_dir))
            self.conversations = {}

        def _get_messages(self, ch):
            return self.conversations.setdefault(ch, [])

    agent = _FakeAgent()
    journal_replay.replay_journal(agent)

    assert [m["content"] for m in agent.conversations["tower"]] == [
        "from tower",
        "reply tower",
        "from discord dm",
        "reply discord dm",
    ]
    assert [m["content"] for m in agent.conversations["999888777"]] == ["from guild channel"]


def test_channel_models_preserves_discord_override_for_unified_owner_dm_turns(tmp_path):
    owners = Owners(tmp_path)
    owners.bind(cm.DISCORD_EXT, "42", conv="555111222")
    owners.set_default_place(cm.DISCORD_EXT, "555111222")

    agent = SimpleNamespace(
        channel_models={"aedelgard-discord": "fast-dm-model", "tower": "deep-tower-model"}
    )
    seen_models = []

    async def fake_respond(content, channel_id):
        seen_models.append((channel_id, channel_models.model_for(agent, channel_id)))
        return "ack"

    async def fake_send(conv, text, *a, **kw):
        pass

    router = InboundRouter(cm.DISCORD_EXT, owners, respond=fake_respond, send=fake_send)
    _run(router.on_message({"conv": "555111222", "sender": "42", "text": "ping"}))

    assert seen_models == [("tower", "fast-dm-model")]
    # Outside the Discord turn, 'tower' uses its own configured model
    assert channel_models.model_for(agent, "tower") == "deep-tower-model"


def test_hub_3_surface_fanout_and_interactive_mirroring(tmp_path):
    journal = ConversationJournal(str(tmp_path / "journal"))
    agent = SimpleNamespace(
        journal=journal,
        conversations={},
        live_channels=lambda: set(),
        _get_messages=lambda ch: agent.conversations.setdefault(ch, []),
    )

    class _FakeDiscord:
        name = "aedelgard-discord"
        reads_pending = False

        def __init__(self):
            self.is_conn = True
            self.deliveries = []
            self.closed_pills = []

        def connected(self):
            return self.is_conn

        async def deliver(self, text, pill_group_id=None):
            self.deliveries.append((text, pill_group_id))
            return True

        async def notify_pill_closed(self, payload):
            self.closed_pills.append(payload)

    class _FakeTurns:
        def __init__(self):
            self.count = 0
            self.unacked = []

        def begin(self):
            self.count += 1
            return self.count

        def end(self, tid):
            self.unacked.append(tid)

    class _FakeEdge:
        name = "edge"
        reads_pending = True

        def __init__(self):
            self.is_conn = True
            self.outbox = []
            self.state = SimpleNamespace(turns=_FakeTurns())

        def connected(self):
            return self.is_conn

        async def deliver(self, text):
            self.outbox.append(text)
            return True

    hub = ChannelHub(journal_getter=lambda: journal, agent_getter=lambda: agent)
    dc = _FakeDiscord()
    ed = _FakeEdge()
    hub.register(dc)
    hub.register(ed)
    hub.set_default("aedelgard-discord")

    # 1. Unsolicited wake broadcasts to Tower journal + Discord + connected Edge with one shared pill_group_id
    async def _scenario():
        receipt = await hub.deliver_receipt(
            "PR #49 checks passed.\n\n[[options: Merge now | Hold]]", event="github"
        )
        assert receipt["local_recorded"] is True
        assert receipt["external_target"] == "aedelgard-discord"
        assert receipt["external_delivered"] == ["aedelgard-discord", "edge"]
        assert receipt["external_status"] == "delivered"

        active = pill_sync.active_group("tower")
        assert active is not None
        gid = active["id"]
        assert len(dc.deliveries) == 1
        assert dc.deliveries[0][1] == gid
        assert len(ed.outbox) == 1
        assert "[[options: Merge now | Hold]]" in ed.outbox[0]

        # Claiming on Tower broadcasts pill_closed to Discord
        pill_sync.claim(gid, choice="Merge now", surface="tower")
        await asyncio.sleep(0.02)
        assert any(p["id"] == gid and p["surface"] == "tower" for p in dc.closed_pills)

        # 2. When Edge goes idle (connected() == False), fan-out skips Edge cleanly
        ed.is_conn = False
        r2 = await hub.deliver_receipt("Quiet check", event="heartbeat")
        assert r2["external_delivered"] == ["aedelgard-discord"]
        assert len(ed.outbox) == 1

        # 3. Interactive turn sent on Tower mirrors to Discord AND bumps Edge turns (not Edge outbox)
        ed.is_conn = True
        await hub.mirror_owner_turn(
            "Deploy it",
            "Deployed.\n\n[[options: Verify | Rollback]]",
            origin_surface="tower",
        )
        assert len(dc.deliveries) == 3
        mirrored_text, mirrored_gid = dc.deliveries[-1]
        assert "You (Tower):" in mirrored_text and "Deploy it" in mirrored_text
        assert "[[options: Verify | Rollback]]" in mirrored_text
        assert mirrored_gid == pill_sync.active_group("tower")["id"]
        assert ed.state.turns.unacked == [1]
        assert len(ed.outbox) == 1

        # 4. Interactive turn sent on Edge mirrors to Discord without re-bumping Edge turns
        await hub.mirror_owner_turn("Status", "All green.", origin_surface="edge")
        assert "You (Edge):" in dc.deliveries[-1][0]
        assert ed.state.turns.unacked == [1]

        # 5. Interactive turn sent on Discord bumps Edge turns without echoing back to Discord
        before_dc = len(dc.deliveries)
        hub.on_external_owner_turn(
            user_text="From DM",
            reply_text="Ack.",
            origin_surface="discord",
            pill_group_id="",
        )
        assert len(dc.deliveries) == before_dc
        assert ed.state.turns.unacked == [1, 2]

    _run(_scenario())
