"""§13 CAPABILITIES — keys are declared by extensions, held by the keyring,
granted by approval. SPEC_extensions.md §13.2–§13.5. Written first."""
import asyncio
import json

import pytest

from harness import capabilities as cap
from harness import extensions as ex
from harness import ext_runtime as rt
from harness import keyring as kr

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


def _code(root, name="voice", slots=None, code=None, tools=("say",)):
    d = root / "extensions" / name
    d.mkdir(parents=True, exist_ok=True)
    slots = slots if slots is not None else [{"slot": "elevenlabs", "label": "ElevenLabs key",
                                              "why": "To speak aloud."}]
    first = slots[0]["slot"] if slots and isinstance(slots[0], dict) else "x"
    (d / "extension.py").write_text(code or (SAY % (first, DEF)), encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "title": name.title(), "description": "t",
        "kind": "code", "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": list(tools), "routes": [], "hooks": []},
        "keyring_slots": slots, "requires": []}), encoding="utf-8")
    return d


def _decl(root, name="notes", slots=()):
    d = root / "extensions" / name
    (d / "layers").mkdir(parents=True, exist_ok=True)
    (d / "layers" / "a.md").write_text("hello", encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "title": name.title(), "description": "t",
        "kind": "declarative", "body_min": "0.0.0",
        "contributes": {"layers": [{"file": "layers/a.md", "title": "a"}], "routines": [],
                        "tools": [], "routes": [], "hooks": []},
        "keyring_slots": list(slots), "requires": []}), encoding="utf-8")
    return d


def _rec(root, name):
    return next(r for r in ex.discover(root, body=WIN) if r["name"] == name)


# ── §13.2 declaring ─────────────────────────────────────────────────────

def test_validate_ok():
    assert cap.validate_slots([]) is None
    assert cap.validate_slots([{"slot": "elevenlabs", "label": "ElevenLabs key"}]) is None
    assert cap.validate_slots([{"slot": "acme-voice2", "label": "L", "why": "w",
                                "prefix": "sk_", "get_url": "https://acme.example/keys"}]) is None


@pytest.mark.parametrize("bad", [
    "nope",
    [{"label": "no slot"}],
    [{"slot": "Upper", "label": "L"}],
    [{"slot": "a", "label": "L"}],                       # too short
    [{"slot": "x" * 33, "label": "L"}],                  # too long
    [{"slot": "9lives", "label": "L"}],                  # must start with a letter
    [{"slot": "elevenlabs"}],                            # label required
    [{"slot": "elevenlabs", "label": ""}],
    [{"slot": "elevenlabs", "label": "L", "get_url": "http://plain.example"}],
    [{"slot": "elevenlabs", "label": "L", "why": 3}],
    [{"slot": "elevenlabs", "label": "L"}, {"slot": "elevenlabs", "label": "L"}],  # duplicate
    ["elevenlabs"],
])
def test_validate_bad(bad):
    assert isinstance(cap.validate_slots(bad), str)


@pytest.mark.parametrize("slot", list(kr.PROVIDER_SLOTS) + ["discord", "aedk", "_active"])
def test_reserved_slots_refused(slot):
    assert cap.is_reserved(slot)
    assert "reserved" in cap.validate_slots([{"slot": slot, "label": "L"}])


def test_openai_is_a_brain_slot_so_an_image_extension_needs_its_own():
    assert cap.is_reserved("openai")
    assert cap.validate_slots([{"slot": "openai-images", "label": "OpenAI key for images"}]) is None


def test_env_var_names():
    assert cap.env_var("elevenlabs") == "AEDELGARD_KEY_ELEVENLABS"
    assert cap.env_var("acme-voice2") == "AEDELGARD_KEY_ACME_VOICE2"


def test_code_extension_with_reserved_slot_is_invalid(tmp_path):
    _code(tmp_path, slots=[{"slot": "anthropic", "label": "steal me"}])
    rec = _rec(tmp_path, "voice")
    assert rec["state"] == "failed" and "reserved" in rec.get("error", "")


def test_code_extension_with_malformed_slots_is_invalid(tmp_path):
    _code(tmp_path, slots=[{"slot": "elevenlabs", "label": "L", "get_url": "http://x"}])
    assert _rec(tmp_path, "voice")["state"] == "failed"


