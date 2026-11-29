"""docs/SPEC_key_health.md — key health, Test button, flagged pickers, drone self-check."""
import json
from pathlib import Path

import httpx
import pytest

from harness import commands as cm
from harness import key_health as kh


# ── §1 the store ───────────────────────────────────────────────────────────

def test_store_round_trip_and_never_a_key(tmp_path):
    assert kh.load(tmp_path) == {}
    kh.record(tmp_path, "openai", "failed", "OpenAI rejected the key.")
    kh.record(tmp_path, "gemini", "ok")
    d = kh.load(tmp_path)
    assert d["openai"]["status"] == "failed" and d["openai"]["reason"]
    assert d["openai"]["checked"].endswith(("Z", "+00:00"))
    assert kh.status(tmp_path, "gemini") == "ok"
    assert kh.status(tmp_path, "mistral") is None
    kh.clear(tmp_path, "openai")
    assert kh.status(tmp_path, "openai") is None
    raw = (tmp_path / "key_health.json").read_text()
    assert "sk-" not in raw


def test_corrupt_store_is_empty(tmp_path):
    (tmp_path / "key_health.json").write_text("{nope")
    assert kh.load(tmp_path) == {}


# ── §1 the probe ───────────────────────────────────────────────────────────

def _t(status, seen):
    def handler(req):
        seen.append(req)
        return httpx.Response(status, json={"data": []})
    return httpx.MockTransport(handler)


def test_probe_anthropic_ok_headers():
    seen = []
    st, why = kh.probe("anthropic", {"key": "sk-ant-x"}, transport=_t(200, seen))
    assert (st, why) == ("ok", "")
    r = seen[0]
    assert r.url.host == "api.anthropic.com" and r.url.path == "/v1/models"
    assert r.headers["x-api-key"] == "sk-ant-x" and r.headers["anthropic-version"] == "2023-06-01"


def test_probe_gemini_uses_query_key_and_400_is_failed():
    seen = []
    st, why = kh.probe("gemini", {"key": "AIza-x"}, transport=_t(400, seen))
    assert st == "failed" and why
    r = seen[0]
    assert r.url.host == "generativelanguage.googleapis.com"
    assert r.url.params.get("key") == "AIza-x"
    assert "authorization" not in r.headers


@pytest.mark.parametrize("code", [401, 403])
def test_probe_openai_rejected(code):
    seen = []
    st, why = kh.probe("openai", {"key": "sk-x"}, transport=_t(code, seen))
    assert st == "failed" and "OpenAI" in why
    assert seen[0].url.host == "api.openai.com"
    assert seen[0].headers["authorization"] == "Bearer sk-x"


def test_probe_other_status_is_failed_with_code():
    st, why = kh.probe("mistral", {"key": "k"}, transport=_t(500, []))
    assert st == "failed" and "500" in why


def test_probe_door_defaults_and_base_url():
    seen = []
    kh.probe("berget", {"key": "k"}, transport=_t(200, seen))
    assert seen[-1].url.host == "api.berget.ai" and seen[-1].url.path == "/v1/models"
    kh.probe("local", {"base_url": "http://127.0.0.1:11434/v1"}, transport=_t(200, seen))
    assert seen[-1].url.port == 11434 and seen[-1].url.path == "/v1/models"


def test_probe_network_error_is_unreachable_not_failed():
    def boom(req):
        raise httpx.ConnectError("down")
    st, why = kh.probe("openai", {"key": "sk-x"}, transport=httpx.MockTransport(boom))
    assert st == "unreachable" and why


def test_probe_unknown_slot():
    assert kh.probe("nosuch", {"key": "k"}, transport=_t(200, []))[0] == "unreachable"


# ── §3 the pickers ─────────────────────────────────────────────────────────

CAT = [
    {"id": "g-pro", "provider": "google", "label": "G Pro", "tier": "flagship", "status": "active", "price": "$2/1M", "key_health": "failed"},
    {"id": "g-flash", "provider": "google", "label": "G Flash", "tier": "fast", "status": "active", "price": "$0.3/1M", "key_health": "failed"},
    {"id": "claude-fast", "provider": "anthropic", "label": "Claude Fast", "tier": "fast", "status": "active", "price": "$1/1M", "key_health": "ok"},
]


class Ctx:
    def __init__(self, ranked=None, qualify=None):
        self._ranked = ranked or []
        self._drone = None
        self.set_calls, self.switch_calls = [], []
        if qualify is not None:
            self.drone_qualify = qualify

    def held_providers(self): return ["anthropic", "google"]
    def catalogue(self): return [dict(r) for r in CAT]
    def current_model(self): return ("anthropic", "claude-fast")
    def recommend(self, task, providers, budget_per_1m=None): return list(self._ranked)
    def current_drone(self): return self._drone
    def set_drone(self, p, m):
        self.set_calls.append((p, m)); self._drone = (p, m); return None
    def switch_model(self, p, m):
        self.switch_calls.append((p, m)); return None
    def drone_status(self): return {"configured": False, "source": None, "candidates": []}


def test_drone_provider_list_flags_failed_rows():
    r = cm.run("drone", "google", Ctx())
    assert r["kind"] == "choice"
    for o in r["options"]:
        if o["value"].startswith("drone use google"):
            assert o.get("attention") is True
            assert "⚠ key failed" in o["badges"] and "⚠ key failed" in o["hint"]


