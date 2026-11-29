"""THE COMMON TONGUE, CT2b-channels (SPEC_common_tongue.md 'Doors'): channel
extensions get the one registry in hello, run commands through it, and render
choices with ask_choice. No real service: the fixture channel. Written first."""
import asyncio
import io
import json
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import commands as cm
from harness import extensions as ex
from harness import ext_runtime as rt
from harness.channel_owners import InboundRouter, Owners
from harness.channels import ChannelHub

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "channel_echo.py"
WIN = {"body_id": "b1", "os": "windows", "name": "desk"}


def run(coro):
    return asyncio.run(coro)


async def wait_for(pred, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


@pytest.fixture(autouse=True)
def _no_factory():
    cm.set_context_factory(None)
    yield
    cm.set_context_factory(None)
    rt.attach(None, None, None)


# ── the context factory ────────────────────────────────────────────────────

def test_context_factory_is_per_conversation():
    assert cm.context_for("fx:dm") is None
    made = []
    cm.set_context_factory(lambda channel_id: made.append(channel_id) or SimpleNamespace(ch=channel_id))
    assert cm.context_for("fx:dm").ch == "fx:dm"
    assert made == ["fx:dm"]
    cm.set_context_factory(None)
    assert cm.context_for("fx:dm") is None


# ── the router: args, dict replies, choices ────────────────────────────────

class Rec:
    def __init__(self):
        self.sent, self.choices = [], []

    async def respond(self, content, channel_id):
        return "r"

    async def send(self, conv, text):
        self.sent.append((conv, text))

    async def ask_choice(self, conv, question, options):
        self.choices.append((conv, question, options))


def _router(tmp_path, cmd):
    o = Owners(tmp_path)
    o.bind("tg", "42")
    rec = Rec()
    r = InboundRouter("tg", o, respond=rec.respond, send=rec.send, command=cmd,
                      ask_choice=rec.ask_choice)
    return r, rec


def test_router_passes_args_and_sends_text_reply(tmp_path):
    seen = []

    async def cmd(name, conv, channel_id, args=""):
        seen.append((name, conv, channel_id, args))
        return {"kind": "text", "text": "switched"}
    r, rec = _router(tmp_path, cmd)
    run(r.on_command({"conv": "c", "sender": "42", "name": "model", "args": "berget k3"}))
    assert seen == [("model", "c", "tg:c", "berget k3")]
    assert rec.sent == [("c", "switched")]


def test_router_renders_choice_through_ask_choice(tmp_path):
    opts = [{"label": "berget (5 models)", "value": "model berget", "hint": ""}]

    async def cmd(name, conv, channel_id, args=""):
        return {"kind": "choice", "question": "Which provider?", "options": opts}
    r, rec = _router(tmp_path, cmd)
    run(r.on_command({"conv": "c", "sender": "42", "name": "model"}))
    assert rec.choices == [("c", "Which provider?", opts)]
    assert rec.sent == []


def test_router_legacy_string_reply_still_sends(tmp_path):
    async def cmd(name, conv, channel_id, args=""):
        return "Fresh start."
    r, rec = _router(tmp_path, cmd)
    run(r.on_command({"conv": "c", "sender": "42", "name": "new"}))
    assert rec.sent == [("c", "Fresh start.")]


def test_router_bad_or_oversized_args(tmp_path):
    seen = []

    async def cmd(name, conv, channel_id, args=""):
        seen.append(args)
        return {"kind": "text", "text": "ok"}
    r, rec = _router(tmp_path, cmd)
    run(r.on_command({"conv": "c", "sender": "42", "name": "status", "args": 7}))
    assert seen == [""]
    run(r.on_command({"conv": "c", "sender": "42", "name": "supreme", "args": "x" * 4001}))
    assert seen == [""]                                   # not run
    assert "too long" in rec.sent[-1][1].lower()


def test_router_strangers_still_never_reach_commands(tmp_path):
    seen = []

    async def cmd(name, conv, channel_id, args=""):
        seen.append(name)
        return "x"
    r, rec = _router(tmp_path, cmd)
    run(r.on_command({"conv": "c", "sender": "99", "name": "model", "args": "x"}))
    assert seen == [] and rec.sent == [] and rec.choices == []


# ── end to end through a real channel process ──────────────────────────────

def _ch_ext(root, name="fx"):
    d = root / "extensions" / name
    (d / "server").mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURE, d / "server" / "main.py")
    (d / "extension.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "title": "Fixture channel", "description": "t",
        "kind": "channel", "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": [],
                        "channel": {"server": "server/main.py"}},
        "keyring_slots": [{"slot": "fixture", "label": "Fixture token"}],
        "requires": []}), encoding="utf-8")
    return d


