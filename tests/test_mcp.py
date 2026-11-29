"""§13.6 HANDS RUN APART — MCP extensions: a stdlib server helper, a stdlib
stdio client, and the runtime wiring. SPEC_extensions.md §13.6. Written first."""
import asyncio
import base64
import json
import os
import sys
import time
from pathlib import Path

import pytest

from harness import extensions as ex
from harness import ext_runtime as rt
from harness import mcp_host

WIN = {"body_id": "b1", "os": "windows", "name": "desk"}
REPO = Path(__file__).resolve().parents[1]

SERVER = r'''
import os, sys, time, base64
from harness.mcp_server import Server

s = Server("acme")

@s.tool("echo", "Echo text back.", {"type": "object", "properties": {"text": {"type": "string"}}})
def echo(args):
    return "echo:" + args.get("text", "")

@s.tool("env", "Report the environment.", {"type": "object", "properties": {}})
def env(args):
    keys = sorted(k for k in os.environ if k.startswith("AEDELGARD_") or k in ("SECRET_PARENT", "ELEVENLABS_API_KEY"))
    return {"keys": keys, "key": os.environ.get("AEDELGARD_KEY_ACME", ""), "cwd": os.getcwd(),
            "home": os.environ.get("HOME", "")}

@s.tool("boom", "Raise.", {"type": "object", "properties": {}})
def boom(args):
    raise ValueError("kaboom")

@s.tool("slow", "Sleep.", {"type": "object", "properties": {"s": {"type": "number"}}})
def slow(args):
    time.sleep(args.get("s", 5))
    return "late"

@s.tool("die", "Exit the process.", {"type": "object", "properties": {}})
def die(args):
    os._exit(3)

@s.tool("sound", "Return audio.", {"type": "object", "properties": {}})
def sound(args):
    return [{"type": "text", "text": "here it is"},
            {"type": "audio", "data": base64.b64encode(b"ID3fake").decode(), "mimeType": "audio/mpeg"}]

@s.tool("hidden", "Not declared in the manifest.", {"type": "object", "properties": {}})
def hidden(args):
    return "should never be offered"

if __name__ == "__main__":
    s.run()
'''


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in list(os.environ):
        if k.startswith("AEDELGARD_KEY_"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SECRET_PARENT", "parent-only")
    monkeypatch.setenv("AEDELGARD_KEY_ACME", "ac-1")
    monkeypatch.setenv("AEDELGARD_KEY_OTHER", "ot-1")


def _server_file(tmp_path):
    p = tmp_path / "srv.py"
    p.write_text(SERVER, encoding="utf-8")
    return p


def _client(tmp_path, granted=None, timeout=5.0):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    env = mcp_host.child_env("acme", data, granted if granted is not None else {"acme": "ac-1"})
    c = mcp_host.McpClient(mcp_host.server_command(_server_file(tmp_path)), env=env, cwd=data,
                           timeout=timeout)
    c.start()
    return c


# ── the environment the child gets ──────────────────────────────────────

def test_child_env_is_empty_but_for_the_allowed(tmp_path):
    env = mcp_host.child_env("acme", tmp_path, {"acme": "ac-1", "acme-voice2": "v2"})
    assert env["AEDELGARD_EXT_NAME"] == "acme"
    assert env["HOME"] == str(tmp_path)
    assert env["AEDELGARD_KEY_ACME"] == "ac-1" and env["AEDELGARD_KEY_ACME_VOICE2"] == "v2"
    assert "SECRET_PARENT" not in env and "AEDELGARD_KEY_OTHER" not in env
    allowed = {"PATH", "HOME", "AEDELGARD_EXT_NAME", "PYTHONPATH", "SYSTEMROOT", "PYTHONIOENCODING",
               "PYTHONUTF8"}
    assert all(k in allowed or k.startswith("AEDELGARD_KEY_") for k in env)


def test_server_command_in_source_mode(tmp_path):
    cmd = mcp_host.server_command(tmp_path / "s.py")
    assert cmd[0] == sys.executable and cmd[-1] == str(tmp_path / "s.py")


def test_server_command_when_frozen(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    cmd = mcp_host.server_command(tmp_path / "s.py")
    mind_root = str(Path(mcp_host.__file__).resolve().parents[1])
    assert cmd == [sys.executable, "--run-mcp", mind_root, str(tmp_path / "s.py")]


# ── the protocol, end to end over a real child process ──────────────────

def test_initialize_and_list(tmp_path):
    c = _client(tmp_path)
    try:
        assert c.server_info.get("name") == "acme"
        names = [t["name"] for t in c.list_tools()]
        assert {"echo", "env", "boom", "slow", "sound", "hidden"} <= set(names)
        echo = next(t for t in c.list_tools() if t["name"] == "echo")
        assert echo["inputSchema"]["properties"]["text"]["type"] == "string"
    finally:
        c.close()


def test_call_text(tmp_path):
    c = _client(tmp_path)
    try:
        r = c.call("echo", {"text": "hi"})
        assert r["isError"] is False and r["content"] == [{"type": "text", "text": "echo:hi"}]
    finally:
        c.close()


def test_child_sees_only_granted_keys(tmp_path):
    c = _client(tmp_path)
    try:
        r = c.call("env", {})
        info = json.loads(r["content"][0]["text"])
        assert info["key"] == "ac-1"
        assert "AEDELGARD_KEY_OTHER" not in info["keys"] and "SECRET_PARENT" not in info["keys"]
        assert Path(info["cwd"]).resolve() == (tmp_path / "data").resolve()
    finally:
        c.close()


def test_tool_error_is_an_error_result_not_a_crash(tmp_path):
    c = _client(tmp_path)
    try:
        r = c.call("boom", {})
        assert r["isError"] is True and "kaboom" in r["content"][0]["text"]
        assert c.call("echo", {"text": "still"})["content"][0]["text"] == "echo:still"
    finally:
        c.close()


def test_timeout(tmp_path):
    c = _client(tmp_path, timeout=1.0)
    try:
        with pytest.raises(mcp_host.McpError):
            c.call("slow", {"s": 5})
    finally:
        c.close()


def test_dead_server_raises(tmp_path):
    c = _client(tmp_path)
    try:
        with pytest.raises(mcp_host.McpError):
            c.call("die", {})
        assert not c.alive()
    finally:
        c.close()


# ── the runtime: an MCP extension ───────────────────────────────────────

def _mcp_ext(root, name="acme", tools=None, slots=None):
    d = root / "extensions" / name
    (d / "server").mkdir(parents=True, exist_ok=True)
    (d / "server" / "main.py").write_text(SERVER, encoding="utf-8")
    tools = tools if tools is not None else {"echo": {"tier": "green"}, "env": {}, "boom": {},
                                             "die": {}, "sound": {}}
    (d / "extension.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "title": "Acme", "description": "t",
        "kind": "mcp", "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": [],
                        "mcp": {"server": "server/main.py", "tools": tools}},
        "keyring_slots": slots if slots is not None else [{"slot": "acme", "label": "Acme key"}],
        "requires": []}), encoding="utf-8")
    return d


