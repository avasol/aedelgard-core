"""Live model discovery (harness/model_discovery.py): every probe is a listing
call, never a prompt; every failure is quiet; the view never waits on it.
Hermetic: HTTP and cloud SDKs are faked."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import keyring, model_discovery as md  # noqa: E402


def _fake_get(routes):
    calls = []

    def get(url, headers=None, timeout=None):
        calls.append(url)
        for prefix, answer in routes.items():
            if url.startswith(prefix):
                return answer
        return 404, None
    get.calls = calls
    return get


# ── keyed providers ─────────────────────────────────────────────────────────

def test_anthropic_listing_carries_the_providers_own_window(monkeypatch):
    monkeypatch.setattr(md, "_get", _fake_get({"https://api.anthropic.com/v1/models": (200, {
        "data": [{"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5",
                  "max_input_tokens": 1000000, "max_tokens": 128000, "lifecycle": "active",
                  "capabilities": {"image_input": {"supported": True}}}],
        "has_more": False})}))
    res = md.probe_keyed("anthropic", {"dialect": "anthropic", "key": "k",
                                       "base_url": "https://api.anthropic.com"})
    assert res["ok"]
    (m,) = res["models"]
    assert m["context_window"] == 1000000 and m["max_output_tokens"] == 128000
    assert m["vision"] is True and m["label"] == "Claude Opus 5.5"


def test_gemini_keeps_only_generate_content_chat_models(monkeypatch):
    monkeypatch.setattr(md, "_get", _fake_get({"https://g/v1beta/models": (200, {"models": [
        {"name": "models/gemini-3.5-flash", "inputTokenLimit": 1048576,
         "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/text-embedding-005", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/gemini-3-flash-tts", "supportedGenerationMethods": ["generateContent"]},
    ]})}))
    res = md.probe_keyed("gemini", {"dialect": "gemini", "key": "k", "base_url": "https://g/v1beta"})
    assert [m["id"] for m in res["models"]] == ["gemini-3.5-flash"]
    assert res["models"][0]["context_window"] == 1048576


def test_openai_dialect_drops_non_chat_and_reads_stated_windows(monkeypatch):
    monkeypatch.setattr(md, "_get", _fake_get({"https://m/v1/models": (200, {"data": [
        {"id": "mistral-medium-latest", "max_context_length": 131072,
         "capabilities": {"completion_chat": True, "vision": True}},
        {"id": "mistral-ocr-latest", "capabilities": {"completion_chat": False}},
        {"id": "text-embedding-3-large"}, {"id": "gpt-6.3-astra"},
    ]})}))
    res = md.probe_keyed("mistral", {"dialect": "openai", "key": "k", "base_url": "https://m/v1"})
    ids = {m["id"]: m for m in res["models"]}
    assert set(ids) == {"mistral-medium-latest", "gpt-6.3-astra"}
    assert ids["mistral-medium-latest"]["context_window"] == 131072
    assert "context_window" not in ids["gpt-6.3-astra"]  # unknown stays unknown


def test_a_refused_key_is_an_error_not_a_crash(monkeypatch):
    monkeypatch.setattr(md, "_get", _fake_get({"https://x/models": (401, {"error": "no"})}))
    res = md.probe_keyed("openai", {"dialect": "openai", "key": "bad", "base_url": "https://x"})
    assert res["status"] == "error" and res["models"] == []


# ── AWS Bedrock ─────────────────────────────────────────────────────────────

class _Bedrock:
    def __init__(self, availability=None, deny=False):
        self.availability = availability or {}
        self.deny = deny
        self.invoked = False

    def list_foundation_models(self, **kw):
        return {"modelSummaries": [
            {"modelId": "amazon.nova-micro-v1:0", "modelName": "Nova Micro", "providerName": "Amazon",
             "inputModalities": ["TEXT"], "outputModalities": ["TEXT"],
             "inferenceTypesSupported": ["ON_DEMAND"], "modelLifecycle": {"status": "ACTIVE"}},
            {"modelId": "anthropic.claude-opus-5-5", "modelName": "Claude Opus 5.5",
             "providerName": "Anthropic", "inputModalities": ["TEXT", "IMAGE"],
             "outputModalities": ["TEXT"], "inferenceTypesSupported": ["INFERENCE_PROFILE"],
             "modelLifecycle": {"status": "ACTIVE"}},
            {"modelId": "amazon.titan-embed-text-v2:0", "outputModalities": ["EMBEDDING"],
             "inferenceTypesSupported": ["ON_DEMAND"]},
            {"modelId": "old.model-v1", "outputModalities": ["TEXT"],
             "inferenceTypesSupported": ["ON_DEMAND"], "modelLifecycle": {"status": "LEGACY"}},
        ]}

    def list_inference_profiles(self, **kw):
        arn = "arn:aws:bedrock:eu-north-1::foundation-model/anthropic.claude-opus-5-5"
        return {"inferenceProfileSummaries": [
            {"inferenceProfileId": "us.anthropic.claude-opus-5-5", "status": "ACTIVE", "models": [{"modelArn": arn}]},
            {"inferenceProfileId": "eu.anthropic.claude-opus-5-5", "status": "ACTIVE", "models": [{"modelArn": arn}]},
        ]}

    def get_foundation_model_availability(self, modelId):
        if self.deny:
            raise RuntimeError("AccessDeniedException")
        return self.availability.get(modelId, {
            "authorizationStatus": "AUTHORIZED", "entitlementAvailability": "AVAILABLE",
            "regionAvailability": "AVAILABLE", "agreementAvailability": {"status": "AVAILABLE"}})

    def converse(self, **kw):  # must never be reached by discovery
        self.invoked = True
        raise AssertionError("discovery sent a prompt")


class _Session:
    def __init__(self, client, creds=True):
        self._client, self._creds, self.region_name = client, creds, "eu-north-1"

    def get_credentials(self):
        return object() if self._creds else None

    def client(self, name, region_name=None):
        assert name == "bedrock"  # the control plane, never bedrock-runtime
        return self._client


def test_bedrock_lists_callable_text_models_through_the_right_profile(monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    client = _Bedrock(availability={"anthropic.claude-opus-5-5": {
        "authorizationStatus": "AUTHORIZED", "entitlementAvailability": "AVAILABLE",
        "regionAvailability": "AVAILABLE", "agreementAvailability": {"status": "PENDING"}}})
    res = md.probe_bedrock(lambda: _Session(client))
    ids = {m["id"]: m for m in res["models"]}
    assert set(ids) == {"amazon.nova-micro-v1:0", "eu.anthropic.claude-opus-5-5"}
    assert ids["amazon.nova-micro-v1:0"]["access"] == "ready"
    assert ids["eu.anthropic.claude-opus-5-5"]["access"] == "needs_access"
    assert ids["eu.anthropic.claude-opus-5-5"]["vision"] is True
    assert res["region"] == "eu-north-1" and not client.invoked


def test_bedrock_without_the_availability_permission_is_unverified_not_hidden():
    res = md.probe_bedrock(lambda: _Session(_Bedrock(deny=True)))
    assert {m["access"] for m in res["models"]} == {"unverified"}


def test_no_aws_credentials_is_quietly_absent():
    res = md.probe_bedrock(lambda: _Session(_Bedrock(), creds=False))
    assert res["status"] == "absent" and res["models"] == []


# ── Azure ───────────────────────────────────────────────────────────────────

def test_azure_lists_chat_deployments_the_identity_can_see(monkeypatch):
    for k in ("IDENTITY_ENDPOINT", "IDENTITY_HEADER", "AZURE_SUBSCRIPTION_ID", "AZURE_CLIENT_ID"):
        monkeypatch.delenv(k, raising=False)
    acct = "/subscriptions/s1/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/aoai"
    get = _fake_get({
        "http://169.254.169.254/metadata/identity": (200, {"access_token": "t", "expires_on": "9999999999"}),
        "https://management.azure.com/subscriptions?": (200, {"value": [{"subscriptionId": "s1"}]}),
        "https://management.azure.com/subscriptions/s1/providers": (200, {"value": [
            {"id": acct, "name": "aoai", "kind": "AIServices",
             "properties": {"endpoint": "https://aoai.cognitiveservices.azure.com/",
                            "endpoints": {"OpenAI Language Model Instance API": "https://aoai.openai.azure.com/"}}},
            {"id": "/x", "name": "speech", "kind": "SpeechServices", "properties": {}}]}),
        f"https://management.azure.com{acct}/deployments": (200, {"value": [
            {"name": "chat", "properties": {"provisioningState": "Succeeded",
                                            "model": {"name": "gpt-6.3-astra", "format": "OpenAI"},
                                            "capabilities": {"chatCompletion": "true", "maxContextToken": "1050000"}}},
            {"name": "emb", "properties": {"provisioningState": "Succeeded",
                                           "model": {"name": "text-embedding-3-large"},
                                           "capabilities": {"embeddings": "true"}}}]}),
    })
    res = md.probe_azure(get)
    (m,) = res["models"]
    assert m["id"] == "aoai/chat" and m["meta_id"] == "gpt-6.3-astra"
    assert m["base_url"] == "https://aoai.openai.azure.com/openai/v1"
    assert m["context_window"] == 1050000


def test_off_azure_is_quietly_absent(monkeypatch):
    monkeypatch.delenv("IDENTITY_ENDPOINT", raising=False)

    def unreachable(*a, **k):
        raise OSError("no metadata endpoint")
    assert md.probe_azure(unreachable)["status"] == "absent"


# ── Vertex ──────────────────────────────────────────────────────────────────

def test_vertex_lists_gemini_publisher_models(monkeypatch):
    monkeypatch.delenv("VERTEX_LOCATION", raising=False)
    get = _fake_get({md.VERTEX_LIST: (200, {"publisherModels": [
        {"name": "publishers/google/models/gemini-3.5-flash", "launchStage": "GA"},
        {"name": "publishers/google/models/gemini-4-pro", "launchStage": "PUBLIC_PREVIEW"},
        {"name": "publishers/google/models/imagen-5", "launchStage": "GA"},
        {"name": "publishers/google/models/gemini-x", "launchStage": "EXPERIMENTAL"}]})})
    res = md.probe_vertex(get, creds_fn=lambda: ("tok", time.time() + 3600, "proj"))
    assert [m["id"] for m in res["models"]] == ["google/gemini-3.5-flash", "google/gemini-4-pro"]
    assert res["models"][0]["base_url"].endswith("/projects/proj/locations/global/endpoints/openapi")


def test_no_google_credentials_is_quietly_absent():
    assert md.probe_vertex(creds_fn=lambda: None)["status"] == "absent"


# ── merge with the catalogue ────────────────────────────────────────────────

def _reg(p):
    return {"google": "gemini"}.get(p, p)


def test_merge_marks_live_hides_unlisted_and_adds_unknown_with_borrowed_metadata():
    rows = [
        {"id": "claude-opus-5-5", "provider": "anthropic", "key_present": True,
         "selectable": True, "context_window": 200000, "tier": "flagship"},
        {"id": "claude-gone", "provider": "anthropic", "key_present": True, "selectable": True},
        {"id": "claude-current", "provider": "anthropic", "key_present": True, "selectable": True},
        {"id": "gpt-6.3-astra", "provider": "openai", "context_window": 1050000,
         "tier": "flagship", "cost_str": "$8 / $40"},
    ]
    sources = {
        "anthropic": {"ok": True, "models": [
            {"id": "claude-opus-5-5", "context_window": 1000000, "access": "ready"},
            {"id": "claude-new", "label": "Claude New", "access": "ready"}]},
        "azure": {"ok": True, "models": [
            {"id": "aoai/chat", "meta_id": "gpt-6.3-astra", "access": "ready",
             "base_url": "https://aoai.openai.azure.com/openai/v1"}]},
        "vertex": {"ok": False, "status": "absent", "models": []},
    }
    md.merge(rows, sources, registry_of=_reg, current=("anthropic", "claude-current"))
    by = {r["id"]: r for r in rows}
    assert by["claude-opus-5-5"]["live"] and by["claude-opus-5-5"]["context_window"] == 1000000
    assert by["claude-opus-5-5"]["context_window_source"] == "provider"
    assert by["claude-gone"]["selectable"] is False
    assert by["claude-current"]["selectable"] is True     # never strand the current brain
    assert by["claude-new"]["selectable"] and by["claude-new"]["provider"] == "anthropic"
    az = by["aoai/chat"]
    assert az["provider"] == "azure" and az["selectable"] and az["key_present"]
    assert az["context_window"] == 1050000 and az["cost_str"] == "$8 / $40"
    assert "gpt-6.3-astra" in az["note"]


def test_merge_matches_bedrock_profiles_to_catalogue_ids():
    rows = [{"id": "anthropic.claude-opus-5-5", "provider": "bedrock", "tier": "flagship"}]
    md.merge(rows, {"bedrock": {"ok": True, "region": "eu-north-1", "models": [
        {"id": "eu.anthropic.claude-opus-5-5", "meta_id": "anthropic.claude-opus-5-5",
         "access": "ready"}]}}, registry_of=_reg)
    assert len(rows) == 1 and rows[0]["selectable"] and rows[0]["region"] == "eu-north-1"


# ── concurrency: the view never waits ───────────────────────────────────────

def test_refresh_is_single_flight_and_never_blocks(monkeypatch):
    gate = threading.Event()

    def slow(creds):
        gate.wait(5)
        return {"anthropic": {"ok": True, "models": [{"id": "m"}]}}
    monkeypatch.setattr(md, "run_probes", slow)
    t0 = time.monotonic()
    assert md.refresh_async({"anthropic": {"key": "k"}}) is True
    assert md.refresh_async({"anthropic": {"key": "k"}}, force=True) is False
    assert time.monotonic() - t0 < 0.5
    assert md.snapshot() == {}
    gate.set()
    for _ in range(100):
        if md.snapshot():
            break
        time.sleep(0.02)
    assert md.snapshot()["anthropic"]["models"][0]["id"] == "m"
    # Same keys, fresh: no new worker. A changed key: a new one.
    for _ in range(100):
        if md._flight.acquire(blocking=False):
            md._flight.release()
            break
        time.sleep(0.02)
    assert md.refresh_async({"anthropic": {"key": "k"}}) is False
    assert md.refresh_async({"anthropic": {"key": "k2"}}) is True


def test_the_cache_never_holds_a_credential(tmp_path):
    md._write_cache(tmp_path, {"anthropic": {"ok": True, "models": [{"id": "m"}]}})
    text = (tmp_path / md.CACHE_NAME).read_text()
    assert '"m"' in text and "key" not in text


# ── ground slots in the ring ────────────────────────────────────────────────

def test_a_ground_pick_is_an_active_brain_without_a_key():
    ring = {"_active": "bedrock", "bedrock": {"model": "eu.amazon.nova-micro-v1:0",
                                              "region": "eu-north-1"}}
    assert keyring.active_brain(ring) == "bedrock"
    env = {}
    keyring.hydrate_process_env(ring, env)
    assert env["AGENT_PROVIDER"] == "bedrock"
    assert env["AGENT_MODEL"] == "eu.amazon.nova-micro-v1:0"
    assert env["AWS_REGION"] == "eu-north-1"


def test_azure_provider_sends_the_bare_deployment_with_a_fresh_token(monkeypatch):
    from harness import cloud_providers as providers
    monkeypatch.setattr(md, "azure_token", lambda resource, get=None: ("tok", time.time() + 3600))
    p = providers.AzureOpenAIProvider(
        base_url="https://aoai.openai.azure.com/openai/v1", model="aoai/chat")
    assert p._pick_model("aoai/chat") == "chat"
    assert p._headers()["Authorization"] == "Bearer tok"


def test_tower_switches_to_a_discovered_bedrock_model_and_keeps_its_window(tmp_path, monkeypatch):
    import os
    from unittest.mock import MagicMock, patch
    from harness import local_keyring as lk
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    lk.save(tmp_path / ".env", {"anthropic": {"key": "sk-ant-decoy", "model": "claude-sonnet-5"},
                                "_active": "anthropic"})
    monkeypatch.setattr("harness.providers.make_provider", lambda vendor: MagicMock(name=vendor))
    monkeypatch.setattr(md, "_state", {
        "sources": {"bedrock": {"ok": True, "status": "ok", "region": "eu-west-1", "models": [
            {"id": "eu.amazon.nova-pro-v1:0", "label": "Nova Pro", "access": "ready",
             "context_window": 300000}]}},
        "refreshed_at": time.time(),
        "fingerprint": md._fingerprint({"anthropic": {"key": "sk-ant-decoy",
                                                      "base_url": "https://api.anthropic.com",
                                                      "dialect": "anthropic"}})})

    class _A:
        model = "claude-sonnet-5"
        context_window = 200000
        history_token_budget = history_max_messages = None
        _running_turns = set()
    agent = _A()
    agent.provider = MagicMock()
    agent.provider.name = "anthropic"
    agent.memory = MagicMock()
    agent.memory.config_dir = str(tmp_path / "cfg")
    agent.memory.memory_dir = str(tmp_path / "mem")
    with patch("urllib.request.urlopen", side_effect=OSError("no net")):
        with patch("harness.melious_discovery.load_cache", return_value=[]):
            from tower.app import create_tower
            client = create_tower(agent=agent, scheduler=None).test_client()
    r = client.post("/api/model", json={"id": "eu.amazon.nova-pro-v1:0", "provider": "bedrock"})
    assert r.get_json()["ok"] is True, r.get_json()
    ring = lk.load(tmp_path / ".env")
    assert ring["_active"] == "bedrock"
    assert ring["bedrock"] == {"model": "eu.amazon.nova-pro-v1:0", "region": "eu-west-1"}
    assert agent.context_window == 300000
