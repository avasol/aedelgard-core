"""THE TRUE LEDGER (v0.21.12) — the body keeps the books; the panel reads them.

Field report (2026-07-18): "The cache & context window right now
seems to be a complete load of rubbish in terms of est. saved." He was right,
three times over:

1. A stale hardcoded price table — the current brain wasn't in it, so every
   cached read was silently priced at Sonnet rates (~5x under for an
   Opus-class brain).
2. Sampling, not accounting — savings accumulated client-side from a 12s poll
   of only the LAST call; a long cascade contributed one sample and a page
   reload zeroed the ledger.
3. Half the equation — reads were credited at 90% but the 1.25x premium on
   cache WRITES was never debited.

Now the agent accumulates usage_totals over every API call (mid-cascade and
self-initiated included), /api/usage serves them, prices resolve by model
FAMILY (unknown flagships price as Opus-class, never silently as Sonnet),
and the panel shows NET savings — honestly negative while the cache hasn't
paid for itself yet.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
PANEL_JS = (ROOT / "tower" / "static" / "chat-cache-panel.js").read_text(encoding="utf-8")
COMBINED = TPL + "\n" + PANEL_JS


# ── the agent keeps the books ─────────────────────────────────────────────

class _Usage:
    def __init__(self, inp, cr, cw, out):
        self.input_tokens = inp
        self.cache_read_input_tokens = cr
        self.cache_creation_input_tokens = cw
        self.output_tokens = out


class _Resp:
    def __init__(self, *a):
        self.usage = _Usage(*a)


def _bare_agent():
    from harness.agent import GaladrielAgent
    a = GaladrielAgent.__new__(GaladrielAgent)
    a.last_usage = {}
    a.usage_totals = {"input": 0, "cache_read": 0, "cache_write": 0,
                      "output": 0, "calls": 0, "hit_calls": 0}
    return a


def test_every_call_lands_in_the_totals():
    a = _bare_agent()
    a._log_usage(_Resp(100, 5000, 200, 50))
    a._log_usage(_Resp(20, 5200, 0, 80))
    t = a.usage_totals
    assert t == {"input": 120, "cache_read": 10200, "cache_write": 200,
                 "output": 130, "calls": 2, "hit_calls": 2}
    assert a.last_usage == {"input": 20, "cache_read": 5200,
                            "cache_write": 0, "output": 80}


def test_cold_calls_count_but_do_not_hit():
    a = _bare_agent()
    a._log_usage(_Resp(4000, 0, 3900, 60))
    assert a.usage_totals["calls"] == 1
    assert a.usage_totals["hit_calls"] == 0


def test_log_usage_self_heals_a_missing_ledger():
    # An agent built by an older path (no usage_totals attr) must not crash.
    a = _bare_agent()
    del a.usage_totals
    a._log_usage(_Resp(10, 20, 30, 40))
    assert a.usage_totals["calls"] == 1


def test_totals_initialised_at_construction():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "self.usage_totals" in src.split("def _log_usage")[0]


# ── the tower serves them ─────────────────────────────────────────────────

def test_api_usage_serves_the_totals():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    seg = src.split("def api_usage")[1].split("@app.route")[0]
    assert '"totals"' in seg and "usage_totals" in seg


# ── the panel reads them (and prices honestly) ────────────────────────────

def test_honest_till_reads_the_server_card_never_guesses():
    # THE HONEST TILL (2026-09-28): supersedes the family-name guess. The
    # browser no longer infers a price from the model NAME (which printed a
    # ~19x fiction for a mis-named model). It renders the server's price card
    # and shows dollars ONLY for a metered brain with a real catalogue rate.
    assert "function priceIn()" not in COMBINED          # the name-guess is gone
    assert "PRICE_BY_MODEL" not in COMBINED              # the stale table is gone
    assert "priceCard=u.price" in PANEL_JS               # reads the served card
    assert "priceCard.billing!=='metered'" in PANEL_JS   # dollars gated on metering


def test_savings_are_net_of_the_write_premium():
    # The net formula now lives in computeNet, reading the served card's
    # multipliers: reads*(1-read_mult) - writes*(write_mult-1). No dollars at
    # all when the brain is not metered.
    seg = PANEL_JS.split("function computeNet(t){", 1)[1].split("\n  }", 1)[0]
    assert "reads*(1-rm)" in seg and "wm-1" in seg and "billing!=='metered'" in seg
    # the panel names the honest non-dollar states rather than a fake $0.0000
    assert "no price data" in PANEL_JS and "flat subscription" in PANEL_JS


def test_counters_come_from_totals_not_from_sampling():
    rec = PANEL_JS.split("function recordUsage(u){", 1)[1].split("\n  }", 1)[0]
    # recordUsage is now ONLY the occupancy gauge — no counter math left.
    for forbidden in ("savedUSD", "sessTokens", "turns++", "totReads+="):
        assert forbidden not in rec, f"sampling survived: {forbidden}"
    poll = PANEL_JS.split("function pollUsage(){", 1)[1].split("\n  }", 1)[0]
    assert "applyTotals(u.totals)" in poll


def test_done_event_nudges_the_poll():
    # Totals must land the moment a turn finishes, not up to 12s later.
    assert COMBINED.count("pollUsage();") >= 3  # init + two done paths


def test_labels_tell_the_truth():
    assert "est. saved (net)" in TPL
    assert "tokens this waking" in TPL
    assert "tokens this session" not in TPL
