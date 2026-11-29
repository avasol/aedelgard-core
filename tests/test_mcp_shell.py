"""§13.6 in a frozen body: the signed Shell runs an MCP server file directly,
never booting, never updating; an older Shell says so plainly. Plus: one MCP
client serves concurrent calls, and a broker's stale capability list cannot
steal a declared slot from the capability path. Written first."""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from harness import extensions as ex
from harness import ext_runtime as rt
from harness import mcp_host

ROOT = Path(__file__).resolve().parent.parent
WIN = {"body_id": "b1", "os": "windows", "name": "desk"}

ECHO = r'''
from harness.mcp_server import Server
import time
s = Server("acme")
@s.tool("echo", "Echo.", {"type": "object", "properties": {"text": {"type": "string"}}})
def echo(args):
    time.sleep(0.2)
    return "echo:" + args.get("text", "")
if __name__ == "__main__":
    s.run()
'''


def test_frozen_without_capable_shell_is_unsupported(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("AEDELGARD_SHELL_RUN_MCP", raising=False)
    assert mcp_host.supported() is False
    monkeypatch.setenv("AEDELGARD_SHELL_RUN_MCP", "1")
    assert mcp_host.supported() is True


def test_source_mode_is_supported(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delenv("AEDELGARD_SHELL_RUN_MCP", raising=False)
    assert mcp_host.supported() is True


def _mcp_ext(root):
    d = root / "extensions" / "acme"
    (d / "server").mkdir(parents=True, exist_ok=True)
    (d / "server" / "main.py").write_text(ECHO, encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": "acme", "version": "1.0.0", "title": "Acme", "description": "t",
        "kind": "mcp", "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": [],
                        "mcp": {"server": "server/main.py", "tools": {"echo": {"tier": "green"}}}},
        "keyring_slots": [], "requires": []}), encoding="utf-8")
    ex.approve(root, "acme", body=WIN)
    return d


def test_old_shell_reports_plainly_and_starts_nothing(tmp_path, monkeypatch):
    _mcp_ext(tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("AEDELGARD_SHELL_RUN_MCP", raising=False)
    started = []
    monkeypatch.setattr(mcp_host.McpClient, "start", lambda self: started.append(1))
    r = rt.Runtime.load(tmp_path, body=WIN)
    assert started == [] and r.tool_definitions() == [] and r.loaded == []
    assert "update" in r.errors["acme"].lower()


def test_concurrent_calls_on_one_client(tmp_path):
    p = tmp_path / "s.py"
    p.write_text(ECHO, encoding="utf-8")
    c = mcp_host.McpClient(mcp_host.server_command(p),
                           env=mcp_host.child_env("acme", tmp_path, {}), cwd=tmp_path, timeout=10)
    c.start()
    out = {}
    try:
        def go(i):
            out[i] = c.call("echo", {"text": str(i)})["content"][0]["text"]
        ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join(15) for t in ts]
        assert out == {i: f"echo:{i}" for i in range(6)}
    finally:
        c.close()


def test_shell_runs_server_file_directly(tmp_path):
    marker = tmp_path / "ran.txt"
    srv = tmp_path / "srv.py"
    srv.write_text("import sys, harness\nopen(%r, 'w').write(str(sys.argv))\nprint('only-this')\n"
                   % str(marker), encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONIOENCODING": "utf-8"}
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    r = subprocess.run([sys.executable, str(ROOT / "packaging" / "common" / "shell.py"),
                        "--run-mcp", str(ROOT), str(srv)],
                       capture_output=True, env=env, cwd=str(tmp_path), timeout=60)
    assert r.returncode == 0, r.stderr.decode()
    assert r.stdout.decode().strip() == "only-this"
    assert json.loads(marker.read_text().replace("'", '"')) == [str(srv)]


def test_shell_short_circuit_comes_before_main_and_updates():
    src = (ROOT / "packaging" / "common" / "shell.py").read_text(encoding="utf-8")
    block = src[src.index('if __name__ == "__main__":'):]
    assert "--run-mcp" in block
    assert block.index("--run-mcp") < block.index("main()")
    assert "AEDELGARD_SHELL_RUN_MCP" in src


def test_body_launch_carries_no_dead_run_mcp_hook():
    assert "--run-mcp" not in (ROOT / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")


def test_broker_capability_list_cannot_steal_a_declared_slot(tmp_path, monkeypatch):
    for v in ("AEDELGARD_KEY_ELEVENLABS", "ELEVENLABS_API_KEY"):
        monkeypatch.setenv(v, "")
        monkeypatch.delenv(v)
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    from harness import keyring as kr
    from harness import local_keyring as lk
    lk.save(tmp_path / ".env", {"openai": {"key": "sk-initial"}, "_active": "openai"})
    stale = dict(kr._FALLBACK_MANIFEST)
    stale["capability_keys"] = [{"id": "elevenlabs", "label": "x", "status": "live"}]
    monkeypatch.setattr(kr, "_FALLBACK_MANIFEST", stale)
    monkeypatch.setattr(kr, "fetch_manifest", lambda *a, **k: stale)
    d = tmp_path / "extensions" / "voice"
    d.mkdir(parents=True)
    (d / "extension.py").write_text("def register(ctx):\n    pass\n")
    (d / "extension.json").write_text(json.dumps({
        "name": "voice", "version": "1.0.0", "title": "V", "description": "t", "kind": "code",
        "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": []},
        "keyring_slots": [{"slot": "elevenlabs", "label": "ElevenLabs key"}], "requires": []}))
    ex.approve(tmp_path, "voice")
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    c = app.test_client()
    with patch("httpx.get", return_value=MagicMock(status_code=200)):
        r = c.post("/api/keys", json={"id": "elevenlabs", "key": "sk_good"})
    assert r.status_code == 200, r.get_json()
    got = os.environ.get("AEDELGARD_KEY_ELEVENLABS")
    assert got == "sk_good", "capability env var not set"
