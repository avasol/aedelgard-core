"""SPEC_channels.md C2 wiring — channel extensions in the manifest, the runtime,
the hub and the Tower.

- kind "channel" validates like MCP (own process, approval pinned to the hash);
  only a channel may declare a channel slot such as `discord`.
- a channel runs on exactly one body: its home ("<ext>/channel" in placement.json).
- reload never lets two processes of the same channel overlap (one token, one holder).
- the Tower pairs, unpairs and chooses the default place; pairing codes are shared
  between every Owners instance of the same mind.
"""
import asyncio
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from harness import capabilities as cap
from harness import ext_runtime as rt
from harness import extensions as ex
from harness.channel_owners import Owners
from harness.channels import ChannelHub

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "channel_echo.py"
WIN = {"body_id": "b1", "os": "windows", "name": "desk"}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in list(os.environ):
        if k.startswith("AEDELGARD_KEY_"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AEDELGARD_KEY_FIXTURE", "fx-token")
    yield
    rt.attach(None, None, None)


def _ch_ext(root, name="fx", slots=None, extra=None):
    d = root / "extensions" / name
    (d / "server").mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURE, d / "server" / "main.py")
    contributes = {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": [],
                   "channel": {"server": "server/main.py"}}
    contributes.update(extra or {})
    (d / "extension.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "title": "Fixture channel", "description": "t",
        "kind": "channel", "body_min": "0.0.0", "contributes": contributes,
        "keyring_slots": slots if slots is not None else [{"slot": "fixture", "label": "Fixture token"}],
        "requires": []}), encoding="utf-8")
    return d


def _rec(root, name="fx"):
    return next(r for r in ex.discover(root, body=WIN) if r["name"] == name)


def seen(d):
    p = Path(d) / "data" / "seen.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


async def wait_for(pred, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


class Agent:
    model = "test-model"
    mind_name = "Sophia"

    def __init__(self):
        self.calls = []

    async def respond(self, content, channel_id="default"):
        self.calls.append((content, channel_id))
        return "ok"

    async def pop_and_archive_history(self, channel_id="default"):
        return 0


# ── manifest ────────────────────────────────────────────────────────────────

def test_channel_extension_validates_and_needs_approval(tmp_path):
    _ch_ext(tmp_path)
    assert _rec(tmp_path)["state"] == "awaiting_approval"
    ex.approve(tmp_path, "fx", body=WIN)
    assert _rec(tmp_path)["state"] == "enabled"
    assert _rec(tmp_path)["kind"] == "channel"


@pytest.mark.parametrize("extra", [
    {"channel": {"server": "../outside.py"}},
    {"channel": {"server": "server/missing.py"}},
    {"channel": None},
    {"mcp": {"server": "server/main.py", "tools": {"x": {}}}},
    {"tools": ["x"]},
])
def test_bad_channel_manifest_fails(tmp_path, extra):
    _ch_ext(tmp_path, extra=extra)
    assert _rec(tmp_path)["state"] == "failed"


def test_channel_may_not_carry_extension_py(tmp_path):
    d = _ch_ext(tmp_path)
    (d / "extension.py").write_text("def register(ctx): pass\n")
    assert _rec(tmp_path)["state"] == "failed"


def test_only_a_channel_may_declare_the_discord_slot(tmp_path):
    assert cap.is_reserved("discord")                      # still reserved in general
    assert "reserved" in cap.validate_slots([{"slot": "discord", "label": "L"}])
    assert cap.validate_slots([{"slot": "discord", "label": "L"}], kind="channel") is None
    assert "reserved" in cap.validate_slots([{"slot": "anthropic", "label": "L"}], kind="channel")
    assert "reserved" in cap.validate_slots([{"slot": "aedk", "label": "L"}], kind="channel")
    _ch_ext(tmp_path, slots=[{"slot": "discord", "label": "Discord bot token"}])
    assert _rec(tmp_path)["state"] == "awaiting_approval"


# ── home: one body runs it ──────────────────────────────────────────────────

def test_runtime_claims_home_and_prepares_the_channel(tmp_path):
    _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        assert list(r.channel_specs) == ["fx"]
        assert ex.channel_home(tmp_path, "fx") == "b1"
        assert ex.placement(tmp_path)["fx/channel"] == "b1"
        assert "fx" in r.loaded
    finally:
        r.close()


def test_channel_homed_elsewhere_does_not_run_here(tmp_path):
    _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)
    other = {"body_id": "b2", "os": "windows", "name": "laptop"}
    ex.claim_channel_home(tmp_path, "fx", body=other)
    ex.claim_channel_home(tmp_path, "fx", body=WIN)        # claim never steals
    assert ex.channel_home(tmp_path, "fx") == "b2"
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        assert r.channel_specs == {}
        assert r.elsewhere == {"fx": "b2"}
    finally:
        r.close()
    ex.set_channel_home(tmp_path, "fx", body=WIN)           # explicit move does
    assert ex.channel_home(tmp_path, "fx") == "b1"


