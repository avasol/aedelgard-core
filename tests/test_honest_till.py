"""THE HONEST TILL (2026-09-28) — the cache & context panel stops guessing money.

Field report (2026-09-28, body running claude-opus-5-5): the
"est. saved (net)" figure "continues to lie". The panel was printing a dollar
figure derived from the model's NAME (haiku/sonnet/else-Opus-15). Four faults,
all fixed here:

1. Name-guess, not real price — a brain the table never heard of fell to
   $15/MTok (the screenshot's brain priced as Opus).
2. Anthropic-only cache arithmetic applied to every provider.
3. A category error: a brokered (flat-subscription aedk) or local brain is
   NOT billed per token, so any dollar figure is fiction.
4. A tooltip that implied the dollars were real.

Now the price card is computed ONCE, server-side ({billing, rate_per_1m,
read_mult, write_mult}), served by /api/usage, and the panel is display-only:
dollars appear ONLY for billing == "metered" with a real catalogue price.
"""

import io
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tower.app import create_tower  # noqa: E402

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
PANEL_JS = (ROOT / "tower" / "static" / "chat-cache-panel.js").read_text(encoding="utf-8")


def _agent(model, provider_name, cr=0, cw=0):
    a = MagicMock()
    a.model = model
    # A real provider object (not a MagicMock) so _provider_name reads a name.
    a.provider = SimpleNamespace(name=provider_name, _last_used=None,
                                 _rungs=[], _active=0)
    a.last_usage = {"input": 100, "cache_read": cr, "cache_write": cw, "output": 50}
    a.usage_totals = {"input": 100, "cache_read": cr, "cache_write": cw,
                      "output": 50, "calls": 1, "hit_calls": 1 if cr else 0}
    return a


def _with_catalogue(catalogue_bytes, agent):
    import urllib.request
    orig = urllib.request.urlopen
    urllib.request.urlopen = lambda *a, **k: io.BytesIO(catalogue_bytes)
    try:
        app = create_tower(agent=agent, scheduler=None)
        app.config["TESTING"] = True
        return app.test_client()
    finally:
        urllib.request.urlopen = orig


_PRICED = b'{"models":[{"id":"priced-brain","provider":"anthropic",' \
          b'"cost":{"input_per_1m":15.0},"context_window":200000}]}'


def _price(client):
    return client.get("/api/usage").get_json()["price"]


def test_priced_metered_brain_serves_a_real_rate():
    c = _with_catalogue(_PRICED, _agent("priced-brain", "anthropic", cr=10000, cw=2000))
    p = _price(c)
    assert p["billing"] == "metered"
    assert p["rate_per_1m"] == 15.0
    assert p["read_mult"] == 0.10 and p["write_mult"] == 1.25


def test_brokered_brain_is_not_metered_no_dollars():
    # The aedk broker is a flat subscription: tokens are real, dollars are not.
    c = _with_catalogue(b'{"models":[]}', _agent("aedk-brain", "aedelgard", cr=9999))
    p = _price(c)
    assert p["billing"] == "subscription" and p["rate_per_1m"] is None


def test_local_brain_is_free_no_dollars():
    c = _with_catalogue(b'{"models":[]}', _agent("qwen-local", "local", cr=9999))
    p = _price(c)
    assert p["billing"] == "free" and p["rate_per_1m"] is None


def test_unpriced_brain_is_unknown_never_invented():
    # A per-token provider with no catalogue price must NOT be guessed at $15.
    c = _with_catalogue(b'{"models":[]}', _agent("mystery-brain", "anthropic", cr=9999))
    p = _price(c)
    assert p["billing"] == "unknown" and p["rate_per_1m"] is None


def test_status_ledger_never_names_a_family_rate():
    c = _with_catalogue(b'{"models":[]}', _agent("mystery-brain", "anthropic", cr=9000, cw=2000))
    rep = c.get("/api/status").get_json()["report"]
    assert "true ledger" in rep
    assert "family rate" not in rep          # the old invented-rate line
    assert "not applicable" in rep or "unavailable" in rep


def test_status_ledger_prints_real_dollars_when_metered():
    c = _with_catalogue(_PRICED, _agent("priced-brain", "anthropic", cr=10000, cw=2000))
    rep = c.get("/api/status").get_json()["report"]
    # (10000*0.90 - 2000*0.25) * 15 / 1e6 = 0.1275
    assert "$0.1275" in rep and "$15.00/MTok input" in rep


def test_panel_refuses_to_guess_in_the_browser():
    # No family-name price function survives; dollars are gated on metering.
    combined = TPL + "\n" + PANEL_JS
    assert "function priceIn()" not in combined
    assert "PRICE_BY_MODEL" not in combined
    assert "priceCard.billing!=='metered'" in PANEL_JS
    for honest in ("flat subscription", "no price data", "n/a \u00b7 local brain"):
        assert honest in PANEL_JS, f"missing honest state: {honest}"
