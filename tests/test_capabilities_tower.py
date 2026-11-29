"""§13.4–§13.5 in the Tower: capability keys come from extensions, are entered
on the extension card (brain-blind), wake a dormant extension without a restart,
and /keys stops advertising organs the body does not have. Written first."""
import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from harness import extensions as ex
from harness import local_keyring as lk
from tower.app import create_tower

ROOT = Path(__file__).resolve().parent.parent
VARS = ("AEDELGARD_KEY_ACME_VOICE2", "AEDELGARD_KEY_ELEVENLABS", "ELEVENLABS_API_KEY")

CODE = """
def register(ctx):
    def say(inputs):
        return "k=" + str(ctx.secret("acme-voice2"))
    ctx.tool("say", {"description": "s", "input_schema": {"type": "object", "properties": {}}}, say)
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    for v in VARS:
        monkeypatch.setenv(v, "")
        monkeypatch.delenv(v)
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    lk.save(tmp_path / ".env", {"openai": {"key": "sk-initial"}, "_active": "openai",
                                "firecrawl": {"key": "fc-old"}})
    d = tmp_path / "extensions" / "acme"
    d.mkdir(parents=True)
    (d / "extension.py").write_text(CODE, encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": "acme", "version": "1.0.0", "title": "Acme", "description": "t",
        "kind": "code", "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": ["say"], "routes": [], "hooks": []},
        "keyring_slots": [{"slot": "acme-voice2", "label": "Acme Voice key",
                           "why": "To speak in the Acme voice.",
                           "get_url": "https://acme.example/keys"}],
        "requires": []}), encoding="utf-8")
    ex.approve(tmp_path, "acme")
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def _acme(c):
    return next(e for e in c.get("/api/extensions").get_json()["extensions"] if e["name"] == "acme")


def test_keys_lists_capabilities_from_extensions_and_ring(client):
    c, _ = client
    with patch("httpx.get", side_effect=AssertionError("network")), \
         patch("httpx.post", side_effect=AssertionError("network")):
        j = c.get("/api/keys").get_json()
    assert j["manifest"].get("capability_keys", []) == []
    caps = {x["slot"]: x for x in j["capabilities"]}
    assert set(caps) == {"acme-voice2", "firecrawl"}
    assert caps["acme-voice2"]["used_by"] == ["acme"] and caps["acme-voice2"]["present"] is False
    assert caps["acme-voice2"]["label"] == "Acme Voice key"
    assert caps["firecrawl"]["present"] is True and caps["firecrawl"]["used_by"] == []
    assert "fc-old" not in json.dumps(j)


def test_broker_manifest_capability_list_is_ignored(client, monkeypatch):
    c, _ = client
    from harness import keyring as kr
    fake = dict(kr._FALLBACK_MANIFEST)
    fake["capability_keys"] = [{"id": "elevenlabs", "label": "x", "status": "live",
                                "unlocks": "unlocks the speak tool"}]
    monkeypatch.setattr(kr, "fetch_manifest", lambda *a, **k: fake)
    monkeypatch.setattr(kr, "_FALLBACK_MANIFEST", fake)
    j = c.get("/api/keys").get_json()
    assert j["manifest"].get("capability_keys", []) == []
    assert "speak tool" not in json.dumps(j)


def test_extensions_payload_carries_dormant_and_capabilities(client):
    c, _ = client
    j = c.get("/api/extensions").get_json()
    acme = next(e for e in j["extensions"] if e["name"] == "acme")
    assert acme["state"] == "enabled" and acme["dormant"] == ["acme-voice2"]
    assert acme["keyring_slots"][0]["get_url"] == "https://acme.example/keys"
    assert any(x["slot"] == "acme-voice2" for x in j["capabilities"])


def test_adding_a_declared_capability_key_wakes_the_extension(client):
    c, root = client
    with patch("httpx.get", side_effect=AssertionError("network")), \
         patch("httpx.post", side_effect=AssertionError("network")):
        r = c.post("/api/keys", json={"id": "acme-voice2", "key": "av-123"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["relaunch"] is False
    got = os.environ.get("AEDELGARD_KEY_ACME_VOICE2")
    assert got == "av-123", "capability env var not set"
    assert lk.load(root / ".env")["acme-voice2"]["key"] == "av-123"
    assert _acme(c)["dormant"] == []
    from harness import ext_runtime
    rt = ext_runtime.current()
    assert rt is not None and "acme" in rt.loaded
    assert "av-123" not in c.get("/api/keys").get_data(as_text=True)


def test_removing_it_makes_the_extension_dormant_again(client):
    c, root = client
    with patch("httpx.get", side_effect=AssertionError("network")):
        assert c.post("/api/keys", json={"id": "acme-voice2", "key": "av-123"}).status_code == 200
    assert c.delete("/api/keys/acme-voice2").status_code == 200
    gone = not os.environ.get("AEDELGARD_KEY_ACME_VOICE2")
    assert gone, "capability env var still set"
    assert _acme(c)["dormant"] == ["acme-voice2"]


def test_undeclared_unknown_slot_is_refused(client):
    c, _ = client
    r = c.post("/api/keys", json={"id": "made-up", "key": "x"})
    assert r.status_code == 400


@pytest.mark.parametrize("slot", ["aedk", "_active"])
def test_reserved_slot_is_refused(client, slot):
    c, _ = client
    assert c.post("/api/keys", json={"id": slot, "key": "x"}).status_code == 400


def test_capability_prefix_is_checked(client):
    c, root = client
    d = root / "extensions" / "acme"
    m = json.loads((d / "extension.json").read_text())
    m["keyring_slots"][0]["prefix"] = "av-"
    (d / "extension.json").write_text(json.dumps(m))
    ex.approve(root, "acme")
    with patch("httpx.get", side_effect=AssertionError("network")):
        r = c.post("/api/keys", json={"id": "acme-voice2", "key": "wrong-123"})
    assert r.status_code == 400 and "av-" in r.get_json()["error"]


def test_known_capability_still_validated_live(client):
    c, root = client
    d = root / "extensions" / "acme"
    m = json.loads((d / "extension.json").read_text())
    m["keyring_slots"].append({"slot": "elevenlabs", "label": "ElevenLabs key"})
    (d / "extension.json").write_text(json.dumps(m))
    ex.approve(root, "acme")
    with patch("httpx.get", return_value=MagicMock(status_code=401)):
        r = c.post("/api/keys", json={"id": "elevenlabs", "key": "sk_bad"})
    assert r.status_code == 400 and "ElevenLabs" in r.get_json()["error"]


def test_pages_tell_the_truth():
    keys = (ROOT / "tower" / "templates" / "keys.html").read_text(encoding="utf-8")
    chat = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "speak tool" not in keys
    assert "j.capabilities" in keys and "used_by" in keys
    assert "dormant" in chat and "/api/keys" in chat and "keyring_slots" in chat
    assert "get_url" in chat
