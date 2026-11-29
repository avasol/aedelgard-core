"""THE LIVING GAUGE (v0.19.3) — the cache & context panel polls real usage.

Field report (2026-07-12): after the v0.19.2 auto-update
restarted the app, the cache & context tab sat at zeros through a live
17-tool cascade. The panel only ever painted on a *new turn's* done-event
inside the current page session — `lastUsageSig` was named for deduping
"/api/usage records" but nothing ever fetched /api/usage. Three lives were
invisible: restored sessions, mid-cascade API calls, self-initiated turns.

Amended by THE TRUE LEDGER (v0.21.12): the poll now ALSO carries the agent's
own running totals, which drive every counter; recordUsage keeps only the
occupancy gauge. The behavioural tests below pin that split.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
PANEL_JS = (ROOT / "tower" / "static" / "chat-cache-panel.js").read_text(encoding="utf-8")
node = shutil.which("node")


def test_poller_exists_and_repeats():
    assert "function pollUsage()" in PANEL_JS
    assert "fetch('/api/usage')" in PANEL_JS
    assert re.search(r"setInterval\(pollUsage,\s*\d+", PANEL_JS)


def test_poll_normalises_fields_for_signature_dedupe():
    """The /api/usage payload carries extra fields (model, totals); the
    done-event usage does not. The poller must strip to the four counters or
    the same API call would repaint the gauge twice."""
    m = re.search(r"function pollUsage\(\)\{(.*?)\n  \}", PANEL_JS, re.S)
    assert m, "pollUsage not found"
    body = m.group(1)
    assert "n={input:" in body.replace(" ", "")
    for f in ("input", "cache_read", "cache_write", "output"):
        assert f in body


# THE HONEST TILL (2026-09-28): the panel renders a metered price card
# served by /api/usage; tests inject the card directly.
_METERED = ("{billing:'metered',rate_per_1m:15.0,"
            "read_mult:0.10,write_mult:1.25}")


def _panel_js():
    """Extract the live panel block: priceCard + computeNet/moneyText +
    decls + applyTotals + recordUsage, wrapped in a node-runnable harness."""
    decl = re.search(r"var lastUsageSig = '';[^\n]*", PANEL_JS).group(0)
    block = re.search(
        r"var priceCard=null;.*?function recordUsage\(u\)\{.*?\n  \}",
        PANEL_JS, re.S).group(0)
    return f"""
    var document={{getElementById:function(){{return{{textContent:'',style:{{}},title:'',
      classList:{{add:function(){{}},remove:function(){{}}}}}};}}}};
    var setTimeout=function(){{}};
    var CTX_MAX=200000;
    function fmt(n){{return String(n);}}
    function paintCacheHint(){{}}
    {decl}
    {block}
    """


@pytest.mark.skipif(node is None, reason="node not available")
def test_gauge_is_a_snapshot_that_dedupes_and_replaces():
    js = _panel_js() + """
    recordUsage({"input":100,"cache_read":5000,"cache_write":0,"output":50});
    var first=ctxTokens;
    // the poller's normalised copy of the SAME call: deduped, no repaint
    recordUsage({input:100,cache_read:5000,cache_write:0,output:50});
    var afterDupe=ctxTokens;
    // a NEW call REPLACES the snapshot (occupancy, not throughput)
    recordUsage({input:120,cache_read:5100,cache_write:0,output:60});
    process.stdout.write(JSON.stringify({first:first,afterDupe:afterDupe,now:ctxTokens}));
    """
    r = subprocess.run([node, "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:400]
    out = json.loads(r.stdout)
    assert out["first"] == 5100  # HONEST GAUGE: output tokens are not occupancy
    assert out["afterDupe"] == 5100
    assert out["now"] == 5220, "snapshot must replace, never accumulate"


@pytest.mark.skipif(node is None, reason="node not available")
def test_totals_drive_the_counters_from_the_metered_card():
    js = _panel_js() + f"""
    priceCard={_METERED};
    applyTotals({{input:200,cache_read:10000,cache_write:0,output:300,calls:4,hit_calls:3}});
    var warm={{turns:turns,sess:sessTokens,saved:savedUSD}};
    applyTotals({{input:100,cache_read:0,cache_write:4000,output:50,calls:1,hit_calls:0}});
    process.stdout.write(JSON.stringify({{warm:warm,coldSaved:savedUSD}}));
    """
    r = subprocess.run([node, "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:400]
    out = json.loads(r.stdout)
    assert out["warm"]["turns"] == 4
    assert out["warm"]["sess"] == 10500
    # 15/MTok input, reads bill at 0.10x base -> 90% saved on reads
    assert abs(out["warm"]["saved"] - 10000 * 0.90 * 15.0 / 1e6) < 1e-9
    # a cold, write-heavy waking is honestly NEGATIVE (1.25x write premium)
    assert out["coldSaved"] < 0
    assert abs(out["coldSaved"] - (-4000 * 0.25 * 15.0 / 1e6)) < 1e-9


@pytest.mark.skipif(node is None, reason="node not available")
def test_non_metered_brains_show_no_dollars():
    """A flat-subscription (aedk) or local brain has no per-token charge, so
    computeNet must refuse to invent one — the honest-till core."""
    js = _panel_js() + """
    priceCard={billing:'subscription',rate_per_1m:null,read_mult:0.10,write_mult:1.25};
    applyTotals({input:200,cache_read:10000,cache_write:0,output:300,calls:4,hit_calls:3});
    var sub={net:computeNet({cache_read:10000,cache_write:0}),saved:savedUSD};
    priceCard={billing:'free',rate_per_1m:null,read_mult:0,write_mult:0};
    var free={net:computeNet({cache_read:10000,cache_write:0})};
    priceCard={billing:'unknown',rate_per_1m:null,read_mult:0.10,write_mult:1.25};
    var unk={net:computeNet({cache_read:10000,cache_write:0})};
    process.stdout.write(JSON.stringify({sub:sub,free:free,unk:unk}));
    """
    r = subprocess.run([node, "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:400]
    out = json.loads(r.stdout)
    assert out["sub"]["net"] is None and out["sub"]["saved"] == 0
    assert out["free"]["net"] is None
    assert out["unk"]["net"] is None


@pytest.mark.skipif(node is None, reason="node not available")
def test_empty_totals_never_wipe_the_panel():
    js = _panel_js() + """
    applyTotals({input:200,cache_read:10000,cache_write:0,output:300,calls:4,hit_calls:3});
    applyTotals(null);
    applyTotals({});
    applyTotals({calls:0});
    process.stdout.write(JSON.stringify({turns:turns,sess:sessTokens}));
    """
    r = subprocess.run([node, "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:400]
    out = json.loads(r.stdout)
    assert out["turns"] == 4 and out["sess"] == 10500
