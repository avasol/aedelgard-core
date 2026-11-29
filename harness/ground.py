"""THE GROUND BENEATH — cloud-ground discovery (docs/SPEC_ground.md §1).

The body notices the ground it stands on (AWS/EC2 via IMDSv2) and lights the
doors that ground already opens (Bedrock, credentials-by-role). No key field,
no pasted secret: the role lives with the instance.

Hermetic by construction: the probe is one-shot, memoised, env-silenceable
(``AEDELGARD_GROUND``), and never raises.
"""
from __future__ import annotations

import json
import os

_IMDS_BASE = "http://169.254.169.254"
_TOKEN_TTL = "21600"

# Module-level memo: the ground does not change while the process lives.
_GROUND_MEMO: dict | None = None
_GROUND_DONE = False
_READY_MEMO: dict[str, tuple[bool, str, list[str]]] = {}


def _reset() -> None:
    """Forget every memo (tests, and explicit /keys refresh)."""
    global _GROUND_MEMO, _GROUND_DONE
    _GROUND_MEMO = None
    _GROUND_DONE = False
    _READY_MEMO.clear()


def _default_transport(method, path, headers=None, timeout=None):
    """The real IMDSv2 transport: stdlib urllib, no SDK, no retries."""
    import urllib.request

    req = urllib.request.Request(_IMDS_BASE + path, method=method,
                                 headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def _env_override():
    """``AEDELGARD_GROUND`` wins without any network call. Returns a sentinel
    tuple ``(handled, value)`` so ``None`` can be a real answer."""
    raw = (os.environ.get("AEDELGARD_GROUND") or "").strip()
    if not raw:
        return False, None
    if raw.lower() == "none":
        return True, None
    if raw.lower().startswith("aws:"):
        region = raw.split(":", 1)[1].strip()
        return True, {"cloud": "aws", "region": region, "instance_id": None}
    return False, None


def detect(timeout=0.3, transport=None):
    """IMDSv2 identity probe against 169.254.169.254.

    Returns ``{"cloud": "aws", "region": ..., "instance_id": ...}`` or ``None``.
    Any exception, non-200, or bad JSON → ``None``. Never raises.
    """
    global _GROUND_MEMO, _GROUND_DONE

    handled, value = _env_override()
    if handled:
        return value
    if _GROUND_DONE:
        return _GROUND_MEMO

    transport = transport or _default_transport
    result = None
    try:
        status, token = transport(
            "PUT", "/latest/api/token",
            {"X-aws-ec2-metadata-token-ttl-seconds": _TOKEN_TTL}, timeout)
        if status == 200 and token:
            status, body = transport(
                "GET", "/latest/dynamic/instance-identity/document",
                {"X-aws-ec2-metadata-token": token}, timeout)
            if status == 200:
                doc = json.loads(body)
                result = {"cloud": "aws", "region": doc["region"],
                          "instance_id": doc["instanceId"]}
    except Exception:
        result = None

    _GROUND_MEMO = result
    _GROUND_DONE = True
    return result


def bedrock_ready(region, client_factory=None):
    """Probe the host role's ability to list Bedrock foundation models.

    Returns ``(ok, note, model_ids)``; never raises. Memoised per region.
    """
    if region in _READY_MEMO:
        return _READY_MEMO[region]

    if client_factory is None:
        def client_factory(region):
            import boto3
            return boto3.client("bedrock", region_name=region)

    try:
        client = client_factory(region)
        resp = client.list_foundation_models()
        ids = [m["modelId"] for m in resp.get("modelSummaries", [])]
        out = (True, f"role lists {len(ids)} foundation models", ids)
    except Exception as e:
        out = (False, str(e) or "the role could not list Bedrock models", [])

    _READY_MEMO[region] = out
    return out
