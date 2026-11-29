"""THE COMMON TONGUE, CT2a (SPEC_common_tongue.md 'Doors'): the web chat reads
the command list from the server and runs commands through the one registry.
No real keys, no network. Written first, by the planner."""
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import commands as cm
from tower.app import create_tower

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def setup(monkeypatch, tmp_path):
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    catalogue = {"models": [
        {"id": "large-fixture", "provider": "local", "context_window": 1000000, "tier": "flagship"},
        {"id": "small-fixture", "provider": "local", "context_window": 32000, "tier": "fast"},
        {"id": "remote-fixture", "provider": "anthropic", "context_window": 200000, "tier": "flagship"},
        {"id": "gem-fixture", "provider": "google", "context_window": 1000000, "tier": "flagship"}]}
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "local")
    for v in ("AGENT_HISTORY_TOKEN_BUDGET", "ANTHROPIC_API_KEY", "AEDELGARD_AEDK", "OPENAI_API_KEY",
              "GEMINI_API_KEY", "MISTRAL_API_KEY", "BERGET_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    from harness import local_keyring as lk
    lk.save(tmp_path / ".env", {"local": {"base_url": "http://localhost:11434/v1", "model": "small-fixture"},
                                "_active": "local"})
    monkeypatch.setattr("harness.providers.make_provider", lambda vendor: SimpleNamespace(name=vendor))
    agent = SimpleNamespace(model="small-fixture", provider=SimpleNamespace(name="local"),
                            context_window=1000000, history_token_budget=150000)
    app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), agent


def _run(client, name, args=""):
    r = client.post("/api/commands/run", json={"name": name, "args": args})
    assert r.status_code == 200, r.data
    return r.get_json()


def test_list_is_the_registry(setup):
    client, _ = setup
    j = client.get("/api/commands").get_json()
    assert j["commands"] == cm.describe(cm.registry())
    assert j["hash"] == cm.registry_hash(cm.registry())


def test_model_offers_only_held_providers(setup):
    client, _ = setup
    r = _run(client, "model")
    assert r["kind"] == "choice"
    assert [o["value"] for o in r["options"]] == ["model local", "model add"]   # SPEC_guides §3.3
    assert "current" in r["options"][0]["hint"]


def test_model_lists_provider_models_and_marks_current(setup):
    client, _ = setup
    r = _run(client, "model", "local")
    assert [o["value"] for o in r["options"]] == ["model local large-fixture", "model local small-fixture"]
    assert "current" in r["options"][1]["hint"]


def test_model_unheld_provider_points_to_keys(setup):
    client, agent = setup
    r = _run(client, "model", "anthropic remote-fixture")
    assert r["kind"] == "text" and "Keys in the app" in r["text"]
    assert agent.model == "small-fixture"


def test_model_switch_goes_through_the_one_switch_path(setup, tmp_path):
    client, agent = setup
    r = _run(client, "/model", "local large-fixture")
    assert r["kind"] == "text" and "large-fixture" in r["text"]
    assert agent.model == "large-fixture"
    # the same persistence /api/model performs
    assert client.get("/api/model").get_json()["current"] == "large-fixture"


def test_unknown_command(setup):
    client, _ = setup
    r = _run(client, "frobnicate")
    assert r["kind"] == "unknown"


def test_supreme_without_task_is_usage(setup):
    client, _ = setup
    r = _run(client, "supreme", "")
    assert r["kind"] == "text" and "/supreme" in r["text"]


def test_drone_answers(setup):
    client, _ = setup
    r = _run(client, "drone")
    assert r["kind"] in ("choice", "text")
    r = _run(client, "drone", "status")
    assert r["kind"] == "text" and r["text"]


def test_bad_body_is_400(setup):
    client, _ = setup
    assert client.post("/api/commands/run", json={"args": "x"}).status_code == 400
    assert client.post("/api/commands/run", data="nope", content_type="text/plain").status_code == 400


def test_cross_site_post_is_refused(setup):
    client, _ = setup
    r = client.post("/api/commands/run", json={"name": "status", "args": ""},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_web_picker_reads_the_server_list():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "/api/commands" in html
    assert "{cmd:'/supreme'" not in html     # the hardcoded list is gone
    assert "/api/commands/run" in html          # unknown-to-the-browser commands run on the server


def _hold_gemini(tmp_path):
    from harness import local_keyring as lk
    lk.save(tmp_path / ".env", {"local": {"base_url": "http://localhost:11434/v1", "model": "small-fixture"},
                                "gemini": {"key": "AIza-test"}, "_active": "local"})


def test_supreme_route_hands_the_registry_slot_to_the_planner(setup, tmp_path, monkeypatch):
    """Palantír speaks 'google'; the provider seam speaks 'gemini'. /api/supreme and
    the /supreme command must both translate before calling the planner."""
    client, agent = setup
    _hold_gemini(tmp_path)
    agent.memory = SimpleNamespace(build_stable_text=lambda: "", config_dir=str(tmp_path))
    agent.conversations = {}
    seen = []
    monkeypatch.setattr("harness.agent._query_aedelsten",
                        lambda **kw: seen.append(("q", kw["providers"])) or
                        [{"id": "gem-fixture", "provider": "google"}])

    async def fake_planner(task, api_key, **kw):
        seen.append(("plan", kw.get("provider"), kw.get("model")))
        return "THE PLAN", kw.get("model")
    monkeypatch.setattr("harness.agent.call_planner", fake_planner)
    j = client.post("/api/supreme", json={"task": "x"}).get_json()
    assert j["ok"] and j["model"] == "gem-fixture"
    assert ("plan", "gemini", "gem-fixture") in seen
    assert any(e[0] == "q" and "google" in e[1].split(",") for e in seen)
    seen.clear()
    r = _run(client, "supreme", "x")
    assert "THE PLAN" in r["text"]
    assert ("plan", "gemini", "gem-fixture") in seen