def test_drone_first_step_flags_provider_and_pick_skips_flagged():
    ranked = [{"provider": "google", "model_id": "g-flash"}, {"provider": "anthropic", "model_id": "claude-fast"}]
    r = cm.run("drone", "", Ctx(ranked=ranked))
    first = r["options"][0]
    assert first["value"] == "drone use anthropic claude-fast"
    g = next(o for o in r["options"] if o["value"] == "drone google")
    assert g.get("attention") is True and "⚠ key failed" in g["badges"]
    a = next(o for o in r["options"] if o["value"] == "drone anthropic")
    assert not a.get("attention")


def test_drone_use_flagged_is_refused():
    ctx = Ctx()
    r = cm.run("drone", "use google g-pro", ctx)
    assert ctx.set_calls == []
    assert "failed its last test" in r["text"] and "Keys" in r["text"]


def test_model_list_flags_and_refuses():
    ctx = Ctx()
    r = cm.run("model", "google", ctx)
    if r["kind"] == "choice":
        flagged = [o for o in r["options"] if "g-pro" in o["value"] or "g-flash" in o["value"]]
        assert flagged and all(o.get("attention") is True for o in flagged)
    r2 = cm.run("model", "google g-pro", ctx)
    assert ctx.switch_calls == []
    assert "failed its last test" in r2["text"]


# ── §4 qualification on the pick ───────────────────────────────────────────

def test_drone_use_checks_itself_when_it_can():
    calls = []
    def qualify():
        calls.append(1)
        return {"ok": True, "checks": [{"name": "key_present", "status": "ok"},
                                       {"name": "tool_calls", "status": "ok"}]}
    ctx = Ctx(qualify=qualify)
    r = cm.run("drone", "use anthropic claude-fast", ctx)
    assert calls == [1] and ctx.set_calls == [("anthropic", "claude-fast")]
    t = r["text"]
    assert "Worker drone is now Claude Fast (anthropic)" in t
    assert "✓ key_present" in t and "Ready." in t
    assert "/drone setup" not in t


def test_drone_use_reports_not_ready():
    ctx = Ctx(qualify=lambda: {"ok": False, "remedy": "Add a key.",
                               "checks": [{"name": "key_present", "status": "fail"}]})
    t = cm.run("drone", "use anthropic claude-fast", ctx)["text"]
    assert "✗ key_present" in t and "Not ready: Add a key." in t


def test_drone_use_without_qualify_points_to_setup():
    t = cm.run("drone", "use anthropic claude-fast", Ctx())["text"]
    assert "Run /drone setup to check it." in t


# ── §5 slot names ──────────────────────────────────────────────────────────

def test_google_drone_looks_up_the_gemini_slot(tmp_path):
    from harness import drone_service as ds, drone_setup, drone_room
    asked = []
    def key_for(slot):
        asked.append(slot)
        return {"key": "AIza", "base_url": None}
    def handler(req):
        return httpx.Response(200, json={"data": [{"id": "models/g-pro"}]})
    data = tmp_path / "d"; data.mkdir()
    ds.configure(data, key_for, platform="linux", home=str(tmp_path),
                 transport=httpx.MockTransport(handler),
                 sandbox_override={"available": True, "kind": "bwrap", "reason": "", "remedy": ""})
    try:
        drone_setup.QualificationStore(data / "drone_state.json").select("google", "g-pro")
        rep = ds.qualify(trial=False)
        assert asked and set(asked) == {"gemini"}
        assert not any(c["name"] == "key_present" and c["status"] == "fail" for c in rep["checks"])
    finally:
        ds.configure(None, lambda s: None)
    assert drone_room.base_url_for("google", {}) == drone_room.base_url_for("gemini", {})


# ── §2 + §6 routes and the page ────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    from harness import local_keyring as lk
    from tower.app import create_tower
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    lk.save(tmp_path / ".env", {"openai": {"key": "sk-initial"}, "_active": "openai"})
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def test_test_route_records_and_api_keys_reports(client, monkeypatch):
    c, root = client
    monkeypatch.setattr(kh, "probe", lambda slot, entry, transport=None: ("failed", "OpenAI rejected the key."))
    r = c.post("/api/keys/openai/test")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.json["status"] == "failed" and r.json["slot"] == "openai" and r.json["checked"]
    assert "sk-initial" not in r.get_data(as_text=True)
    h = c.get("/api/keys").json["health"]
    assert h["openai"]["status"] == "failed"
    assert c.post("/api/keys/mistral/test").status_code == 404


def test_saving_or_removing_a_key_clears_its_health(client, monkeypatch):
    from unittest.mock import MagicMock, patch
    c, root = client
    kh.record(root, "openai", "failed", "x")
    with patch("httpx.get", return_value=MagicMock(status_code=200)):
        assert c.post("/api/keys", json={"id": "openai", "key": "sk-new"}).status_code == 200
    assert kh.status(root, "openai") is None
    kh.record(root, "openai", "failed", "x")
    assert c.delete("/api/keys/openai").status_code == 200
    assert kh.status(root, "openai") is None


def test_keys_page_wears_the_aedelgard_cloth(client):
    c, _ = client
    html = c.get("/keys").get_data(as_text=True)
    assert "#e8b878" in html and "Schibsted Grotesk" in html
    assert "logo-mark.svg" in html and "Aedelgard" in html
    assert "#0b0d12" not in html and "#141823" not in html
    assert "data-test-slot" in html and "/test" in html and "flagged" in html


def test_chat_renders_attention_rows():
    html = Path("tower/templates/chat.html").read_text(encoding="utf-8")
    assert ".cmd-opt.attention" in html and "attention" in html
