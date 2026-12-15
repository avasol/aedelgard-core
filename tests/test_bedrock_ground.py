"""THE GROUND BENEATH — the picker and /api/keys tell the truth about Bedrock
(docs/SPEC_ground.md §3-4). Hermetic: ground and the role probe are forced via
AEDELGARD_GROUND and monkeypatched memos; no network, no boto3.
"""
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import ground, provider_table  # noqa: E402


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    (tmp_path / ".env").write_text("", encoding="utf-8")

    def _no_net():
        raise OSError("no network in unit tests")
    monkeypatch.setattr(provider_table, "_default_fetch", _no_net)
    ground._reset()
    yield
    ground._reset()


def _tower(monkeypatch, tmp_path=None):
    import tempfile
    from tower.app import create_tower

    root = Path(tempfile.mkdtemp(prefix="aed-ground-test-"))

    class _Mem:
        config_dir = str(root / "config")
        memory_dir = str(root / "memory")

    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "memory").mkdir(parents=True, exist_ok=True)

    class _Agent:
        memory = _Mem()
        provider_name = "anthropic"
        model = "claude-fable-5"

    with patch("urllib.request.urlopen", side_effect=OSError("no net")):
        with patch("harness.melious_discovery.load_cache", return_value=[]):
            app = create_tower(agent=_Agent(), scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def _bedrock_rows(client):
    d = client.get("/api/model").get_json()
    return [m for m in d["models"] if (m.get("provider") or "") == "bedrock"]


def _discovered(monkeypatch, result):
    from harness import model_discovery
    import time
    # A finished refresh for this ring (no keys), so the view starts none.
    monkeypatch.setattr(model_discovery, "_state", {
        "sources": {"bedrock": result}, "refreshed_at": time.time(),
        "fingerprint": model_discovery._fingerprint({})})


def test_on_aws_with_a_ready_role_bedrock_models_are_listed_live(monkeypatch):
    # Live discovery (harness.model_discovery) decides; the view never probes.
    _discovered(monkeypatch, {"ok": True, "status": "ok", "region": "eu-north-1",
                              "note": "", "models": [
                                  {"id": "eu.amazon.nova-micro-v1:0", "label": "Nova Micro",
                                   "access": "ready", "meta_id": "amazon.nova-micro-v1:0"},
                                  {"id": "eu.anthropic.claude-x", "label": "Claude X",
                                   "access": "needs_access", "meta_id": "anthropic.claude-x"}]})
    rows = {m["id"]: m for m in _bedrock_rows(_tower(monkeypatch))}
    ready = rows["eu.amazon.nova-micro-v1:0"]
    assert ready["selectable"] is True and ready["availability"] == "configured"
    assert ready["region"] == "eu-north-1"
    assert "live" in ready["availability_note"].lower()
    blocked = rows["eu.anthropic.claude-x"]
    assert blocked["selectable"] is False
    assert "no access" in blocked["availability_note"].lower()


def test_off_cloud_bedrock_is_honestly_unsupported(monkeypatch):
    from harness import model_discovery
    rows = [{"id": "amazon.nova-micro-v1:0", "provider": "bedrock"}]
    model_discovery.merge(rows, {"bedrock": {"ok": False, "status": "absent", "models": []}},
                          registry_of=lambda p: p)
    assert rows[0]["availability"] == "unsupported"
    assert "aws" in rows[0]["availability_note"].lower()


def test_a_blind_role_names_what_it_could_not_do(monkeypatch):
    from harness import model_discovery
    rows = [{"id": "amazon.nova-micro-v1:0", "provider": "bedrock"}]
    model_discovery.merge(rows, {"bedrock": {
        "ok": False, "status": "error", "models": [],
        "note": "this AWS identity cannot list Bedrock models (AccessDenied)"}},
        registry_of=lambda p: p)
    assert rows[0]["selectable"] is False
    assert rows[0]["availability"] == "needs_configuration"
    assert "cannot list bedrock" in rows[0]["availability_note"].lower()


def test_api_keys_carries_a_ground_section_on_aws(monkeypatch):
    monkeypatch.setenv("AEDELGARD_GROUND", "aws:eu-north-1")
    ground._reset()
    monkeypatch.setattr(ground, "bedrock_ready",
                        lambda region, client_factory=None:
                        (True, "role lists 53 foundation models", ["m1"]))
    client = _tower(monkeypatch)
    d = client.get("/api/keys").get_json()
    g = {x["slot"]: x for x in d.get("ground", [])}
    assert "bedrock" in g
    assert g["bedrock"]["cloud"] == "aws"
    assert g["bedrock"]["region"] == "eu-north-1"
    assert g["bedrock"]["ready"] is True


def test_api_keys_ground_is_empty_off_cloud(monkeypatch):
    monkeypatch.setenv("AEDELGARD_GROUND", "none")
    ground._reset()
    client = _tower(monkeypatch)
    d = client.get("/api/keys").get_json()
    assert d.get("ground") == []