def test_channel_without_its_key_is_dormant(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_KEY_FIXTURE")
    _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        assert "fx" in r.dormant
        assert r.channel_specs == {}
    finally:
        r.close()


# ── start, stop, reload ─────────────────────────────────────────────────────

def test_start_and_stop_channels_through_the_hub(tmp_path):
    d = _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)

    async def main():
        hub = ChannelHub()
        r = rt.Runtime.load(tmp_path, body=WIN)
        await r.start_channels(hub, Agent())
        assert hub.names() == ["fx"]
        assert await wait_for(lambda: r.channels()["fx"].connected())
        hello = [s for s in seen(d) if s["method"] == "hello"][0]["params"]
        assert hello["mind_name"] == "Sophia"
        from harness import commands as cm
        assert hello["commands"] == cm.describe(cm.registry())     # THE COMMON TONGUE
        await r.stop_channels(hub)
        assert hub.names() == []
        assert await wait_for(lambda: any(s["method"] == "bye" for s in seen(d)))
    run(main())


def test_the_channel_child_holds_only_its_key(tmp_path, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "must-not-leak")
    _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)

    async def main():
        hub = ChannelHub()
        r = rt.Runtime.load(tmp_path, body=WIN)
        await r.start_channels(hub, Agent())
        try:
            res = await r.channels()["fx"].request("test_env", {})
        finally:
            await r.stop_channels(hub)
        return res
    res = run(main())
    assert res["key"] == "fx-token"
    assert "DISCORD_BOT_TOKEN" not in res["keys"]


def test_owner_message_flows_to_the_agent(tmp_path):
    d = _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)
    Owners(tmp_path).bind("fx", "42", conv="dm")
    agent = Agent()

    async def main():
        hub = ChannelHub()
        r = rt.Runtime.load(tmp_path, body=WIN)
        await r.start_channels(hub, agent)
        try:
            await r.channels()["fx"].notify("test_inject", {"method": "message", "params": {
                "conv": "dm", "sender": "42", "text": "hi"}})
            assert await wait_for(lambda: agent.calls)
        finally:
            await r.stop_channels(hub)
    run(main())
    assert agent.calls == [("hi", "fx:dm")]


def test_hub_default_follows_the_default_place(tmp_path):
    _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)
    o = Owners(tmp_path)
    o.bind("fx", "42", conv="dm")
    o.set_default_place("fx", "dm")

    async def main():
        hub = ChannelHub()
        r = rt.Runtime.load(tmp_path, body=WIN)
        await r.start_channels(hub, Agent())
        try:
            assert hub._default == "fx"
        finally:
            await r.stop_channels(hub)
    run(main())


