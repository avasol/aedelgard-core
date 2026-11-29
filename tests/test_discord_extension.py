"""SPEC_channels.md C3a: Discord as a channel extension (aedelgard-discord).

Pure helper tests plus a process test that runs the real server file with an
empty environment and no network access to Discord: it must answer hello,
report an honest status, refuse delivery while disconnected and exit cleanly.
"""
from __future__ import annotations

import importlib.util
import json
import os
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

discord = pytest.importorskip("discord")
from discord.ext import commands as dcommands

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extensions_builtin" / "aedelgard-discord"
SERVER = EXT / "server" / "main.py"


def _load():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_main", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def m():
    return _load()


# ── the package ────────────────────────────────────────────────────────────


def test_manifest_is_a_valid_channel_extension(tmp_path):
    from harness import extensions as ex
    dest = tmp_path / "extensions" / "aedelgard-discord"
    shutil.copytree(EXT, dest)
    recs = [r for r in ex.discover(tmp_path) if r["name"] == "aedelgard-discord"]
    assert recs, "not discovered"
    assert not recs[0].get("error"), recs[0].get("error")
    man = json.loads((EXT / "extension.json").read_text())
    assert man["kind"] == "channel"
    assert [s["slot"] for s in man["keyring_slots"]] == ["discord"]


def test_importing_the_server_does_not_run_it(m):
    assert hasattr(m, "main")


def test_server_never_reads_the_core_env_token():
    src = SERVER.read_text(encoding="utf-8")
    assert "DISCORD_BOT_TOKEN" not in src
    assert "DISCORD_AUTHORIZED_USER_ID" not in src


def test_server_has_no_owner_logic():
    """Owners are the body's job (SPEC_channels §5): the channel forwards, the body decides."""
    src = SERVER.read_text(encoding="utf-8")
    assert "AUTHORIZED" not in src
    assert "owners.json" not in src


# ── pure helpers ───────────────────────────────────────────────────────────


def test_chunk_text_limits_and_roundtrip(m):
    text = ("line " * 50 + "\n") * 60
    chunks = m.chunk_text(text, 2000)
    assert all(0 < len(c) <= 2000 for c in chunks)
    assert "".join(chunks) == text
    assert m.chunk_text("", 2000) == []
    assert m.chunk_text("hi", 2000) == ["hi"]
    long_word = "x" * 4500
    assert "".join(m.chunk_text(long_word, 2000)) == long_word
    assert all(len(c) <= 2000 for c in m.chunk_text(long_word, 2000))


def test_strip_mention(m):
    assert m.strip_mention("<@123> hello", 123) == "hello"
    assert m.strip_mention("hey <@!123>  there", 123) == "hey there"
    assert m.strip_mention("<@999> hi", 123) == "<@999> hi"


def test_should_forward(m):
    assert m.should_forward(is_dm=True, mentioned=False, author_is_bot=False) is True
    assert m.should_forward(is_dm=False, mentioned=True, author_is_bot=False) is True
    assert m.should_forward(is_dm=False, mentioned=False, author_is_bot=False) is False
    assert m.should_forward(is_dm=True, mentioned=False, author_is_bot=True) is False


def test_split_choice_value(m):
    assert m.split_choice_value("model anthropic claude-x") == ("model", "anthropic claude-x")
    assert m.split_choice_value("status") == ("status", "")
    assert m.split_choice_value("") == ("", "")


def test_select_options(m):
    opts = [{"label": f"L{i}", "value": f"model p m{i}", "hint": "h" * 300} for i in range(40)]
    out = m.select_options(opts)
    assert len(out) == 25 and all(isinstance(o, discord.SelectOption) for o in out)
    assert len(out[0].description) <= 100
    assert m.select_options([{"label": "x"}, "junk", {"value": "v" * 101}]) == []


def test_commands_hash_is_stable_and_sensitive(m):
    a = [{"name": "new", "description": "Fresh.", "arg": "none"}]
    b = [{"name": "new", "description": "Fresh!", "arg": "none"}]
    assert m.commands_hash(a) == m.commands_hash(list(a))
    assert m.commands_hash(a) != m.commands_hash(b)
    assert len(m.commands_hash(a)) == 16


async def _noop(interaction, name, args):
    return None


def _bare_tree():
    return dcommands.Bot(command_prefix="!", intents=discord.Intents.none()).tree


def test_register_commands_from_hello(m):
    cmds = [
        {"name": "new", "description": "Start a fresh conversation.", "arg": "none"},
        {"name": "model", "description": "Choose the brain.", "arg": "choice"},
        {"name": "supreme", "description": "Plan a task.", "arg": "text"},
        {"name": "Bad Name", "description": "x", "arg": "none"},
        {"name": "nodesc", "description": "", "arg": "none"},
        "junk",
    ]
    tree = _bare_tree()
    names = m.register_commands(tree, cmds, _noop)
    assert names == ["new", "model", "supreme"]
    assert tree.get_command("new").parameters == []
    p = tree.get_command("model").parameters
    assert [x.name for x in p] == ["text"] and p[0].required is False


