"""THE MODEL PREFLIGHT — wiring (docs/SPEC_model_preflight.md, 2026-10-27).

The switch path (tower/app.py _switch_model, shared by the Tower and the
channel /model command) must run the preflight BEFORE it persists or activates:
a text-only pick while images are waiting is refused, ring and live brain
untouched. This drives the real tower app against a decoy ring.
"""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest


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
        {"id": "nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B", "display_name": "Nemotron Nano",
         "provider": "nebius", "tier": "fast", "context_window": 128000,
         "capability_profile": ["speed", "tool_use"], "features": ["tool_use", "streaming"]},
        {"id": "deepseek-ai/DeepSeek-V4.1-Flash", "display_name": "DeepSeek V4.1 Flash",
         "provider": "nebius", "tier": "fast", "context_window": 128000,
         "capability_profile": ["speed", "tool_use"], "features": ["tool_use", "streaming", "vision"]},
    ]
}


def _agent(model="deepseek-ai/DeepSeek-V4.1-Flash", images_waiting=False):
    class _A:
        pass
    a = _A()
    a.model = model
    a.provider = MagicMock(name="nebius")
    a.provider.name = "nebius"
    a.provider._supports_vision_for = lambda mid: ("deepseek" in (mid or "").lower())
    a.memory = MagicMock()
    a.memory.config_dir = tempfile.mkdtemp(prefix="aed_mp_")
    a.context_window = 128000
    a.history_token_budget = None
    a.history_max_messages = None
    a._running_turns = set()
    # a live conversation with (or without) a waiting screenshot
    if images_waiting:
        a.conversations = {"discord": [
            {"role": "user", "content": [
                {"type": "text", "text": "see this"},
                {"type": "image", "source": {"type": "base64", "data": "x"}},
            ]},
        ]}
    else:
        a.conversations = {"discord": [{"role": "user", "content": "plain text"}]}
    return a


def _client(tmp_path, monkeypatch, agent):
    from harness import local_keyring as lk
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    lk.save(tmp_path / ".env", {
        "nebius": {"key": "nb-decoy", "model": "deepseek-ai/DeepSeek-V4.1-Flash"},
        "_active": "nebius",
    })
    monkeypatch.setattr("harness.providers.make_provider", lambda vendor: agent.provider)
    with patch("urllib.request.urlopen", return_value=_FakeResp(_CATALOGUE)):
        with patch("harness.melious_discovery.load_cache", return_value=[]):
            from tower.app import create_tower
            app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def _ring_model(tmp_path):
    from harness import local_keyring as lk
    return (lk.load(tmp_path / ".env").get("nebius") or {}).get("model")


def test_text_only_pick_with_images_waiting_is_refused(tmp_path, monkeypatch):
    agent = _agent(images_waiting=True)
    client = _client(tmp_path, monkeypatch, agent)
    r = client.post("/api/model", json={"id": "nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B",
                                        "provider": "nebius"})
    assert r.status_code == 422, r.get_json()
    body = r.get_json()
    assert body["ok"] is False and body["reason"] == "vision"
    # NOT persisted, NOT activated (fail closed)
    assert _ring_model(tmp_path) == "deepseek-ai/DeepSeek-V4.1-Flash"
    assert agent.model == "deepseek-ai/DeepSeek-V4.1-Flash"
    # offers a vision-capable alternative on the same provider
    assert "deepseek-ai/DeepSeek-V4.1-Flash" in body.get("alternatives", [])


def test_text_only_pick_without_images_is_allowed(tmp_path, monkeypatch):
    agent = _agent(images_waiting=False)
    client = _client(tmp_path, monkeypatch, agent)
    r = client.post("/api/model", json={"id": "nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B",
                                        "provider": "nebius"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["ok"] is True
    assert _ring_model(tmp_path) == "nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B"
    assert agent.model == "nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B"


def test_vision_capable_pick_with_images_is_allowed(tmp_path, monkeypatch):
    agent = _agent(images_waiting=True)
    client = _client(tmp_path, monkeypatch, agent)
    r = client.post("/api/model", json={"id": "deepseek-ai/DeepSeek-V4.1-Flash",
                                        "provider": "nebius"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["ok"] is True


def test_model_rows_carry_the_vision_flag(tmp_path, monkeypatch):
    agent = _agent()
    client = _client(tmp_path, monkeypatch, agent)
    d = client.get("/api/model").get_json()
    rows = {m["id"]: m for m in d["models"]}
    assert rows["nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B"]["vision"] is False
    assert rows["deepseek-ai/DeepSeek-V4.1-Flash"]["vision"] is True
