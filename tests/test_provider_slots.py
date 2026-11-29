"""Provider slots follow Aedelsten (docs/SPEC_provider_slots.md)."""
import json

import httpx
import pytest

from harness import keyring as kr
from harness import provider_table as pt

ACME = {"id": "acme", "slot": "acme", "display_name": "Acme", "dialect": "openai",
        "base_url": "https://api.acme.test/v1", "auth": "api_key", "key_prefix": [],
        "connectable": True, "models_active": 3}
PAYLOAD = {"providers": [
    {"id": "anthropic", "slot": "anthropic", "display_name": "Anthropic", "dialect": "anthropic",
     "base_url": "https://api.anthropic.com", "auth": "api_key", "key_prefix": ["sk-ant-"],
     "connectable": True, "models_active": 9},
    {"id": "bedrock", "slot": "bedrock", "display_name": "Bedrock", "dialect": "bedrock",
     "base_url": None, "auth": "aws", "key_prefix": [], "connectable": True, "models_active": 37},
    {"id": "xai", "slot": "xai", "display_name": "xai", "dialect": None, "base_url": None,
     "auth": "api_key", "key_prefix": [], "connectable": False, "models_active": 1},
    ACME,
]}

PINNED = ("anthropic", "gemini", "openai", "mistral", "berget", "nebius")


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    for v in ("ACME_API_KEY", "ACME_MODEL", "ACME_BASE_URL", "NEBIUS_API_KEY",
              "NEBIUS_MODEL", "NEBIUS_BASE_URL"):
        monkeypatch.delenv(v, raising=False)


def _dotenv(tmp_path):
    return tmp_path / ".env"


# ── the table ──────────────────────────────────────────────────────────────

def test_pinned_order_and_nebius_is_in():
    assert tuple(r["slot"] for r in pt.PINNED) == PINNED
    neb = [r for r in pt.PINNED if r["slot"] == "nebius"][0]
    assert neb["dialect"] == "openai"
    assert neb["base_url"] == "https://api.studio.nebius.ai/v1"
    assert neb["label"]


def test_keyring_constant_is_pinned_plus_body_only():
    assert kr.PROVIDER_SLOTS == PINNED + ("local", "custom")
    assert pt.BODY_ONLY == ("local", "custom")


def test_env_names_one_rule():
    assert pt.env_names("nebius") == ("NEBIUS_API_KEY", "NEBIUS_MODEL", "NEBIUS_BASE_URL")
    assert pt.env_names("gemini") == ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_BASE_URL")


def test_from_aedelsten_keeps_only_connectable_key_providers():
    rows = pt.from_aedelsten(PAYLOAD)
    slots = [r["slot"] for r in rows]
    assert "acme" in slots and "anthropic" in slots
    assert "bedrock" not in slots and "xai" not in slots
    acme = [r for r in rows if r["slot"] == "acme"][0]
    assert acme["base_url"] == "https://api.acme.test/v1" and acme["dialect"] == "openai"


@pytest.mark.parametrize("bad", [None, [], "x", {"providers": "x"}, {"providers": [1, None]}])
def test_from_aedelsten_malformed_is_empty(bad):
    assert pt.from_aedelsten(bad) == []


# ── slots() follows Aedelsten, offline-safe ────────────────────────────────

def test_slots_add_new_aedelsten_provider_between_pinned_and_body_only(tmp_path):
    s = pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    assert s == PINNED + ("acme", "local", "custom")
    cache = tmp_path / "aedelsten-providers.json"
    assert cache.exists() and json.loads(cache.read_text())["providers"]


def test_slots_offline_uses_the_cache(tmp_path):
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)

    def down():
        raise OSError("offline")
    assert "acme" in pt.slots(_dotenv(tmp_path), fetch=down)


def test_slots_offline_without_cache_is_pinned_only(tmp_path):
    def down():
        raise OSError("offline")
    assert pt.slots(_dotenv(tmp_path), fetch=down) == PINNED + ("local", "custom")


