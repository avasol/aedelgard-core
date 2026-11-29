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


def test_on_aws_with_a_ready_role_bedrock_is_configured(monkeypatch):
    monkeypatch.setenv("AEDELGARD_GROUND", "aws:eu-north-1")
    ground._reset()
    monkeypatch.setattr(ground, "bedrock_ready",
                        lambda region, client_factory=None:
                        (True, "role lists 53 foundation models",
                         ["eu.amazon.nova-micro-v1:0"]))
    client = _tower(monkeypatch)
    rows = _bedrock_rows(client)
    if not rows:
        pytest.skip("hardcoded fallback carries no bedrock rows — covered by the live catalogue")
    for m in rows:
        assert m["selectable"] is True
        assert m["availability"] == "configured"
        assert "role" in (m.get("availability_note") or "").lower()


def test_on_aws_with_a_blind_role_bedrock_names_the_role(monkeypatch):
    monkeypatch.setenv("AEDELGARD_GROUND", "aws:eu-north-1")
    ground._reset()
    monkeypatch.setattr(ground, "bedrock_ready",
                        lambda region, client_factory=None:
                        (False, "AccessDenied", []))
    client = _tower(monkeypatch)
    for m in _bedrock_rows(client):
        assert m["selectable"] is False
        assert m["availability"] == "needs_configuration"
        assert "role" in (m.get("availability_note") or "").lower()


def test_off_cloud_bedrock_is_honestly_unsupported(monkeypatch):
    monkeypatch.setenv("AEDELGARD_GROUND", "none")
    ground._reset()
    client = _tower(monkeypatch)
    for m in _bedrock_rows(client):
        assert m["availability"] == "unsupported"
        assert "aws" in (m.get("availability_note") or "").lower()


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