def _rec(root, name="acme"):
    return next(r for r in ex.discover(root, body=WIN) if r["name"] == name)


def test_mcp_extension_validates_and_needs_approval(tmp_path):
    _mcp_ext(tmp_path)
    assert _rec(tmp_path)["state"] == "awaiting_approval"
    ex.approve(tmp_path, "acme", body=WIN)
    assert _rec(tmp_path)["state"] == "enabled"


@pytest.mark.parametrize("bad", [
    {"server": "../outside.py", "tools": {"echo": {}}},
    {"server": "server/missing.py", "tools": {"echo": {}}},
    {"server": "server/main.py", "tools": {}},
    {"server": "server/main.py", "tools": {"echo": {"tier": "purple"}}},
    {"server": "server/main.py", "tools": {"bad name!": {}}},
    {"server": "server/main.py", "tools": {"echo": {"timeout": 0}}},
    {"server": "server/main.py", "tools": {"echo": {"timeout": 9999}}},
])
def test_bad_mcp_manifest_fails(tmp_path, bad):
    d = _mcp_ext(tmp_path)
    m = json.loads((d / "extension.json").read_text())
    m["contributes"]["mcp"] = bad
    (d / "extension.json").write_text(json.dumps(m))
    assert _rec(tmp_path)["state"] == "failed"