def test_slots_never_raise_on_garbage(tmp_path):
    (tmp_path / "aedelsten-providers.json").write_text("{not json")
    assert pt.slots(_dotenv(tmp_path), fetch=lambda: "garbage") == PINNED + ("local", "custom")


def test_row_reads_pinned_then_cache(tmp_path):
    assert pt.row("nebius", _dotenv(tmp_path))["base_url"] == "https://api.studio.nebius.ai/v1"
    assert pt.row("acme", _dotenv(tmp_path)) is None
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    assert pt.row("acme", _dotenv(tmp_path))["base_url"] == "https://api.acme.test/v1"
    assert pt.row("nope", _dotenv(tmp_path)) is None


def test_keyring_provider_slots_wraps_the_table(tmp_path):
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    s = kr.provider_slots(_dotenv(tmp_path))
    assert "nebius" in s and "local" in s


# ── the ring exports by rule, not by ladder ────────────────────────────────

def test_hydrate_nebius_brain():
    env = {}
    kr.hydrate_process_env({"_active": "nebius", "nebius": {"key": "nk", "model": "nm"}}, env)
    assert env["AGENT_PROVIDER"] == "nebius"
    assert env["NEBIUS_API_KEY"] == "nk" and env["NEBIUS_MODEL"] == "nm"


def test_hydrate_held_nebius_key_is_an_organ():
    env = {}
    kr.hydrate_process_env({"nebius": {"key": "nk"}}, env)
    assert env["AGENT_PROVIDER"] == "aedelgard"
    assert env["NEBIUS_API_KEY"] == "nk"


def test_hydrate_base_url_on_record_is_exported():
    env = {}
    kr.hydrate_process_env({"_active": "nebius",
                            "nebius": {"key": "nk", "base_url": "https://x.test/v1"}}, env)
    assert env["NEBIUS_BASE_URL"] == "https://x.test/v1"


def test_brain_env_lines_nebius_brain_writes_no_extra_keys_to_disk():
    # The .env on disk carries the brain's key and, as before, only the OpenAI organ.
    ring = {"_active": "nebius", "nebius": {"key": "nk", "model": "nm"},
            "mistral": {"key": "mk"}, "openai": {"key": "ok"}}
    lines = kr.brain_env_lines(ring, "aedk_x", "https://b.test")
    assert "AGENT_PROVIDER=nebius" in lines
    assert "NEBIUS_API_KEY=nk" in lines and "NEBIUS_MODEL=nm" in lines
    assert "OPENAI_API_KEY=ok" in lines
    assert not any(l.startswith("MISTRAL_API_KEY") for l in lines)
    assert "AEDELGARD_AEDK=aedk_x" in lines


def test_brain_env_lines_broker_keeps_the_openai_organ_only():
    ring = {"openai": {"key": "ok"}, "mistral": {"key": "mk"}, "nebius": {"key": "nk"}}
    lines = kr.brain_env_lines(ring, "aedk_x", "https://b.test")
    assert "AGENT_PROVIDER=aedelgard" in lines
    assert "OPENAI_API_KEY=ok" in lines
    assert not any(l.startswith(("MISTRAL_API_KEY", "NEBIUS_API_KEY")) for l in lines)


# ── review findings: no network on the hot path, a safe catalogue ──────────

def _boom():
    raise AssertionError("network must not be touched")


def test_default_slots_use_a_fresh_cache_without_network(tmp_path, monkeypatch):
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    monkeypatch.setattr(pt, "_default_fetch", _boom)
    assert "acme" in pt.slots(_dotenv(tmp_path))
    assert "acme" in kr.provider_slots(_dotenv(tmp_path))
    assert kr.active_brain({"_active": "acme", "acme": {"key": "ak"}}) == "acme"
    env = {}
    kr.hydrate_process_env({"_active": "acme", "acme": {"key": "ak"}}, env)
    assert env["ACME_API_KEY"] == "ak"


