"""THE GROUND BENEATH — cloud-ground discovery (docs/SPEC_ground.md §1-2).

The body notices the ground it stands on (AWS/EC2 via IMDSv2) and lights the
doors that ground opens (Bedrock, credentials-by-role). Hermetic: no test here
touches the network, IMDS, or boto3's real credential chain.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import ground  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("AEDELGARD_GROUND", raising=False)
    ground._reset()
    yield
    ground._reset()


# ── detect(): IMDSv2, memoised, silent off-cloud ───────────────────────────
def _aws_transport(token="tok-1", doc=None):
    doc = doc or {"region": "eu-north-1", "instanceId": "i-abc123"}

    def transport(method, path, headers=None, timeout=None):
        if method == "PUT" and path.endswith("/latest/api/token"):
            return 200, token
        if method == "GET" and path.endswith("/instance-identity/document"):
            assert headers and headers.get("X-aws-ec2-metadata-token") == token
            import json
            return 200, json.dumps(doc)
        return 404, ""
    return transport


def test_detect_parses_imdsv2_identity():
    g = ground.detect(transport=_aws_transport())
    assert g == {"cloud": "aws", "region": "eu-north-1", "instance_id": "i-abc123"}


def test_detect_returns_none_off_cloud():
    def dead(method, path, headers=None, timeout=None):
        raise OSError("no route to 169.254.169.254")
    assert ground.detect(transport=dead) is None


def test_detect_never_raises_on_garbage():
    def garbage(method, path, headers=None, timeout=None):
        return 200, "not json {"
    assert ground.detect(transport=garbage) is None


def test_detect_is_memoised():
    calls = []

    def counting(method, path, headers=None, timeout=None):
        calls.append(method)
        return _aws_transport()(method, path, headers, timeout)

    ground.detect(transport=counting)
    ground.detect(transport=counting)
    assert len(calls) == 2, "second detect() must come from the memo"


def test_env_override_forces_aws_without_network(monkeypatch):
    monkeypatch.setenv("AEDELGARD_GROUND", "aws:eu-west-1")
    ground._reset()

    def must_not_call(method, path, headers=None, timeout=None):
        raise AssertionError("override must silence the probe")
    g = ground.detect(transport=must_not_call)
    assert g and g["cloud"] == "aws" and g["region"] == "eu-west-1"


def test_env_override_none_forces_off_cloud(monkeypatch):
    monkeypatch.setenv("AEDELGARD_GROUND", "none")
    ground._reset()
    assert ground.detect(transport=_aws_transport()) is None


# ── bedrock_ready(): role probe, never raises ──────────────────────────────
class _FakeBedrock:
    def __init__(self, models=None, err=None):
        self._models, self._err = models, err

    def list_foundation_models(self):
        if self._err:
            raise self._err
        return {"modelSummaries": [{"modelId": m} for m in self._models]}


def test_bedrock_ready_lists_models_through_the_role():
    ok, note, ids = ground.bedrock_ready(
        "eu-north-1", client_factory=lambda region: _FakeBedrock(
            models=["eu.amazon.nova-micro-v1:0", "anthropic.claude-3-haiku"]))
    assert ok is True
    assert "2" in note
    assert "eu.amazon.nova-micro-v1:0" in ids


def test_bedrock_ready_degrades_to_a_plain_reason():
    ok, note, ids = ground.bedrock_ready(
        "eu-north-1", client_factory=lambda region: _FakeBedrock(
            err=RuntimeError("AccessDeniedException")))
    assert ok is False and ids == []
    assert note, "the refusal must carry a plain reason"


def test_bedrock_ready_without_boto3_is_a_no_not_a_crash():
    def no_boto(region):
        raise ImportError("boto3 is not installed")
    ok, note, ids = ground.bedrock_ready("eu-north-1", client_factory=no_boto)
    assert ok is False and ids == []


def test_bedrock_ready_is_memoised_per_region():
    calls = []

    def factory(region):
        calls.append(region)
        return _FakeBedrock(models=["m1"])
    ground.bedrock_ready("eu-north-1", client_factory=factory)
    ground.bedrock_ready("eu-north-1", client_factory=factory)
    assert calls == ["eu-north-1"], "second probe must come from the memo"


# ── the provider becomes model-honest ──────────────────────────────────────
def test_bedrock_provider_registry_has_plain_alias():
    from harness import providers
    assert providers._REGISTRY.get("bedrock") is providers._REGISTRY.get("bedrock-nova")
    reqs, hint = providers._PROVIDER_REQUIREMENTS.get("bedrock", (None, ""))
    assert reqs == ()


def test_bedrock_complete_uses_the_model_argument(monkeypatch):
    """The latent misroute: complete() must send the model it was ASKED for,
    not the env default (docs/SPEC_ground.md §2)."""
    import asyncio
    from harness import providers

    captured = {}

    class FakeRuntime:
        def converse(self, **kwargs):
            captured.update(kwargs)
            return {"output": {"message": {"content": [{"text": "hi"}]}},
                    "stopReason": "end_turn",
                    "usage": {"inputTokens": 1, "outputTokens": 1}}

    p = providers.BedrockNovaProvider.__new__(providers.BedrockNovaProvider)
    p.model_id = "eu.amazon.nova-micro-v1:0"
    p.region = "eu-north-1"
    p.client = FakeRuntime()
    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        p.complete(model="anthropic.claude-3-haiku", max_tokens=100,
                   system=[], tools=[], messages=[
                       {"role": "user", "content": [{"type": "text", "text": "hi"}]}]))
    assert captured["modelId"] == "anthropic.claude-3-haiku"