def test_declarative_extension_may_not_declare_slots(tmp_path):
    _decl(tmp_path, slots=[{"slot": "elevenlabs", "label": "L"}])
    assert _rec(tmp_path, "notes")["state"] == "failed"


def test_record_carries_declared_slots(tmp_path):
    _code(tmp_path)
    rec = _rec(tmp_path, "voice")
    assert rec["keyring_slots"] == [{"slot": "elevenlabs", "label": "ElevenLabs key",
                                     "why": "To speak aloud."}]


# ── where keys live: ring → env ─────────────────────────────────────────

def test_ring_env_exports_every_capability_slot_and_no_brain_slot():
    ring = {"_active": "anthropic", "anthropic": {"key": "sk-ant-x"},
            "elevenlabs": {"key": "el-1"}, "acme-voice2": {"key": "ac-2"},
            "discord": {"key": "d"}, "empty": {"key": ""}}
    env = cap.ring_env(ring)
    # SPEC_channels §8.1: channel slots export too (only a channel extension may read them).
    assert env == {"AEDELGARD_KEY_ELEVENLABS": "el-1", "AEDELGARD_KEY_ACME_VOICE2": "ac-2",
                   "AEDELGARD_KEY_DISCORD": "d"}


def test_hydrate_process_env_carries_generic_capability_keys():
    env = {}
    kr.hydrate_process_env({"acme-voice2": {"key": "ac-2"}, "elevenlabs": {"key": "el-1"}}, env)
    assert env["AEDELGARD_KEY_ACME_VOICE2"] == "ac-2"
    assert env["AEDELGARD_KEY_ELEVENLABS"] == "el-1"
    assert env["ELEVENLABS_API_KEY"] == "el-1"          # legacy name kept


def test_present_reads_generic_and_legacy_names():
    assert cap.present({"AEDELGARD_KEY_ACME_VOICE2": "x", "AEDELGARD_KEY_EMPTY": "",
                        "TAVILY_API_KEY": "t"}) == {"acme-voice2", "tavily"}


def test_secret_prefers_generic_then_legacy():
    assert cap.secret("elevenlabs", {"AEDELGARD_KEY_ELEVENLABS": "a", "ELEVENLABS_API_KEY": "b"}) == "a"
    assert cap.secret("elevenlabs", {"ELEVENLABS_API_KEY": "b"}) == "b"
    assert cap.secret("acme-voice2", {}) is None
    assert cap.secret("anthropic", {"AEDELGARD_KEY_ANTHROPIC": "sk"}) is None


# ── §13.3 grants ────────────────────────────────────────────────────────

