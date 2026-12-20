"""A local model is a first-class brain and drone (2026-12-19).

Pins the gaps closed for "talk privately with any AI":
  1. A local brain never falls back to a cloud provider: no derived ladder,
     and a chain stored under an earlier cloud brain is not honoured.
  2. A local drone (keyless) qualifies and is reported as local, not as an
     unknown model that invites a cloud pick.
  3. A local brain's context window is the one the server actually serves
     (Ollama's 4k default included), not the 200k guess.
  4. Whether the mind is fully local, and where each part runs.
  5. Setup offers Local first and lists the models the local server holds.
"""
import sys

import httpx
import pytest
from tests.test_drone_service import shim_runtime

from harness import drone_service as ds
from harness import drone_setup, fallback_ladder, local_mind, local_window

CLOUD_AND_LOCAL = {
    "_active": "local",
    "local": {"base_url": "http://localhost:11434/v1", "model": "llama3.2"},
    "anthropic": {"key": "k", "model": "claude-fable-5-1"},
    "openai": {"key": "k", "model": "gpt-6.1-terra"},
}


# ── 1. no cloud fallback under a local brain ───────────────────────────

def test_a_local_brain_gets_no_ladder():
    assert fallback_ladder.derive(CLOUD_AND_LOCAL, "local") == ""


def test_boot_ignores_a_cloud_chain_stored_before_the_switch_to_local(tmp_path):
    from harness import local_keyring as lk
    lk.save(tmp_path / ".env", dict(CLOUD_AND_LOCAL, _model_fallbacks="anthropic:claude-fable-5-1"))
    env = {}
    assert lk.hydrate_startup(tmp_path / ".env", env)
    assert env["AGENT_PROVIDER"] == "local"
    assert env["AGENT_MODEL_FALLBACKS"] == ""


def test_cloud_ring_hydration_clears_the_chain_for_a_local_brain():
    from harness import keyring as kr
    env = {"AGENT_MODEL_FALLBACKS": "openai:gpt-6.1-terra"}
    kr.hydrate_process_env(dict(CLOUD_AND_LOCAL, _model_fallbacks="anthropic:x"), env)
    assert env["AGENT_PROVIDER"] == "local"
    assert env["AGENT_MODEL_FALLBACKS"] == ""


# ── 2. the local drone ─────────────────────────────────────────────────

def test_credential_ready_needs_no_key_for_local():
    assert drone_setup.credential_ready("local", {"model": "qwen3"})
    assert not drone_setup.credential_ready("local", {})
    assert not drone_setup.credential_ready("openai", {"model": "m"})
    assert drone_setup.credential_ready("openai", {"key": "k"})


def _local_provider(request):
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "qwen3"}]})
    msg = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c0", "type": "function",
         "function": {"name": "add", "arguments": '{"a": 2, "b": 3}'}}]}
    return httpx.Response(200, json={"choices": [{"message": msg}]})


def test_a_keyless_local_drone_qualifies(tmp_path):
    seen = []

    def transport(request):
        seen.append(str(request.url))
        return _local_provider(request)

    data = tmp_path / "data"
    data.mkdir()
    ds.configure(data, lambda s: {"model": "qwen3"} if s == "local" else None,
                 platform="linux", home=str(tmp_path / "home"),
                 transport=httpx.MockTransport(transport),
                 sandbox_override={"available": True, "kind": "bwrap", "reason": "", "remedy": ""})
    try:
        drone_setup.QualificationStore(data / "drone_state.json").select("local", "qwen3")
        if sys.platform != "win32":
            shim_runtime(data)
        r = ds.qualify(trial=False)
        assert r["ok"] is True, r
        st = ds.state()
        assert st["keyed"] is True and st["health"] == "local"
        assert ds.selected_endpoint() == ("local", "http://localhost:11434/v1")
        assert seen and all(u.startswith("http://localhost:11434/v1/") for u in seen)
    finally:
        ds.configure(None, lambda s: None)


# ── 3. the served window ───────────────────────────────────────────────

def _client(routes):
    def handler(request):
        key = (request.method, request.url.path)
        if key in routes:
            return httpx.Response(200, json=routes[key])
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _fresh_cache():
    local_window._cache.clear()
    yield
    local_window._cache.clear()


def test_ollama_states_its_serving_window():
    c = _client({("POST", "/api/show"): {"serving_context_length": 65536}})
    assert local_window.served_window("qwen3", "http://localhost:11434/v1", client=c) == 65536


def test_ollama_loaded_model_window_from_ps():
    c = _client({("POST", "/api/show"): {"model_info": {}},
                 ("GET", "/api/ps"): {"models": [{"name": "qwen3:latest", "context_length": 32768}]}})
    assert local_window.served_window("qwen3", "http://localhost:11434/v1", client=c) == 32768


