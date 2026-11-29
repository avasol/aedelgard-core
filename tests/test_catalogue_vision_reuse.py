"""The picker's vision flag builds one provider per vendor, not one per row.

Every provider constructor opens an HTTP client, and each client loads the CA
bundle. On the installed Body (OpenSSL 3.0) that is about 146 ms a time, so a
128-row catalogue made GET /api/model take 12 seconds. The count is asserted
here because a timing test passes on a fast OpenSSL.
"""
import sys
import tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import ground, provider_table, providers  # noqa: E402


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    (tmp_path / ".env").write_text("", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_GROUND", "none")

    def _no_net():
        raise OSError("no network in unit tests")
    monkeypatch.setattr(provider_table, "_default_fetch", _no_net)
    ground._reset()
    yield
    ground._reset()


def _client():
    from tower.app import create_tower

    root = Path(tempfile.mkdtemp(prefix="aed-vision-reuse-"))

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


class _FakeProvider:
    def __init__(self, vendor):
        self.name = vendor

    def _supports_vision_for(self, mid):
        return mid != "gpt-5"


def _rows(client):
    return client.get("/api/model").get_json()["models"]


def test_one_provider_per_vendor_across_rows_and_requests(monkeypatch):
    built = Counter()

    def fake(vendor=None, **_kw):
        built[vendor] += 1
        return _FakeProvider(vendor)
    monkeypatch.setattr(providers, "make_provider", fake)

    client = _client()
    rows = _rows(client)
    _rows(client)

    per_vendor = Counter(r["provider"] for r in rows)
    assert max(per_vendor.values()) > 1, "the fixture needs a vendor with several rows"
    assert built, "the vision flag never asked for a provider"
    assert max(built.values()) == 1, f"a vendor was built more than once: {dict(built)}"


def test_the_flag_is_still_the_providers_per_model_answer(monkeypatch):
    monkeypatch.setattr(providers, "make_provider",
                        lambda vendor=None, **_kw: _FakeProvider(vendor))
    vision = {r["id"]: r["vision"] for r in _rows(_client())}
    assert vision["gpt-5"] is False
    assert vision["gpt-4o"] is True


def test_a_vendor_that_cannot_be_built_is_retried_next_request(monkeypatch):
    """A missing key reads as optimistically vision-capable, and attaching the
    key later must be noticed: a failure is never remembered."""
    state = {"keyed": False}

    def fake(vendor=None, **_kw):
        if vendor == "openai" and not state["keyed"]:
            raise RuntimeError("OpenAIProvider needs OPENAI_API_KEY")
        return _FakeProvider(vendor)
    monkeypatch.setattr(providers, "make_provider", fake)

    client = _client()
    assert {r["id"]: r["vision"] for r in _rows(client)}["gpt-5"] is True
    state["keyed"] = True
    assert {r["id"]: r["vision"] for r in _rows(client)}["gpt-5"] is False