def test_mcp_extension_may_not_carry_extension_py(tmp_path):
    d = _mcp_ext(tmp_path)
    (d / "extension.py").write_text("def register(ctx): pass\n")
    assert _rec(tmp_path)["state"] == "failed"


def test_runtime_offers_only_declared_tools_namespaced(tmp_path):
    _mcp_ext(tmp_path)
    ex.approve(tmp_path, "acme", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        names = [d["name"] for d in r.tool_definitions()]
        assert sorted(names) == ["acme__boom", "acme__die", "acme__echo", "acme__env", "acme__sound"]
        assert r.tier("acme__echo") == "green" and r.tier("acme__env") == "yellow"
        assert r.owner("acme__echo") == "acme" and r.loaded == ["acme"]
        echo = next(d for d in r.tool_definitions() if d["name"] == "acme__echo")
        assert echo["input_schema"]["properties"]["text"]["type"] == "string"
        assert asyncio.run(r.call("acme__echo", {"text": "yo"})) == "echo:yo"
    finally:
        r.close()


def test_runtime_child_gets_only_granted_keys(tmp_path):
    _mcp_ext(tmp_path)
    ex.approve(tmp_path, "acme", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        info = json.loads(asyncio.run(r.call("acme__env", {})))
        assert info["key"] == "ac-1" and "AEDELGARD_KEY_OTHER" not in info["keys"]
        assert "SECRET_PARENT" not in info["keys"]
    finally:
        r.close()


def test_runtime_error_and_death_do_not_take_the_body_down(tmp_path):
    _mcp_ext(tmp_path)
    ex.approve(tmp_path, "acme", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        out = asyncio.run(r.call("acme__boom", {}))
        assert "kaboom" in out and "failed" in out
        out = asyncio.run(r.call("acme__die", {}))
        assert "failed" in out
        # restarted once: the next call works
        assert asyncio.run(r.call("acme__echo", {"text": "back"})) == "echo:back"
    finally:
        r.close()


def test_runtime_saves_audio_to_local_outbox(tmp_path):
    d = _mcp_ext(tmp_path)
    ex.approve(tmp_path, "acme", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        out = asyncio.run(r.call("acme__sound", {}))
        assert "here it is" in out and "outbox/" in out
        files = list((d / "local" / "outbox").glob("*.mp3"))
        assert len(files) == 1 and files[0].read_bytes() == b"ID3fake"
        assert not (d / "data" / "outbox").exists()
    finally:
        r.close()


def test_dormant_mcp_extension_starts_no_process(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_KEY_ACME")
    _mcp_ext(tmp_path)
    ex.approve(tmp_path, "acme", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        assert r.tool_definitions() == [] and r.dormant == {"acme": ["acme"]}
        assert r.mcp_clients() == {}
    finally:
        r.close()


def test_broken_server_is_contained(tmp_path):
    d = _mcp_ext(tmp_path)
    (d / "server" / "main.py").write_text("raise SystemExit(1)\n")
    ex.approve(tmp_path, "acme", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        assert r.tool_definitions() == [] and "acme" in r.errors and r.loaded == []
    finally:
        r.close()


def test_close_stops_children(tmp_path):
    _mcp_ext(tmp_path)
    ex.approve(tmp_path, "acme", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    clients = list(r.mcp_clients().values())
    assert clients and all(c.alive() for c in clients)
    r.close()
    assert not any(c.alive() for c in clients)
