"""SPEC_abilities.md §3, §4 — the turn collects its media, and the media
reaches the person: Tower route + done event + history, channels, Discord.

Acceptance tests written before the code (THE DRONE LAW).
"""
import asyncio
import base64
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
MP3 = b"ID3" + b"\x00" * 64


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── §3 collecting a turn's media ──────────────────────────────────────────

def test_collect_from_messages_scans_tool_results_only():
    from harness import media
    a, b, c = "a" * 32, "b" * 32, "c" * 32
    msgs = [
        {"role": "user", "content": f"user text [media:{c}]"},
        {"role": "assistant", "content": [{"type": "text", "text": f"I said [media:{c}]"},
                                          {"type": "tool_use", "id": "t1", "name": "x", "input": {}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": f"made [media:{a}]"},
            {"type": "tool_result", "tool_use_id": "t2", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "xx"}},
                {"type": "text", "text": f"Image made. [media:{b}] and again [media:{a}]"},
            ]},
        ]},
    ]
    assert media.collect_from_messages(msgs) == [a, b]
    assert media.collect_from_messages([]) == []
    assert media.collect_from_messages(None) == []


def test_public_list_shape(tmp_path):
    from harness import media
    rec = media.register_bytes(tmp_path, PNG, "image", "image/png", "x.png")
    out = media.public_list([media.get(tmp_path, rec["id"])])
    # SPEC_media.md §2 widened the shape; these keys and values stay.
    assert len(out) == 1
    assert {k: out[0][k] for k in ("id", "kind", "media_type", "name", "url")} == {
        "id": rec["id"], "kind": "image", "media_type": "image/png",
        "name": rec["name"], "url": f"/api/media/{rec['id']}"}
    assert "abs_path" not in json.dumps(out) and str(tmp_path) not in json.dumps(out)


def test_agent_keeps_last_media_per_channel():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "collect_from_messages" in src
    assert "last_media" in src
    assert '"media"' in src or "'media'" in src   # journal meta


# ── §3 extension results become media ─────────────────────────────────────

def test_mcp_result_registers_media_and_keeps_old_note(tmp_path):
    from harness import ext_runtime as rt, media
    r = rt.Runtime(data_root=tmp_path)
    out = r._mcp_result("aedelgard-voice", {"content": [
        {"type": "text", "text": "spoken"},
        {"type": "audio", "mimeType": "audio/mpeg", "data": base64.b64encode(MP3).decode()},
    ]})
    assert "[audio saved: outbox/" in out          # old chat windows still play it
    ids = media.find_markers(out)
    assert len(ids) == 1
    rec = media.get(tmp_path / "memory", ids[0])
    assert rec["kind"] == "audio" and rec["source"] == "ext:aedelgard-voice"
    assert Path(rec["abs_path"]).read_bytes() == MP3


# ── §4 Tower ──────────────────────────────────────────────────────────────

