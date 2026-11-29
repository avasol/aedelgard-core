"""THE HONEST TILL, part two (2026-10-05) — the cache rates come from the catalogue too.

Field finding (twin evaluation, 2026-10-05): a body on claude-opus-5-5 showed
"est. saved (net) unavailable" — and even when priced, its cache arithmetic
was wrong. Two faults:

1. The body fetched only ?status=active. A brain the catalogue marks
   deprecated is still billed per token by its vendor, but the body could not
   find its price and fell to "unknown". Pricing must see every row; the
   brain PICKER must still see only active ones.
2. Cache multipliers were a hardcoded per-family table (anthropic 0.10/1.25,
   openai 0.50, google 0.25). The vendor sheets disagree per model: Opus 5.5
   reads at 5% ($0.20 on $4), Fable 5.1 at 2.5%, OpenAI and Gemini 3.x at
   10%. Palantír carries cached_input_per_1m and cache_write_per_1m per model;
   the multipliers are those divided by input_per_1m. The family table is a
   fallback only when the row lacks them.

And one latent fault: a provider with no write premium carried write_mult 0.0,
so any reported cache-write tokens would have been counted as SAVINGS in
reads*(1-r) - writes*(w-1). No premium means w = 1.0.
"""

import io
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tower.app import create_tower  # noqa: E402

PANEL_JS = (ROOT / "tower" / "static" / "chat-cache-panel.js").read_text(encoding="utf-8")


def _agent(model, provider_name, cr=0, cw=0):
    a = MagicMock()
    a.model = model
    a.provider = SimpleNamespace(name=provider_name, _last_used=None, _rungs=[], _active=0)
    a.last_usage = {"input": 100, "cache_read": cr, "cache_write": cw, "output": 50}
    a.usage_totals = {"input": 100, "cache_read": cr, "cache_write": cw,
                      "output": 50, "calls": 1, "hit_calls": 1 if cr else 0}
    return a


def _client(rows, agent):
    import urllib.request
    seen = []
    payload = json.dumps({"models": rows}).encode()

    def fake(url, *a, **k):
        seen.append(str(getattr(url, "full_url", url)))
        return io.BytesIO(payload)

    orig = urllib.request.urlopen
    urllib.request.urlopen = fake
    try:
        app = create_tower(agent=agent, scheduler=None)
        app.config["TESTING"] = True
        return app.test_client(), seen
    finally:
        urllib.request.urlopen = orig


def _cost(i, cr=None, cw=None):
    return {"input_per_1m": i, "output_per_1m": i * 5,
            "cached_input_per_1m": cr, "cache_write_per_1m": cw}


OPUS = {"id": "claude-opus-5-5", "provider": "anthropic", "status": "active",
        "tier": "flagship", "context_window": 1000000, "cost": _cost(4.0, 0.20, 5.0)}
OLD = {"id": "claude-old", "provider": "anthropic", "status": "deprecated",
       "tier": "legacy", "context_window": 200000, "cost": _cost(5.0, 0.50, 6.25)}
GPT = {"id": "gpt-x", "provider": "openai", "status": "active", "tier": "fast",
       "context_window": 400000, "cost": _cost(2.0, 0.20, None)}
BARE = {"id": "claude-bare", "provider": "anthropic", "status": "active", "tier": "fast",
        "context_window": 200000, "cost": _cost(3.0)}


def _price(c):
    return c.get("/api/usage").get_json()["price"]


def test_multipliers_come_from_the_catalogue_row():
    c, _ = _client([OPUS, GPT], _agent("claude-opus-5-5", "anthropic", cr=10000, cw=1000))
    p = _price(c)
    assert p["billing"] == "metered" and p["rate_per_1m"] == 4.0
    assert abs(p["read_mult"] - 0.05) < 1e-9
    assert abs(p["write_mult"] - 1.25) < 1e-9


def test_no_write_premium_is_one_not_zero():
    c, _ = _client([OPUS, GPT], _agent("gpt-x", "openai", cr=10000, cw=500))
    p = _price(c)
    assert abs(p["read_mult"] - 0.10) < 1e-9
    assert p["write_mult"] == 1.0


def test_family_table_is_only_a_fallback():
    c, _ = _client([BARE], _agent("claude-bare", "anthropic", cr=1000))
    p = _price(c)
    assert p["rate_per_1m"] == 3.0
    assert p["read_mult"] == 0.10 and p["write_mult"] == 1.25


def test_a_deprecated_brain_is_still_priced():
    c, seen = _client([OPUS, OLD], _agent("claude-old", "anthropic", cr=1000))
    p = _price(c)
    assert p["billing"] == "metered" and p["rate_per_1m"] == 5.0
    assert any("status=all" in u for u in seen), seen


def test_the_picker_still_shows_only_active_brains(monkeypatch):
    import urllib.request
    rows = [OPUS, OLD, GPT]
    c, _ = _client(rows, _agent("claude-opus-5-5", "anthropic"))
    payload = json.dumps({"models": rows}).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: io.BytesIO(payload))
    ids = [m["id"] for m in c.post("/api/models/refresh").get_json()["models"]]
    assert "claude-opus-5-5" in ids and "gpt-x" in ids
    assert "claude-old" not in ids


def test_status_report_dollars_use_the_row_rates():
    # 1,000,000 reads at $4 with a 5% read rate saves 0.95 * 4 = $3.80;
    # 100,000 writes at a 25% premium cost 0.25 * 0.1 * 4 = $0.10. Net $3.70.
    c, _ = _client([OPUS], _agent("claude-opus-5-5", "anthropic", cr=1_000_000, cw=100_000))
    report = c.get("/api/status").get_json()["report"]
    assert "3.7000" in report, report


def test_panel_treats_write_mult_one_as_no_premium():
    # The panel must not print "+0% write premium" for write_mult == 1.0.
    assert re.search(r"write_mult\s*>\s*1", PANEL_JS), "chat-cache-panel.js must test write_mult>1 for the premium label"