def test_reload_never_overlaps_two_processes_of_one_channel(tmp_path):
    d = _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)

    async def main():
        loop = asyncio.get_running_loop()
        hub = ChannelHub()
        rt.attach(loop, hub, Agent())
        await loop.run_in_executor(None, lambda: rt.reload(tmp_path, body=WIN))
        assert await wait_for(lambda: len([s for s in seen(d) if s["method"] == "hello"]) == 1)
        await loop.run_in_executor(None, lambda: rt.reload(tmp_path, body=WIN))
        assert await wait_for(lambda: len([s for s in seen(d) if s["method"] == "hello"]) == 2)
        cur = rt.current()
        await cur.stop_channels(hub)
        rt.attach(None, None, None)
    run(main())
    events = seen(d)
    hellos = [s["params"] for s in events if s["method"] == "hello"]
    byes = [s["params"] for s in events if s["method"] == "bye"]
    first_bye = [b for b in byes if b["pid"] == hellos[0]["pid"]]
    assert first_bye, "the first process was never asked to shut down"
    assert first_bye[0]["t"] <= hellos[1]["t"], "two holders of one token overlapped"
    assert hellos[0]["pid"] != hellos[1]["pid"]


def test_scheduler_attaches_the_runtime_to_its_loop():
    src = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")
    assert "ext_runtime.attach(" in src


# ── pairing codes are shared within a mind ──────────────────────────────────

def test_pairing_code_is_shared_between_owners_instances(tmp_path):
    code = Owners(tmp_path).start_pairing("fx")
    assert Owners(tmp_path).try_pair("fx", "42", code, conv="dm") is True
    Owners(tmp_path).note_stranger("fx", "9")
    assert Owners(tmp_path).strangers("fx")["count"] == 1


# ── the Tower ───────────────────────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    from tower.app import create_tower
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx")
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def test_tower_lists_channels(client):
    c, root = client
    Owners(root).bind("fx", "42", name="T", conv="dm")
    data = c.get("/api/channels").get_json()
    fx = next(ch for ch in data["channels"] if ch["name"] == "fx")
    assert fx["owners"] == [{"sender": "42", "name": "T"}]
    assert fx["strangers"]["count"] == 0
    assert "state" in fx and "home" in fx
    assert "default_place" in data


def test_tower_pairs_and_the_code_works_for_the_channel(client):
    c, root = client
    res = c.post("/api/channels/fx/pair")
    assert res.status_code == 200
    body = res.get_json()
    assert len(body["code"].split()) == 3 and body["expires_in"] == 600
    assert Owners(root).try_pair("fx", "42", body["code"], conv="dm") is True
    assert c.post("/api/channels/nope/pair").status_code == 404


def test_tower_unpairs_and_sets_default(client):
    c, root = client
    o = Owners(root)
    o.bind("fx", "42", conv="dm")
    assert c.post("/api/channels/fx/default").status_code == 200
    assert Owners(root).default_place() == {"ext": "fx", "conv": "dm"}
    assert c.post("/api/channels/fx/unpair", json={"sender": "42"}).status_code == 200
    assert Owners(root).is_owner("fx", "42") is False
    assert c.post("/api/channels/fx/default").status_code == 400   # nobody to reach


def test_tower_channel_routes_refuse_cross_site(client):
    c, _ = client
    res = c.post("/api/channels/fx/pair", headers={"Sec-Fetch-Site": "cross-site"})
    assert res.status_code == 403


# ── review guards (C2 follow-up) ────────────────────────────────────────────

def test_start_channels_twice_starts_one_process(tmp_path):
    d = _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)

    async def main():
        hub = ChannelHub()
        r = rt.Runtime.load(tmp_path, body=WIN)
        await r.start_channels(hub, Agent())
        await r.start_channels(hub, Agent())
        await asyncio.sleep(0.3)
        n = len([s for s in seen(d) if s["method"] == "hello"])
        await r.stop_channels(hub)
        return n
    assert run(main()) == 1


def test_a_closed_runtime_never_starts_channels(tmp_path):
    d = _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)

    async def main():
        hub = ChannelHub()
        r = rt.Runtime.load(tmp_path, body=WIN)
        r.close()                      # superseded before its start ran
        await r.start_channels(hub, Agent())
        await asyncio.sleep(0.3)
        return hub.names()
    assert run(main()) == []
    assert not [s for s in seen(d) if s["method"] == "hello"]


def test_tower_channels_without_a_runtime(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(rt, "_current", None)
    assert c.get("/api/channels").status_code == 200