def test_an_ollama_that_says_nothing_serves_its_default():
    c = _client({("POST", "/api/show"): {"model_info": {}}, ("GET", "/api/ps"): {"models": []}})
    assert local_window.served_window("qwen3", "http://localhost:11434/v1", client=c) == 4096


def test_vllm_window_from_models():
    c = _client({("GET", "/v1/models"): {"data": [{"id": "Qwen/Qwen3-32B", "max_model_len": 40960}]}})
    assert local_window.served_window("Qwen/Qwen3-32B", "http://10.0.0.5:8000/v1", client=c) == 40960


def test_a_silent_server_leaves_the_window_to_the_caller():
    assert local_window.served_window("x", "http://localhost:9/v1", client=_client({})) is None


def test_the_agent_asks_the_local_server(monkeypatch):
    from harness import agent
    monkeypatch.delenv("AGENT_CONTEXT_WINDOW", raising=False)
    monkeypatch.setattr(local_window, "served_window", lambda model, base=None, client=None: 4096)
    assert agent._resolve_context_window("llama3.2", "local") == 4096
    # Other brains are untouched.
    assert agent._resolve_context_window("claude-sonnet-5", "anthropic") == 1_000_000


# ── 4. fully local, said plainly ───────────────────────────────────────

@pytest.mark.parametrize("url,where", [
    ("http://localhost:11434/v1", "this computer"),
    ("http://127.0.0.1:1234/v1", "this computer"),
    ("http://[::1]:8000/v1", "this computer"),
    ("http://192.168.1.20:11434/v1", "your network"),
    ("http://gpu-box.local:8000/v1", "your network"),
    ("https://my-gpu.example.com/v1", None),
])
def test_place(url, where):
    assert local_mind.place(url) == where


def test_verdict():
    v = local_mind.verdict("local", "http://localhost:11434/v1")
    assert v == {"fully_local": True, "brain": "this computer", "drone": None, "leaves": []}
    v = local_mind.verdict("local", "http://localhost:11434/v1", ("berget", "https://api.berget.ai/v1"))
    assert v["fully_local"] is False and v["leaves"] == ["Drone: berget"]
    v = local_mind.verdict("anthropic", None, ("local", "http://localhost:11434/v1"))
    assert v["fully_local"] is False and v["leaves"] == ["Brain: anthropic"]
    assert v["drone"] == "this computer"
    # A ladder is a cloud way out, even with a local primary.
    assert local_mind.verdict("fallback", "http://localhost:11434/v1")["fully_local"] is False


# ── 5. setup ───────────────────────────────────────────────────────────

def _app(tmp_path, monkeypatch):
    from tower.app import create_tower
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AEDELGARD_OFFLINE", "1")
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_setup_offers_local_first(tmp_path, monkeypatch):
    providers = _app(tmp_path, monkeypatch).get("/api/setup/aedelsten").get_json()["providers"]
    assert providers[0]["id"] == "local"
    assert "64k" in providers[0]["help_text"]


def test_setup_lists_the_models_the_local_server_holds(tmp_path, monkeypatch):
    from unittest.mock import MagicMock, patch
    client = _app(tmp_path, monkeypatch)
    resp = MagicMock(status_code=200, json=lambda: {"data": [{"id": "qwen3"}, {"id": "gemma4"}]})
    with patch("httpx.get", return_value=resp) as get:
        j = client.get("/api/setup/local-models?base_url=http://localhost:11434/v1").get_json()
    assert j["models"] == ["gemma4", "qwen3"]
    assert get.call_args[0][0] == "http://localhost:11434/v1/models"
    with patch("httpx.get", side_effect=httpx.ConnectError("down")):
        j = client.get("/api/setup/local-models?base_url=http://localhost:11434/v1").get_json()
    assert j["models"] == [] and "No server answered" in j["error"]
    assert client.get("/api/setup/local-models?base_url=file:///etc").status_code == 400


# ── 6. personas on a local brain ───────────────────────────────────────

def test_a_local_brain_is_not_asked_the_persona_cost_waiver(tmp_path):
    from harness import soul_gallery
    g = soul_gallery.gallery(tmp_path / "config", tmp_path)
    assert g["waiver_signed"] is None and g["waiver_text"]
    local = soul_gallery.waive_for_local(dict(g), True)
    assert local["waiver_signed"] and local["waiver_text"] == []
    # Nothing is written: a paid brain later still meets the waiver.
    assert soul_gallery.waiver_signed(tmp_path / "config") is None
    assert soul_gallery.waive_for_local(dict(g), False)["waiver_text"] == g["waiver_text"]
