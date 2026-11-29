"""THE PURPOSE (2026-10-11) — the Brain picker shows only models that can hold
a conversation, and that judgement is Aedelsten's: each catalogue row carries a
`purpose` ("text" | "image" | "audio" | "video" | "embedding"). A row whose
purpose is not text is never offered as a brain and cannot be switched to.
(Header below inherited from THE HONEST DIAL test this file was cut from.)

THE HONEST DIAL (2026-08-29) — Palantír's caching + reasoning_effort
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
import tempfile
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
         "tier": "fast-flagship", "context_window": 200_000, "status": "active",
         "cost": {"input_per_1m": 3}, "features": ["tool_use"], "purpose": "text"},
        {"id": "gemini-nano-banana-2.1", "display_name": "Nano Banana 2.1", "provider": "google",
         "tier": "fast", "context_window": 100_000, "status": "active",
         "cost": {"input_per_1m": 0.3}, "features": ["tool_use", "vision"], "purpose": "image",
         "modality": {"input": ["text", "image"], "output": ["text", "image"]}},
        {"id": "gpt-image-2.5-flare", "display_name": "GPT Image 2.5 Flare", "provider": "openai",
         "tier": "flagship", "status": "active", "cost": {"input_per_1m": 5},
         "features": ["image_generation"], "purpose": "image",
         "modality": {"input": ["text"], "output": ["image"]}},
        {"id": "gpt-6-luna", "display_name": "GPT-6 Luna", "provider": "openai",
         "tier": "fast", "context_window": 400_000, "status": "active",
         "cost": {"input_per_1m": 0.4}, "features": ["tool_use"]},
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
    a.memory.config_dir = str(Path(__file__).resolve().parent / "_tmpcfg_brainpurpose")
    Path(a.memory.config_dir).mkdir(exist_ok=True)
    a.memory.memory_dir = tempfile.mkdtemp(prefix="brainpurpose_mem_")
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


def test_flags_read_purpose():
    from harness.catalogue_flags import flags
    assert flags({"purpose": "image", "features": ["tool_use"]}) == {"chat": False, "tools": False}
    assert flags({"purpose": "audio"})["chat"] is False
    assert flags({"purpose": "text", "features": ["tool_use"]}) == {"chat": True, "tools": True}
    assert flags({"features": ["tool_use"]})["chat"] is True   # no purpose = unknown, kept


def test_brain_picker_hides_non_text_models():
    d = _client(_agent()).get("/api/model").get_json()
    ids = {m["id"] for m in d["models"]}
    assert "claude-sonnet-5" in ids and "gpt-6-luna" in ids
    assert "gemini-nano-banana-2.1" not in ids
    assert "gpt-image-2.5-flare" not in ids


def test_purpose_is_carried_to_the_picker():
    d = _client(_agent()).get("/api/model").get_json()
    by_id = {m["id"]: m for m in d["models"]}
    assert by_id["claude-sonnet-5"]["purpose"] == "text"
    assert by_id["gpt-6-luna"].get("purpose") is None


def test_current_brain_stays_listed_even_if_not_text():
    """Never hide the brain a body is actually running on."""
    d = _client(_agent(model="gemini-nano-banana-2.1")).get("/api/model").get_json()
    assert "gemini-nano-banana-2.1" in {m["id"] for m in d["models"]}


def test_switching_to_an_image_model_is_refused():
    r = _client(_agent()).post("/api/model", json={"id": "gpt-image-2.5-flare", "provider": "openai"})
    assert r.status_code == 400
    body = r.get_json()
    assert body["ok"] is False
    assert "conversation" in body["error"].lower()