def test_default_slots_refetch_a_stale_cache(tmp_path, monkeypatch):
    import os, time
    pt.slots(_dotenv(tmp_path), fetch=lambda: {"providers": []})
    cache = tmp_path / "aedelsten-providers.json"
    (tmp_path / "aedelsten-providers.json").write_text(json.dumps({"providers": []}))
    old = time.time() - 7 * 3600
    os.utime(cache, (old, old))
    calls = []
    monkeypatch.setattr(pt, "_default_fetch", lambda: calls.append(1) or PAYLOAD)
    assert "acme" in pt.slots(_dotenv(tmp_path))
    assert calls == [1]


def test_default_slots_without_a_dotenv_never_touch_the_network(monkeypatch):
    monkeypatch.delenv("AEDELGARD_DOTENV", raising=False)
    monkeypatch.setattr(pt, "_default_fetch", _boom)
    assert pt.slots() == PINNED + ("local", "custom")


def test_a_bad_answer_never_overwrites_a_good_cache(tmp_path):
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    pt.slots(_dotenv(tmp_path), fetch=lambda: {"message": "Not Found"})
    pt.slots(_dotenv(tmp_path), fetch=lambda: {"providers": []})

    def down():
        raise OSError("offline")
    assert "acme" in pt.slots(_dotenv(tmp_path), fetch=down)


@pytest.mark.parametrize("slot", ["discord", "aedk", "edge", "elevenlabs", "local", "custom",
                                  "_active", "Bad", "a-b", "x" * 40, "1abc", ""])
def test_catalogue_cannot_claim_reserved_or_odd_slot_names(slot):
    bad = dict(ACME, slot=slot)
    assert pt.from_aedelsten({"providers": [bad]}) == []


@pytest.mark.parametrize("base", ["http://api.acme.test/v1", "ftp://x", "", None, "javascript:x"])
def test_catalogue_openai_rows_need_an_https_base(base):
    bad = dict(ACME, base_url=base)
    assert pt.from_aedelsten({"providers": [bad]}) == []


def test_active_brain_accepts_nebius():
    assert kr.active_brain({"_active": "nebius", "nebius": {"key": "nk"}}) == "nebius"


def test_active_brain_accepts_a_cached_aedelsten_slot(tmp_path):
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    assert kr.active_brain({"_active": "acme", "acme": {"key": "ak"}}) == "acme"


# ── providers: a catalogue slot thinks without a body release ──────────────

def test_make_provider_nebius_is_still_the_registered_class(monkeypatch):
    from harness import providers
    monkeypatch.setenv("NEBIUS_API_KEY", "nk")
    assert isinstance(providers.make_provider("nebius"), providers.NebiusProvider)


def test_make_provider_for_an_aedelsten_only_slot(tmp_path, monkeypatch):
    from harness import providers
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    monkeypatch.setenv("ACME_API_KEY", "ak")
    monkeypatch.setenv("ACME_MODEL", "acme-1")
    p = providers.make_provider("acme")
    assert isinstance(p, providers.OpenAIProvider)
    assert p.name == "acme"
    assert p.base_url.rstrip("/") == "https://api.acme.test/v1"


def test_make_provider_unknown_still_raises():
    from harness import providers
    with pytest.raises(ValueError):
        providers.make_provider("definitely-not-a-provider")


# ── the other lists ────────────────────────────────────────────────────────

def test_drone_and_council_know_nebius():
    from harness import council, drone_setup
    assert "nebius" in council.ADVISOR_SLOTS
    assert "nebius" in drone_setup._KEY_SLOTS


def _t(code, seen):
    def handler(request):
        seen.append(request)
        return httpx.Response(code, json={})
    return httpx.MockTransport(handler)


def test_key_health_probes_nebius_models_with_bearer():
    from harness import key_health as kh
    seen = []
    st, _ = kh.probe("nebius", {"key": "nk"}, transport=_t(200, seen))
    assert st == "ok"
    assert seen[0].url.host == "api.studio.nebius.ai" and seen[0].url.path == "/v1/models"
    assert seen[0].headers["authorization"] == "Bearer nk"


