"""Body-side Melious model discovery — sovereignty locked at the seam.

The user's sk-mel- key stays LOCAL. When it lands on /keys, the body itself
calls https://api.melious.ai/v1/models and caches the response — Palantír
never sees the key. This test proves:

  1. load_cache reads a persisted catalogue into picker-shaped rows.
  2. discover() writes an atomic cache and returns picker rows.
  3. discover() falls back to the previous cache on any HTTP / network fail
     (attaching a key must never be blocked by a flaky Melious).
  4. A malformed cache file returns [] without raising.
"""
import json
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import melious_discovery as md  # noqa: E402


def test_load_cache_returns_picker_rows(tmp_path):
    (tmp_path / "melious_models.json").write_text(json.dumps({
        "discovered_at": "2026-08-03T12:00:00Z",
        "source": "https://api.melious.ai/v1/models",
        "models": ["deepseek-v3", "kimi-k2", "qwen-2.5-72b", "gpt-oss-20b"],
    }))
    rows = md.load_cache(tmp_path)
    assert len(rows) == 4
    ids = [r["id"] for r in rows]
    assert ids == ["deepseek-v3", "kimi-k2", "qwen-2.5-72b", "gpt-oss-20b"]
    # every row carries the sovereignty invariants
    for r in rows:
        assert r["provider"] == "melious"
        assert r["key_env"] == "MELIOUS_API_KEY"
        assert r["tier"] in ("flagship", "fast-flagship", "fast",
                             "reasoning", "unclassified")


def test_load_cache_absent_returns_empty(tmp_path):
    assert md.load_cache(tmp_path) == []


def test_load_cache_malformed_returns_empty(tmp_path):
    (tmp_path / "melious_models.json").write_text("not valid json {{{")
    assert md.load_cache(tmp_path) == []


def test_load_cache_wrong_shape_returns_empty(tmp_path):
    (tmp_path / "melious_models.json").write_text(json.dumps(["not", "a", "dict"]))
    assert md.load_cache(tmp_path) == []


def test_discover_writes_cache_and_returns_rows(tmp_path):
    """Happy path: the wire returns an OpenAI-shaped model list; the cache
    file is written atomically and picker rows come back."""
    fake_body = json.dumps({
        "object": "list",
        "data": [
            {"id": "deepseek-v3", "object": "model"},
            {"id": "kimi-k2", "object": "model"},
            {"id": "gpt-oss-120b", "object": "model"},
        ],
    }).encode()

    fake_resp = MagicMock()
    fake_resp.read.return_value = fake_body
    fake_resp.__enter__ = lambda self: self
    fake_resp.__exit__ = lambda self, *a: False

    with patch("harness.melious_discovery.urllib.request.urlopen",
               return_value=fake_resp):
        rows = md.discover("sk-mel-test", tmp_path)

    assert [r["id"] for r in rows] == ["deepseek-v3", "kimi-k2", "gpt-oss-120b"]
    # Cache persisted
    cache = (tmp_path / "melious_models.json")
    assert cache.exists()
    saved = json.loads(cache.read_text())
    assert saved["models"] == ["deepseek-v3", "kimi-k2", "gpt-oss-120b"]
    assert saved["source"] == md.MELIOUS_MODELS_URL


def test_discover_http_error_falls_back_to_cache(tmp_path):
    """SCAR-tissue invariant: attaching a key must never be blocked by a
    flaky /v1/models fetch. If discovery HTTP-fails, we return the previous
    cache (possibly empty) — never raise, never bubble."""
    # seed a previous cache
    (tmp_path / "melious_models.json").write_text(json.dumps({
        "models": ["previously-cached-model"],
    }))

    import urllib.error
    def _boom(*a, **kw):
        raise urllib.error.HTTPError(md.MELIOUS_MODELS_URL, 503,
                                     "gateway timeout", {}, None)

    with patch("harness.melious_discovery.urllib.request.urlopen", side_effect=_boom):
        rows = md.discover("sk-mel-test", tmp_path)

    assert len(rows) == 1
    assert rows[0]["id"] == "previously-cached-model"


def test_discover_network_error_falls_back_to_empty(tmp_path):
    """No prior cache + a network error must return [] cleanly, not raise."""
    def _boom(*a, **kw):
        raise ConnectionError("dns fail")

    with patch("harness.melious_discovery.urllib.request.urlopen", side_effect=_boom):
        rows = md.discover("sk-mel-test", tmp_path)

    assert rows == []


def test_discover_unexpected_shape_keeps_cache(tmp_path):
    """If Melious returns something that isn't {'data': [...]} we keep the
    previous cache rather than overwriting it with an empty catalogue."""
    (tmp_path / "melious_models.json").write_text(json.dumps({
        "models": ["kept-across-a-bad-response"],
    }))

    fake_resp = MagicMock()
    fake_resp.read.return_value = json.dumps({"error": "wat"}).encode()
    fake_resp.__enter__ = lambda self: self
    fake_resp.__exit__ = lambda self, *a: False

    with patch("harness.melious_discovery.urllib.request.urlopen",
               return_value=fake_resp):
        rows = md.discover("sk-mel-test", tmp_path)

    assert [r["id"] for r in rows] == ["kept-across-a-bad-response"]
