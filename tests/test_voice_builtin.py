"""§13.8 VOICE, THE FIRST CAPABILITY — a first-party MCP extension that ships
inside the body, arrives approved, sleeps until an ElevenLabs key is attached,
and plays its audio in the chat. Written first."""
import asyncio
import json
import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from harness import extensions as ex
from harness import ext_runtime as rt

ROOT = Path(__file__).resolve().parent.parent
BUILTIN = ROOT / "extensions_builtin" / "aedelgard-voice"
WIN = {"body_id": "b1", "os": "windows", "name": "desk"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for v in ("AEDELGARD_KEY_ELEVENLABS", "ELEVENLABS_API_KEY"):
        monkeypatch.setenv(v, "")
        monkeypatch.delenv(v)
    monkeypatch.delenv("AEDELGARD_SHELL_RUN_MCP", raising=False)


# ── a fake ElevenLabs on localhost ──────────────────────────────────────

class _Fake(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def _auth(self):
        return self.headers.get("xi-api-key") == "sk_test"

    def do_GET(self):
        _Fake.seen.append(("GET", self.path, self.headers.get("xi-api-key")))
        if not self._auth():
            self.send_response(401); self.end_headers(); return
        if self.path.startswith("/v1/voices"):
            body = json.dumps({"voices": [{"voice_id": "v-first", "name": "First"},
                                          {"voice_id": "v-second", "name": "Second"}]}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.end_headers(); self.wfile.write(body); return
        self.send_response(404); self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(n) or b"{}")
        _Fake.seen.append(("POST", self.path, self.headers.get("xi-api-key"), payload))
        if not self._auth():
            self.send_response(401); self.end_headers(); return
        if self.path.startswith("/v1/text-to-speech/"):
            self.send_response(200); self.send_header("Content-Type", "audio/mpeg")
            self.end_headers(); self.wfile.write(b"ID3-fake-mp3"); return
        self.send_response(404); self.end_headers()


@pytest.fixture
def fake_api():
    _Fake.seen = []
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


# ── the package ─────────────────────────────────────────────────────────

def test_builtin_package_is_a_valid_mcp_extension(tmp_path):
    shutil.copytree(BUILTIN, tmp_path / "extensions" / "aedelgard-voice")
    rec = next(r for r in ex.discover(tmp_path, body=WIN) if r["name"] == "aedelgard-voice")
    assert rec["state"] == "awaiting_approval", rec.get("error")
    assert rec["kind"] == "mcp"
    assert rec["keyring_slots"][0]["slot"] == "elevenlabs"
    assert rec["keyring_slots"][0]["get_url"].startswith("https://elevenlabs.io/")
    assert "speaking" in rec["skills"]
    assert not (BUILTIN / "extension.py").exists()


# ── seeding: preinstalled, approved, never clobbering the user's copy ───

def test_seed_installs_and_approves(tmp_path):
    ex.seed_builtin(tmp_path, body=WIN)
    rec = next(r for r in ex.discover(tmp_path, body=WIN) if r["name"] == "aedelgard-voice")
    assert rec["state"] == "enabled"
    assert rec["dormant"] == ["elevenlabs"]


def test_seed_is_idempotent(tmp_path):
    ex.seed_builtin(tmp_path, body=WIN)
    h1 = ex.extension_hash(tmp_path / "extensions" / "aedelgard-voice")
    ex.seed_builtin(tmp_path, body=WIN)
    assert ex.extension_hash(tmp_path / "extensions" / "aedelgard-voice") == h1


def test_seed_never_overwrites_a_changed_copy(tmp_path):
    ex.seed_builtin(tmp_path, body=WIN)
    skill = tmp_path / "extensions" / "aedelgard-voice" / "skills" / "speaking.md"
    skill.write_text("my own words\n", encoding="utf-8")
    ex.seed_builtin(tmp_path, body=WIN)
    assert skill.read_text(encoding="utf-8") == "my own words\n"


def test_seed_respects_a_disable(tmp_path):
    ex.seed_builtin(tmp_path, body=WIN)
    ex.disable(tmp_path, "aedelgard-voice", body=WIN)
    ex.seed_builtin(tmp_path, body=WIN)
    rec = next(r for r in ex.discover(tmp_path, body=WIN) if r["name"] == "aedelgard-voice")
    assert rec["state"] == "disabled"


def test_seed_respects_a_removal(tmp_path):
    ex.seed_builtin(tmp_path, body=WIN)
    shutil.rmtree(tmp_path / "extensions" / "aedelgard-voice")
    ex.forget_builtin(tmp_path, "aedelgard-voice")
    ex.seed_builtin(tmp_path, body=WIN)
    assert not (tmp_path / "extensions" / "aedelgard-voice").exists()


def test_seed_upgrades_an_unchanged_older_copy(tmp_path):
    ex.seed_builtin(tmp_path, body=WIN)
    dest = tmp_path / "extensions" / "aedelgard-voice"
    # simulate an older shipped version that the user never touched
    m = json.loads((dest / "extension.json").read_text())
    m["version"] = "0.9.0"
    (dest / "extension.json").write_text(json.dumps(m))
    ex.approve(tmp_path, "aedelgard-voice", body=WIN)
    ex.mark_builtin_seeded(tmp_path, "aedelgard-voice", ex.extension_hash(dest))
    ex.seed_builtin(tmp_path, body=WIN)
    assert json.loads((dest / "extension.json").read_text())["version"] == "1.0.0"
    rec = next(r for r in ex.discover(tmp_path, body=WIN) if r["name"] == "aedelgard-voice")
    assert rec["state"] == "enabled"


# ── the server, through the real runtime, against a fake ElevenLabs ─────

def _ready(tmp_path, fake_api, monkeypatch, voice=None):
    ex.seed_builtin(tmp_path, body=WIN)
    data = tmp_path / "extensions" / "aedelgard-voice" / "data"
    data.mkdir(exist_ok=True)
    settings = {"api_base": fake_api}
    if voice:
        settings["voice_id"] = voice
    (data / "settings.json").write_text(json.dumps(settings))
    monkeypatch.setenv("AEDELGARD_KEY_ELEVENLABS", "sk_test")
    return rt.Runtime.load(tmp_path, body=WIN)


def test_speak_plays_audio(tmp_path, fake_api, monkeypatch):
    r = _ready(tmp_path, fake_api, monkeypatch, voice="v-second")
    try:
        assert {"aedelgard-voice__speak", "aedelgard-voice__list_voices",
                "aedelgard-voice__set_voice"} <= {d["name"] for d in r.tool_definitions()}
        out = asyncio.run(r.call("aedelgard-voice__speak", {"text": "Hello there."}))
        assert "[audio saved: outbox/" in out
        posts = [s for s in _Fake.seen if s[0] == "POST"]
        assert posts[-1][1].startswith("/v1/text-to-speech/v-second")
        assert posts[-1][2] == "sk_test" and posts[-1][3]["text"] == "Hello there."
        files = list((tmp_path / "extensions" / "aedelgard-voice" / "local" / "outbox").glob("*.mp3"))
        assert len(files) == 1 and files[0].read_bytes() == b"ID3-fake-mp3"
    finally:
        r.close()


def test_default_voice_is_the_first_on_the_account(tmp_path, fake_api, monkeypatch):
    r = _ready(tmp_path, fake_api, monkeypatch)
    try:
        asyncio.run(r.call("aedelgard-voice__speak", {"text": "Hi."}))
        posts = [s for s in _Fake.seen if s[0] == "POST"]
        assert posts[-1][1].startswith("/v1/text-to-speech/v-first")
    finally:
        r.close()


def test_list_and_set_voice(tmp_path, fake_api, monkeypatch):
    r = _ready(tmp_path, fake_api, monkeypatch)
    try:
        out = asyncio.run(r.call("aedelgard-voice__list_voices", {}))
        assert "v-first" in out and "Second" in out
        out = asyncio.run(r.call("aedelgard-voice__set_voice", {"voice_id": "v-second"}))
        assert "v-second" in out
        s = json.loads((tmp_path / "extensions" / "aedelgard-voice" / "data" / "settings.json").read_text())
        assert s["voice_id"] == "v-second"
        asyncio.run(r.call("aedelgard-voice__speak", {"text": "Hi."}))
        posts = [s for s in _Fake.seen if s[0] == "POST"]
        assert posts[-1][1].startswith("/v1/text-to-speech/v-second")
    finally:
        r.close()


def test_rejected_key_is_reported_plainly(tmp_path, fake_api, monkeypatch):
    r = _ready(tmp_path, fake_api, monkeypatch, voice="v-first")
    monkeypatch.setenv("AEDELGARD_KEY_ELEVENLABS", "sk_wrong")
    r.close()
    r = rt.Runtime.load(tmp_path, body=WIN)
    try:
        out = asyncio.run(r.call("aedelgard-voice__speak", {"text": "Hi."}))
        assert "failed" in out and "rejected" in out.lower()
        assert "sk_wrong" not in out
    finally:
        r.close()


def test_long_text_is_refused_before_billing(tmp_path, fake_api, monkeypatch):
    r = _ready(tmp_path, fake_api, monkeypatch, voice="v-first")
    try:
        out = asyncio.run(r.call("aedelgard-voice__speak", {"text": "a" * 2600}))
        assert "failed" in out and "2500" in out
        assert not [s for s in _Fake.seen if s[0] == "POST"]
    finally:
        r.close()


def test_api_base_override_only_for_localhost():
    src = (BUILTIN / "server" / "main.py").read_text(encoding="utf-8")
    assert "https://api.elevenlabs.io" in src
    assert "127.0.0.1" in src and "localhost" in src


# ── the Tower: serve the outbox, play it in the chat ────────────────────

@pytest.fixture
def tower(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    ex.seed_builtin(tmp_path, body=WIN)
    out = tmp_path / "extensions" / "aedelgard-voice" / "local" / "outbox"
    out.mkdir(parents=True)
    (out / "123-1.mp3").write_bytes(b"ID3-x")
    (tmp_path / "extensions" / "aedelgard-voice" / "data").mkdir(exist_ok=True)
    (tmp_path / "extensions" / "aedelgard-voice" / "data" / "secret.txt").write_text("no")
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_outbox_serves_audio(tower):
    r = tower.get("/api/extensions/aedelgard-voice/outbox/123-1.mp3")
    assert r.status_code == 200 and r.data == b"ID3-x"
    assert r.headers["Content-Type"].startswith("audio/mpeg")


@pytest.mark.parametrize("path", [
    "/api/extensions/aedelgard-voice/outbox/..%2Fdata%2Fsecret.txt",
    "/api/extensions/aedelgard-voice/outbox/missing.mp3",
    "/api/extensions/aedelgard-voice/outbox/x.py",
    "/api/extensions/..%2F..%2Fetc/outbox/123-1.mp3",
    "/api/extensions/nope/outbox/123-1.mp3",
])
def test_outbox_refuses_everything_else(tower, path):
    assert tower.get(path).status_code == 404


def test_chat_plays_saved_audio():
    chat = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "audio saved: outbox/" in chat and "/outbox/" in chat
    assert "<audio" in chat or "createElement('audio')" in chat or 'createElement("audio")' in chat


def test_builtin_ships_in_the_mind():
    bundle = (ROOT / "tools" / "bundle_mind.py").read_text(encoding="utf-8")
    assert '"extensions_builtin"' in bundle
    rel_path = ROOT / "packaging" / "release.py"
    if rel_path.exists():
        rel = rel_path.read_text(encoding="utf-8")
        assert '"extensions_builtin"' in rel


def test_main_seeds_builtins_before_loading_the_runtime():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "seed_builtin(" in src
    assert src.index("seed_builtin(") < src.index("_ext_runtime.reload(")