def test_register_commands_replaces_previous_set(m):
    tree = _bare_tree()
    m.register_commands(tree, [{"name": "new", "description": "a", "arg": "none"}], _noop)
    m.register_commands(tree, [{"name": "status", "description": "b", "arg": "none"}], _noop)
    assert [c.name for c in tree.get_commands()] == ["status"]


def test_outcome_text(m):
    assert "allowed" in m.outcome_text("allowed").lower()
    assert "denied" in m.outcome_text("denied").lower()
    assert "timed out" in m.outcome_text("timed_out").lower()
    assert "elsewhere" in m.outcome_text("answered_elsewhere").lower()
    assert m.outcome_text("weird")


def test_pending_interactions_take_once_and_expire(m):
    p = m.PendingInteractions(ttl=60)
    p.put("c1", "I1", now=0)
    assert p.take("c1", now=10) == "I1"
    assert p.take("c1", now=11) is None
    p.put("c2", "I2", now=0)
    assert p.take("c2", now=61) is None


# ── the process, with an empty environment ─────────────────────────────────


class _Proc:
    def __init__(self, tmp, token=None):
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp),
               "AEDELGARD_EXT_NAME": "aedelgard-discord", "PYTHONPATH": str(ROOT),
               "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        if token:
            env["AEDELGARD_KEY_DISCORD"] = token
        self.p = subprocess.Popen([sys.executable, str(SERVER)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env=env, cwd=str(tmp))
        self.buf = b""
        self.n = 0

    def send(self, method, params=None, req=True):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if req:
            self.n += 1
            msg["id"] = self.n
        self.p.stdin.write((json.dumps(msg) + "\n").encode())
        self.p.stdin.flush()
        return msg.get("id")

    def read_until(self, pred, timeout):
        end = time.time() + timeout
        seen = []
        while time.time() < end:
            r, _, _ = select.select([self.p.stdout], [], [], 0.2)
            if not r:
                continue
            line = self.p.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            seen.append(msg)
            if pred(msg):
                return msg, seen
        return None, seen

    def kill(self):
        if self.p.poll() is None:
            self.p.kill()


@pytest.mark.skipif(os.name == "nt", reason="select on pipes")
def test_process_without_token_is_honest_and_exits(tmp_path):
    pr = _Proc(tmp_path)
    try:
        hid = pr.send("hello", {"protocol": 1, "mind_name": "T", "commands": []})
        res, seen = pr.read_until(lambda x: x.get("id") == hid, 10)
        assert res is not None and "result" in res, seen
        st, seen2 = pr.read_until(lambda x: x.get("method") == "status", 10)
        st = st or next((x for x in seen if x.get("method") == "status"), None)
        assert st is not None, seen + seen2
        assert st["params"]["connected"] is False
        assert "token" in (st["params"].get("error") or "").lower()
        did = pr.send("deliver", {"conv": "1", "text": "hi"})
        res, _ = pr.read_until(lambda x: x.get("id") == did, 10)
        assert res["result"] == {"ok": False}
        pr.send("shutdown", req=False)
        assert pr.p.wait(timeout=10) == 0
    finally:
        pr.kill()


@pytest.mark.skipif(os.name == "nt", reason="select on pipes")
def test_process_with_bad_token_reports_error_and_lives(tmp_path):
    pr = _Proc(tmp_path, token="not-a-real-token")
    try:
        hid = pr.send("hello", {"protocol": 1, "mind_name": "T",
                                "commands": [{"name": "new", "description": "a", "arg": "none"}]})
        res, seen = pr.read_until(lambda x: x.get("id") == hid, 10)
        assert res is not None and "result" in res, seen
        st, seen2 = pr.read_until(
            lambda x: x.get("method") == "status" and x["params"].get("error"), 40)
        assert st is not None, seen + seen2
        assert st["params"]["connected"] is False
        assert pr.p.poll() is None, "the channel died instead of reporting"
        token_echo = json.dumps(seen + seen2)
        assert "not-a-real-token" not in token_echo, "token leaked onto the wire"
        pr.send("shutdown", req=False)
        assert pr.p.wait(timeout=15) == 0
    finally:
        pr.kill()


# ── the worker builds what on_ready needs (found in review: Client has no .tree) ──


class _Srv:
    def __init__(self):
        self.sent = []

    def notify(self, method, params=None):
        self.sent.append((method, params))


def test_worker_client_has_a_command_tree_before_login(m, monkeypatch):
    async def fail_start(self, token, **kw):
        raise discord.LoginFailure("nope")

    monkeypatch.setattr(discord.Client, "start", fail_start)
    srv = _Srv()
    w = m.DiscordWorker(srv, "tok")
    w._run()
    assert isinstance(getattr(w.client, "tree", None), discord.app_commands.CommandTree)
    st = [p for (meth, p) in srv.sent if meth == "status"]
    assert st and st[-1]["connected"] is False and "token" in st[-1]["error"].lower()
