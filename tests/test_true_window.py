"""THE TRUE WINDOW (v0.25.30) — the context gauge must trust the live
catalogue's real context_window, not just the tiny hand-maintained override
table in harness/agent.py.

Field wound (2026-08-29): "I switched to Fable and it still
says 200k tokens." Not a stale-cache bug — every switch handler WAS calling
_resolve_context_window(mid) fresh — but that function only recognizes a
handful of override IDs (harness/agent.py CONTEXT_WINDOW_OVERRIDES) and
silently defaults everything else, including Fable, to 200k. Meanwhile
Palantír's own /models catalogue already carries each model's real
context_window (used to build the "1M context" notes) — it was computed
into ctx_str and then thrown away before reaching the switch logic.

The fix: carry context_window through in _load_palantir_models()'s per-model
dict, and prefer it (via _resolve_context_window_for_ui) over the static
table at every point agent.context_window is set — cold boot and every
subsequent switch.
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
        {"id": "claude-fable-5", "display_name": "Fable 5", "provider": "anthropic",
         "tier": "fast-flagship", "context_window": 1_000_000,
         "cost": {"input_per_1m": 3}},
        {"id": "claude-sonnet-5", "display_name": "Sonnet 5", "provider": "anthropic",
         "tier": "fast-flagship", "context_window": 200_000,
         "cost": {"input_per_1m": 3}},
    ]
}


def _agent(model="claude-sonnet-5", cfg_dir=None):
    import tempfile
    class _A:
        pass
    a = _A()
    a.model = model
    a.provider = MagicMock(name="anthropic")
    a.provider.name = "anthropic"
    a.memory = MagicMock()
    a.memory.config_dir = str(cfg_dir or tempfile.mkdtemp(prefix="aed_truewin_"))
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


def test_catalogue_context_window_survives_into_models_payload():
    agent = _agent()
    with patch("urllib.request.urlopen", return_value=_FakeResp(_CATALOGUE)):
        with patch("harness.melious_discovery.load_cache", return_value=[]):
            from tower.app import create_tower
            create_tower(agent=agent, scheduler=None)
    client = _client(_agent())
    d = client.get("/api/model").get_json()
    fable = next(m for m in d["models"] if m["id"] == "claude-fable-5")
    assert fable["context_window"] == 1_000_000


def test_switching_to_uncatalogued_override_model_uses_true_window(tmp_path, monkeypatch):
    # Boots on sonnet-5 (200k in the fake catalogue), switches to fable-5
    # (1M in the fake catalogue, absent from harness/agent.py's static
    # override table) — the gauge must reflect 1M, not the 200k default.
    # 2026-10-14: this test once passed only by borrowing the LIVE body's
    # keyring (inherited AEDELGARD_DOTENV) and rewrote it to Fable. It now
    # owns a decoy ring; a switch must never touch a real one.
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    from harness import local_keyring as lk
    lk.save(tmp_path / ".env", {"anthropic": {"key": "sk-ant-decoy", "model": "claude-sonnet-5"},
                                "_active": "anthropic"})
    monkeypatch.setattr("harness.providers.make_provider", lambda vendor: MagicMock(name=vendor))
    agent = _agent(model="claude-sonnet-5")
    client = _client(agent)
    assert agent.context_window == 200_000  # cold-boot resolve, sonnet side

    r = client.post("/api/model", json={"id": "claude-fable-5"})
    assert r.get_json()["ok"] is True
    assert agent.context_window == 1_000_000, (
        "Fable's real 1M window (from the live catalogue) must win over "
        "harness/agent.py's static 200k default for unlisted models"
    )


def test_model_absent_from_catalogue_falls_back_to_static_table():
    # A model neither in the fake catalogue's per-model context_window nor
    # in CONTEXT_WINDOW_OVERRIDES still resolves — to the honest default,
    # not a crash.
    from tower.app import create_tower
    # 2026-09-06: claude-sonnet-5 joined CONTEXT_WINDOW_OVERRIDES (1M, per
    # Anthropic's own max_input_tokens) — use a model genuinely in neither table.
    agent = _agent(model="claude-example-0")
    with patch("urllib.request.urlopen", side_effect=OSError("no net")):
        with patch("harness.melious_discovery.load_cache", return_value=[]):
            create_tower(agent=agent, scheduler=None)
    assert agent.context_window == 200_000
