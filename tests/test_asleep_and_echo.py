"""THE ASLEEP AND THE ECHO — acceptance tests (written before the change).

Two field wounds from the crossing rehearsal (2026-10-12), Discord door:

1. THE ASLEEP. Voice was installed and approved but dormant (no ElevenLabs
   key on the keyring). Its skill still told the mind "you can speak with
   aedelgard-voice__speak"; the mind called it and got "Unknown tool", then
   invented a reason ("the MCP server isn't surfaced"). Fix: a dormant
   extension's skills do not load, and calling one of its tools answers
   honestly: asleep, which key is missing, where to add it.

2. THE ECHO. The mind called look() on an image the owner had SENT earlier;
   that image was collected as turn media and attached to the reply, so the
   owner's own picture came back to him on Discord. Fix: media the owner sent
   (origin "received") is never attached back to a channel reply.
"""
import asyncio
import json

import pytest

from harness import capabilities as cap
from harness import extensions as ex
from harness import ext_runtime as rt
from harness import media

WIN = {"body_id": "b1", "os": "windows", "name": "desk"}
DEF = {"description": "Say.", "input_schema": {"type": "object", "properties": {}}}

SAY = """
def register(ctx):
    def say(inputs):
        return "k=" + str(ctx.secret(%r))
    ctx.tool("say", %r, say, tier="green")
"""


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    import os
    for k in list(os.environ):
        if k.startswith("AEDELGARD_KEY_") or k in cap.LEGACY_ENV.values():
            monkeypatch.delenv(k, raising=False)


def _voice(root, name="voice"):
    d = root / "extensions" / name
    (d / "skills").mkdir(parents=True, exist_ok=True)
    (d / "skills" / "speaking.md").write_text(
        "---\nname: speaking\ndescription: speak\n---\n\nYou can speak.\n", encoding="utf-8")
    (d / "extension.py").write_text(SAY % ("elevenlabs", DEF), encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "title": "Voice", "description": "t",
        "kind": "code", "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": ["say"], "routes": [],
                        "hooks": []},
        "keyring_slots": [{"slot": "elevenlabs", "label": "ElevenLabs key",
                           "why": "To speak aloud."}],
        "requires": []}), encoding="utf-8")
    ex.approve(root, name, body=WIN)
    return d


# ── THE ASLEEP ────────────────────────────────────────────────────────

def test_dormant_extension_skills_do_not_load(tmp_path, monkeypatch):
    _voice(tmp_path)
    assert [s["name"] for s in ex.extension_skills(tmp_path, body=WIN)] == []
    monkeypatch.setenv("AEDELGARD_KEY_ELEVENLABS", "el-1")
    assert [s["name"] for s in ex.extension_skills(tmp_path, body=WIN)] == ["voice:speaking"]


def test_asleep_message_names_the_missing_key(tmp_path):
    _voice(tmp_path)
    r = rt.Runtime.load(tmp_path, body=WIN)
    for name in ("voice__say", "voice__anything", "say"):
        msg = r.asleep_message(name)
        assert msg is not None, name
        assert msg.startswith("[ASLEEP]")
        assert "Voice" in msg and "ElevenLabs key" in msg and "Keys" in msg


def test_asleep_message_is_none_for_awake_or_foreign_tools(tmp_path, monkeypatch):
    _voice(tmp_path)
    r = rt.Runtime.load(tmp_path, body=WIN)
    assert r.asleep_message("palace_search") is None
    assert r.asleep_message("other__say") is None
    monkeypatch.setenv("AEDELGARD_KEY_ELEVENLABS", "el-1")
    r2 = rt.reload(tmp_path, body=WIN)
    assert r2.asleep_message("voice__say") is None
    assert r2.asleep_message("say") is None


def test_runtime_call_on_a_sleeping_tool_answers_asleep(tmp_path):
    _voice(tmp_path)
    r = rt.Runtime.load(tmp_path, body=WIN)
    out = asyncio.run(r.call("voice__say", {}))
    assert out.startswith("[ASLEEP]")


def test_core_unknown_tool_fallback_consults_the_runtime(tmp_path):
    _voice(tmp_path)
    rt.reload(tmp_path, body=WIN)
    from harness import tools
    out = asyncio.run(tools.execute_tool("voice__say", {}))
    assert out.startswith("[ASLEEP]")
    assert asyncio.run(tools.execute_tool("no_such_tool_xyz", {})).startswith("Unknown tool")


# ── THE ECHO ──────────────────────────────────────────────────────────

class _Mem:
    def __init__(self, d):
        self.memory_dir = d


class _Stub:
    def __init__(self, d):
        self.memory = _Mem(d)
        self.last_media = {}


def _tr(text):
    return {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1",
         "content": [{"type": "text", "text": text}]}]}


def test_received_media_is_not_echoed_back_to_the_channel(tmp_path):
    from harness.agent import GaladrielAgent
    got = media.register_bytes(tmp_path, b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image",
                               "image/png", "theirs.png", source="received:c1",
                               origin="received")
    made = media.register_bytes(tmp_path, b"\x89PNG\r\n\x1a\n" + b"1" * 32, "image",
                                "image/png", "mine.png", source="generate_image",
                                origin="made")
    stub = _Stub(tmp_path)
    msgs = [_tr(media.marker(got["id"]) + " looked"), _tr(media.marker(made["id"]) + " made")]
    ids = GaladrielAgent._collect_turn_media(stub, "c1", msgs, 0)
    # the turn still knows both (the web chat shows what was looked at)
    assert got["id"] in ids and made["id"] in ids
    # but only what the mind MADE travels back on a channel
    assert [r["id"] for r in stub.last_media["c1"]] == [made["id"]]