def test_key_health_probes_an_aedelsten_slot_from_its_row(tmp_path):
    from harness import key_health as kh
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    seen = []
    st, _ = kh.probe("acme", {"key": "ak"}, transport=_t(401, seen))
    assert st == "failed"
    assert seen[0].url.host == "api.acme.test"


# ── review 2: an offline body must not wait on Aedelsten every call ────────

def test_offline_body_without_cache_backs_off(tmp_path, monkeypatch):
    calls = []

    def down():
        calls.append(1)
        raise OSError("offline")
    monkeypatch.setattr(pt, "_default_fetch", down)
    for _ in range(3):
        assert pt.slots(_dotenv(tmp_path)) == PINNED + ("local", "custom")
    assert calls == [1]


def test_stale_cache_and_down_keeps_the_cache_and_backs_off(tmp_path, monkeypatch):
    import os, time
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    cache = tmp_path / "aedelsten-providers.json"
    old = time.time() - 7 * 3600
    os.utime(cache, (old, old))
    calls = []

    def down():
        calls.append(1)
        raise OSError("offline")
    monkeypatch.setattr(pt, "_default_fetch", down)
    for _ in range(3):
        assert "acme" in pt.slots(_dotenv(tmp_path))
    assert calls == [1]


def test_an_empty_answer_falls_back_to_the_cache(tmp_path):
    pt.slots(_dotenv(tmp_path), fetch=lambda: PAYLOAD)
    assert "acme" in pt.slots(_dotenv(tmp_path), fetch=lambda: {"providers": []})


# ── live twin finding: the /keys catalogue was a third hand-typed list ─────

def test_complete_manifest_adds_every_provider_slot():
    base = dict(kr._FALLBACK_MANIFEST)
    before = json.dumps(kr._FALLBACK_MANIFEST, sort_keys=True)
    m = kr.complete_manifest(base)
    ids = [c["id"] for c in m["provider_keys"]]
    assert "nebius" in ids
    neb = [c for c in m["provider_keys"] if c["id"] == "nebius"][0]
    assert neb["status"] == "live" and neb["label"]
    assert ids.count("anthropic") == 1
    assert "local" not in ids or "local" in [c["id"] for c in kr._FALLBACK_MANIFEST["provider_keys"]]
    assert json.dumps(kr._FALLBACK_MANIFEST, sort_keys=True) == before


def test_complete_manifest_keeps_existing_entries_untouched():
    m = kr.complete_manifest({"provider_keys": [{"id": "nebius", "label": "Mine", "status": "soon"}]})
    neb = [c for c in m["provider_keys"] if c["id"] == "nebius"]
    assert neb == [{"id": "nebius", "label": "Mine", "status": "soon"}]


@pytest.fixture
def keys_client(tmp_path, monkeypatch):
    from unittest.mock import patch  # noqa: F401
    from tower.app import create_tower
    from harness import local_keyring as lk
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    monkeypatch.setattr(pt, "_default_fetch", lambda: (_ for _ in ()).throw(OSError("offline")))
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    lk.save(tmp_path / ".env", {"openai": {"key": "sk-initial"}, "_active": "openai"})
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def test_route_accepts_a_nebius_key(keys_client):
    from unittest.mock import patch
    c, root = keys_client
    with patch("harness.key_health.probe", return_value=("ok", "")):
        r = c.post("/api/keys", json={"id": "nebius", "key": "synthetic-nebius-key"})
    assert r.status_code == 200, r.json
    assert c.get("/api/keys").json["slots"]["nebius"]["present"] is True
    assert "synthetic-nebius-key" not in (root / ".env").read_text() if (root / ".env").exists() else True


def test_route_refuses_a_rejected_nebius_key(keys_client):
    from unittest.mock import patch
    c, _ = keys_client
    with patch("harness.key_health.probe",
               return_value=("failed", "Nebius rejected that key (invalid or revoked).")):
        r = c.post("/api/keys", json={"id": "nebius", "key": "synthetic-dead-key"})
    assert r.status_code == 400
    assert "Nebius rejected" in r.json["error"]