@pytest.fixture
def tower(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_media_route_serves_registered_file(tower, tmp_path):
    from harness import media
    rec = media.register_bytes(tmp_path / "memory", PNG, "image", "image/png", "x.png")
    r = tower.get(f"/api/media/{rec['id']}")
    assert r.status_code == 200
    assert r.data == PNG
    assert r.mimetype == "image/png"
    assert "private" in r.headers.get("Cache-Control", "")


@pytest.mark.parametrize("mid", ["0" * 32, "nothex", "..%2F..%2Fetc%2Fpasswd", "A" * 32])
def test_media_route_refuses_everything_else(tower, mid):
    assert tower.get(f"/api/media/{mid}").status_code == 404


def test_tower_done_and_history_carry_media():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert "/api/media/<" in src
    assert "public_list" in src
    assert "last_media" in src


def test_chat_window_renders_media():
    chat = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "ev.media" in chat
    assert "/api/media/" not in chat or "url" in chat
    assert "audio saved: outbox/" in chat           # the old path stays


# ── §4 channels ───────────────────────────────────────────────────────────

class Recorder:
    def __init__(self, reply="the reply"):
        self.sent = []
        self.reply = reply

    async def respond(self, content, channel_id):
        return self.reply

    async def send(self, conv, text, attachments=None):
        self.sent.append((conv, text, attachments))


def _router(tmp_path, media_fn):
    from harness.channel_owners import InboundRouter, Owners
    o = Owners(tmp_path)
    rec = Recorder()
    r = InboundRouter("tg", o, respond=rec.respond, send=rec.send, media=media_fn)
    o.bind("tg", "42")
    return r, rec


def test_router_sends_reply_with_attachments(tmp_path):
    from harness import media
    mdir = tmp_path / "memory"
    a = media.register_bytes(mdir, PNG, "image", "image/png", "pic.png")
    b = media.register_bytes(mdir, MP3, "audio", "audio/mpeg", "say.mp3")
    seen_keys = []

    def media_fn(key):
        seen_keys.append(key)
        return [media.get(mdir, a["id"]), media.get(mdir, b["id"])]

    r, rec = _router(tmp_path, media_fn)
    run(r.on_message({"conv": "c", "sender": "42", "text": "draw"}))
    assert len(seen_keys) == 1
    conv, text, atts = rec.sent[-1]
    assert conv == "c" and "the reply" in text
    assert [x["kind"] for x in atts] == ["image", "audio"]
    assert atts[0]["media_type"] == "image/png" and atts[0]["name"] == a["name"]
    assert base64.b64decode(atts[0]["data_b64"]) == PNG
    assert base64.b64decode(atts[1]["data_b64"]) == MP3


def test_router_without_media_sends_plain(tmp_path):
    from harness.channel_owners import InboundRouter, Owners
    o = Owners(tmp_path)
    sent = []

    async def respond(content, cid):
        return "hi"

    async def send(conv, text):            # an old two-argument sender still works
        sent.append((conv, text))

    r = InboundRouter("tg", o, respond=respond, send=send, media=lambda k: [])
    o.bind("tg", "42")
    run(r.on_message({"conv": "c", "sender": "42", "text": "x"}))
    assert len(sent) == 1 and sent[0][0] == "c" and sent[0][1].endswith("hi")


def test_router_caps_attachments(tmp_path):
    from harness import media
    mdir = tmp_path / "memory"
    # distinct bytes: since SPEC_media §2 the same bytes are one object
    recs = [media.get(mdir, media.register_bytes(mdir, PNG + bytes([i]), "image", "image/png",
                                                  f"p{i}.png")["id"]) for i in range(10)]
    r, rec = _router(tmp_path, lambda k: recs)
    run(r.on_message({"conv": "c", "sender": "42", "text": "many"}))
    conv, text, atts = rec.sent[-1]
    assert len(atts) == 8
    assert "p8" in text and "p9" in text          # the extras are named in the text


def test_process_channel_send_carries_attachments():
    from harness.channel_host import ProcessChannel
    ch = ProcessChannel("tg", ["true"], {}, ".", owners=None, respond=None)
    calls = []

    async def fake_request(method, params):
        calls.append((method, params))
        return {"ok": True}

    ch.request = fake_request
    atts = [{"kind": "image", "media_type": "image/png", "name": "x.png", "data_b64": "eA=="}]
    assert run(ch._send("c", "t", atts)) is True
    assert calls[-1] == ("deliver", {"conv": "c", "text": "t", "attachments": atts})
    assert run(ch._send("c", "t")) is True
    assert calls[-1] == ("deliver", {"conv": "c", "text": "t"})


# ── §4 Discord ────────────────────────────────────────────────────────────

def _discord_main():
    server = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"
    spec = importlib.util.spec_from_file_location("aedelgard_discord_main_abil", server)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_discord_files_from_attachments():
    m = _discord_main()
    atts = [
        {"kind": "image", "media_type": "image/png", "name": "a.png",
         "data_b64": base64.b64encode(PNG).decode()},
        {"kind": "audio", "media_type": "audio/mpeg", "name": "../b.mp3",
         "data_b64": base64.b64encode(MP3).decode()},
        {"kind": "image", "media_type": "image/png", "name": "big.png",
         "data_b64": base64.b64encode(b"x" * 2000).decode()},
        {"kind": "image", "name": "bad.png", "data_b64": "!!notb64"},
        "junk",
    ]
    files, notes = m.files_from_attachments(atts, limit_bytes=1000)
    assert [f[0] for f in files] == ["a.png", "b.mp3"]
    assert files[0][1] == PNG and files[1][1] == MP3
    assert any("big.png" in n for n in notes) and any("bad.png" in n for n in notes)
    files, _ = m.files_from_attachments([atts[0]] * 12, limit_bytes=10 ** 6)
    assert len(files) == 10
    assert m.files_from_attachments(None, limit_bytes=10) == ([], [])


def test_discord_deliver_passes_attachments():
    src = (ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py").read_text()
    assert "files_from_attachments" in src
    assert "discord.File" in src
    assert 'params.get("attachments")' in src or "params.get('attachments')" in src


# ── review fixes from body-abil-1 ─────────────────────────────────────────

def test_council_palantir_names_gemini_google():
    from harness import council
    assert council._aedelsten_provider("gemini") == "google"
    assert council._aedelsten_provider("openai") == "openai"


def test_council_default_ranker_does_not_block_the_loop():
    src = (ROOT / "harness" / "council.py").read_text(encoding="utf-8")
    assert "to_thread" in src or "run_in_executor" in src


def test_extensions_cannot_shadow_ability_tools():
    from harness import ext_runtime
    names = ext_runtime._core_tool_names()
    assert "generate_image" in names and "council_consult" in names