def seen(d):
    p = Path(d) / "data" / "seen.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


class Agent:
    model = "test-model"
    mind_name = "Sophia"

    async def respond(self, content, channel_id="default"):
        return "r"

    async def pop_and_archive_history(self, channel_id):
        return None


class FakeCtx:
    def __init__(self, channel_id):
        self.channel_id = channel_id

    def held_providers(self): return ["berget"]
    def catalogue(self): return [{"id": "berget:k3", "provider": "berget", "label": "K3",
                                  "tier": "flagship", "status": None}]
    def current_model(self): return ("anthropic", "x")
    def switch_model(self, p, m): return None
    def status_text(self): return f"STATUS for {self.channel_id}"


@pytest.fixture
def ext(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_KEY_FIXTURE", "fx-token")
    d = _ch_ext(tmp_path)
    ex.approve(tmp_path, "fx", body=WIN)
    Owners(tmp_path).bind("fx", "42", conv="dm")
    return d


def _drive(tmp_path, d, params, until):
    async def main():
        hub = ChannelHub()
        r = rt.Runtime.load(tmp_path, body=WIN)
        await r.start_channels(hub, Agent())
        try:
            assert await wait_for(lambda: r.channels()["fx"].connected())
            await r.channels()["fx"].notify("test_inject", {"method": "command", "params": params})
            assert await wait_for(lambda: until(seen(d)))
        finally:
            await r.stop_channels(hub)
            r.close()
    run(main())


def test_channel_command_runs_through_the_registry_with_its_own_conversation(tmp_path, ext):
    cm.set_context_factory(FakeCtx)
    _drive(tmp_path, ext, {"conv": "dm", "sender": "42", "name": "status"},
           lambda s: any(x["method"] == "deliver" and x["params"]["text"] == "STATUS for fx:dm" for x in s))


def test_channel_choice_arrives_as_ask_choice(tmp_path, ext):
    cm.set_context_factory(FakeCtx)
    _drive(tmp_path, ext, {"conv": "dm", "sender": "42", "name": "model"},
           lambda s: any(x["method"] == "ask_choice" for x in s))
    ask = [x for x in seen(ext) if x["method"] == "ask_choice"][0]["params"]
    assert ask["conv"] == "dm" and ask["question"] == "Which provider?"
    assert ask["options"][0]["value"] == "model berget"


def test_no_factory_answers_honestly_instead_of_crashing(tmp_path, ext):
    _drive(tmp_path, ext, {"conv": "dm", "sender": "42", "name": "model"},
           lambda s: any(x["method"] == "deliver" for x in s))
    text = [x for x in seen(ext) if x["method"] == "deliver"][0]["params"]["text"]
    assert text


# ── the Tower registers the factory, one ctx per conversation ──────────────

def test_tower_registers_a_factory_bound_to_the_conversation(monkeypatch, tmp_path):
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    catalogue = {"models": [{"id": "small-fixture", "provider": "local", "context_window": 32000}]}
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "local")
    from harness import local_keyring as lk
    lk.save(tmp_path / ".env", {"local": {"base_url": "http://localhost:11434/v1", "model": "small-fixture"},
                                "_active": "local"})
    cleared = []
    agent = SimpleNamespace(model="small-fixture", provider=SimpleNamespace(name="local"),
                            context_window=32000, history_token_budget=1000,
                            clear_history=lambda ch: cleared.append(ch))
    from tower.app import create_tower
    create_tower(agent=agent, scheduler=None)
    ctx = cm.context_for("fx:dm")
    assert ctx is not None
    ctx.new_conversation()
    assert cleared == ["fx:dm"]
    assert cm.run("model", "", ctx)["kind"] == "choice"