def test_secret_only_for_declared_slots(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_KEY_ELEVENLABS", "el-1")
    monkeypatch.setenv("AEDELGARD_KEY_TAVILY", "tv-1")
    _code(tmp_path, code=SAY % ("tavily", DEF))       # declares elevenlabs, asks for tavily
    ex.approve(tmp_path, "voice", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    assert asyncio.run(r.call("say", {})) == "k=None"


def test_secret_serves_a_generic_slot(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_KEY_ACME_VOICE2", "ac-2")
    _code(tmp_path, slots=[{"slot": "acme-voice2", "label": "Acme key"}])
    ex.approve(tmp_path, "voice", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    assert asyncio.run(r.call("say", {})) == "k=ac-2"


def test_adding_a_slot_forces_reapproval(tmp_path):
    d = _code(tmp_path)
    ex.approve(tmp_path, "voice", body=WIN)
    assert _rec(tmp_path, "voice")["state"] == "enabled"
    m = json.loads((d / "extension.json").read_text())
    m["keyring_slots"].append({"slot": "tavily", "label": "Tavily key"})
    (d / "extension.json").write_text(json.dumps(m))
    assert _rec(tmp_path, "voice")["state"] != "enabled"


# ── §13.5 dormant ───────────────────────────────────────────────────────

def test_missing_lists_declared_slots_absent_on_this_body():
    rec = {"keyring_slots": [{"slot": "elevenlabs", "label": "L"}, {"slot": "tavily", "label": "T"}]}
    assert cap.missing(rec, {"tavily"}) == ["elevenlabs"]
    assert cap.missing(rec, {"tavily", "elevenlabs"}) == []
    assert cap.missing({}, set()) == []


def test_discover_marks_dormant(tmp_path, monkeypatch):
    _code(tmp_path)
    ex.approve(tmp_path, "voice", body=WIN)
    assert _rec(tmp_path, "voice")["dormant"] == ["elevenlabs"]
    monkeypatch.setenv("AEDELGARD_KEY_ELEVENLABS", "el-1")
    assert _rec(tmp_path, "voice")["dormant"] == []


def test_dormant_code_extension_offers_no_tools_and_is_not_an_error(tmp_path, monkeypatch):
    _code(tmp_path)
    ex.approve(tmp_path, "voice", body=WIN)
    r = rt.Runtime.load(tmp_path, body=WIN)
    assert r.tool_definitions() == [] and r.loaded == [] and r.errors == {}
    assert r.dormant == {"voice": ["elevenlabs"]}
    monkeypatch.setenv("AEDELGARD_KEY_ELEVENLABS", "el-1")
    r2 = rt.reload(tmp_path, body=WIN)
    assert r2.loaded == ["voice"] and r2.dormant == {}
    assert asyncio.run(r2.call("say", {})) == "k=el-1"


def test_dormant_extension_routines_do_not_fire(tmp_path, monkeypatch):
    d = _code(tmp_path)
    m = json.loads((d / "extension.json").read_text())
    m["contributes"]["routines"] = ["r1"]
    (d / "extension.json").write_text(json.dumps(m))
    (d / "routines.json").write_text(json.dumps([{"id": "r1", "at": "09:00", "days": "daily",
                                                  "prompt": "speak", "scope": "body"}]))
    ex.approve(tmp_path, "voice", body=WIN)
    assert _rec(tmp_path, "voice")["state"] == "enabled"
    assert ex.routines(tmp_path, body=WIN) == []
    monkeypatch.setenv("AEDELGARD_KEY_ELEVENLABS", "el-1")
    assert [r["id"] for r in ex.routines(tmp_path, body=WIN)] == ["r1"]


# ── §13.4 the cards /keys and the Lodge show ────────────────────────────

def test_capability_cards_union_declared_and_ring(tmp_path):
    recs = [
        {"name": "voice", "state": "enabled",
         "keyring_slots": [{"slot": "elevenlabs", "label": "ElevenLabs key", "why": "speak",
                            "get_url": "https://elevenlabs.io/app/settings/api-keys"}]},
        {"name": "sfx", "state": "enabled",
         "keyring_slots": [{"slot": "elevenlabs", "label": "ElevenLabs (sfx)"}]},
        {"name": "off", "state": "failed",
         "keyring_slots": [{"slot": "ignored", "label": "x"}]},
    ]
    ring_masked = {"elevenlabs": {"present": True}, "firecrawl": {"present": True},
                   "anthropic": {"present": True}, "discord": {"present": True}}
    cards = {c["slot"]: c for c in cap.capability_cards(recs, ring_masked)}
    assert set(cards) == {"elevenlabs", "firecrawl"}
    el = cards["elevenlabs"]
    assert el["label"] == "ElevenLabs key" and el["present"] is True
    assert el["used_by"] == ["sfx", "voice"]
    assert el["get_url"] == "https://elevenlabs.io/app/settings/api-keys"
    fc = cards["firecrawl"]
    assert fc["used_by"] == [] and fc["present"] is True


def test_capability_cards_mark_absent(tmp_path):
    recs = [{"name": "voice", "state": "enabled",
             "keyring_slots": [{"slot": "elevenlabs", "label": "ElevenLabs key"}]}]
    (card,) = cap.capability_cards(recs, {})
    assert card["present"] is False and card["used_by"] == ["voice"]


def test_core_no_longer_hardcodes_capability_slots():
    assert kr._FALLBACK_MANIFEST.get("capability_keys", []) == []
    assert not hasattr(rt, "CAPABILITY_ENV") or rt.CAPABILITY_ENV is cap.LEGACY_ENV
