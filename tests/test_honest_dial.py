"""THE HONEST DIAL (2026-08-29) — Palantír's caching + reasoning_effort
fields must survive into /api/model, not be discarded like context_window
was before THE TRUE WINDOW fix (test_true_window.py).

Field wound (2026-08-29): "no false parity" for OpenAI's
reasoning_effort was correct in isolation, but the catalogue-level and
cache-panel-level honesty were both still missing — OpenAI had ZERO active
models in Palantír (a wiring gap upstream of any of this), Bedrock's cache
panel said "warming" forever for a brain that structurally never caches
under BedrockNovaProvider, and Gemini's real explicit-cache API was silently
conflated with "not caching at all". This test guards the harness-side wire:
Palantír says it, the picker's /api/model payload must carry it verbatim.
"""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class _FakeResp:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_CATALOGUE = {
    "models": [
        {"id": "claude-sonnet-5", "display_name": "Sonnet 5", "provider": "anthropic",
         "tier": "fast-flagship", "context_window": 200_000,
         "cost": {"input_per_1m": 3}, "caching": "automatic",
         "reasoning_effort": None},
        {"id": "amazon.nova-pro-v1:0", "display_name": "Nova Pro", "provider": "bedrock",
         "tier": "fast-flagship", "context_window": 300_000,
         "cost": {"input_per_1m": 1}, "caching": "none",
         "reasoning_effort": None},
        {"id": "gemini-2.5-pro", "display_name": "Gemini 2.5 Pro", "provider": "google",
         "tier": "flagship", "context_window": 1_000_000,
         "cost": {"input_per_1m": 2}, "caching": "explicit_unwired",
         "reasoning_effort": None},
        {"id": "gpt-5.6-sol", "display_name": "GPT-5.6 Sol", "provider": "openai",
         "tier": "flagship", "context_window": 200_000,
         "cost": {"input_per_1m": 5}, "caching": "automatic",
         "reasoning_effort": ["minimal", "low", "medium", "high"]},
    ]
}


def _agent(model="claude-sonnet-5"):
    class _A:
        pass
    a = _A()
    a.model = model
    a.provider = MagicMock(name="anthropic")
    a.provider.name = "anthropic"
    a.memory = MagicMock()
    a.memory.config_dir = str(Path(__file__).resolve().parent / "_tmpcfg_honestdial")
    Path(a.memory.config_dir).mkdir(exist_ok=True)
    a.context_window = 200_000
    a.history_token_budget = None
    a.history_max_messages = None
    return a


def _client(agent):
    with patch("urllib.request.urlopen", return_value=_FakeResp(_CATALOGUE)):
        with patch("harness.melious_discovery.load_cache", return_value=[]):
            from tower.app import create_tower
            app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_caching_field_survives_per_provider():
    client = _client(_agent())
    with patch("urllib.request.urlopen", return_value=_FakeResp(_CATALOGUE)):
        d = client.get("/api/model").get_json()
    by_id = {m["id"]: m for m in d["models"]}
    assert by_id["claude-sonnet-5"]["caching"] == "automatic"
    assert by_id["amazon.nova-pro-v1:0"]["caching"] == "none"
    assert by_id["gemini-2.5-pro"]["caching"] == "explicit_unwired"
    assert by_id["gpt-5.6-sol"]["caching"] == "automatic"


def test_reasoning_effort_field_survives_only_where_real():
    client = _client(_agent())
    with patch("urllib.request.urlopen", return_value=_FakeResp(_CATALOGUE)):
        d = client.get("/api/model").get_json()
    by_id = {m["id"]: m for m in d["models"]}
    assert by_id["gpt-5.6-sol"]["reasoning_effort"] == [
        "minimal", "low", "medium", "high"]
    # Claude's continuous thinking budget is a DIFFERENT mechanism — must
    # stay null here, never folded into the discrete-tier field.
    assert by_id["claude-sonnet-5"]["reasoning_effort"] is None
    assert by_id["amazon.nova-pro-v1:0"]["reasoning_effort"] is None


def test_hardcoded_fallback_models_degrade_to_null_not_crash(tmp_path, monkeypatch):
    """When Palantír is unreachable, the hand-maintained MODELS fallback has
    no caching/reasoning_effort keys at all — /api/model must still resolve
    (missing key -> None), never 500.

    Isolation (2026-10-13): the earlier tests in this file write the
    Palantír catalogue cache beside AEDELGARD_DOTENV; "unreachable" is only
    honest against a COLD cache, so this test gets its own empty dotenv dir.
    """
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    from tower.app import create_tower
    agent = _agent()
    with patch("urllib.request.urlopen", side_effect=OSError("no net")):
        with patch("harness.melious_discovery.load_cache", return_value=[]):
            app = create_tower(agent=agent, scheduler=None)
            app.config["TESTING"] = True
            client = app.test_client()
            d = client.get("/api/model").get_json()
    assert d["models"], "hardcoded fallback list must still populate"
    for m in d["models"]:
        assert m.get("caching") is None
        assert m.get("reasoning_effort") is None
