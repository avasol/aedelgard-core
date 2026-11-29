"""THE HONEST GAUGE (v0.19.1) — the context meter tells occupancy, not odometry.

Field wound (2026-07-12): the panel read "310k / 200k tokens" —
a running SUM of every reply's usage compared against window CAPACITY. Real
numbers, dishonest arithmetic. The fix: the gauge is a snapshot of the latest
call's input prompt (excluding its answer); the running sum survives as its own honestly
labeled row; capacity follows the active brain's real window; and every
metric explains itself on hover.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tower.app import create_tower  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
PANEL_JS = (ROOT / "tower" / "static" / "chat-cache-panel.js").read_text(encoding="utf-8")


# ── the arithmetic ────────────────────────────────────────────────────────

def test_occupancy_is_assigned_not_accumulated():
    assert "ctxTokens=inp+read+create;" in PANEL_JS
    assert "ctxTokens=inp+read+create+outp;" not in PANEL_JS
    assert "ctxTokens+=" not in PANEL_JS, \
        "the odometer bug is back — occupancy must be a snapshot"


def test_the_odometer_survives_honestly_labeled():
    # THE TRUE LEDGER (v0.21.12): the odometer now reads the agent's own
    # totals (applyTotals) instead of client-side sampling, and its label
    # says what it truly spans: everything since the body last woke.
    assert "sessTokens=(t.input||0)+(t.cache_read||0)+(t.cache_write||0)+(t.output||0);" in PANEL_JS
    assert 'id="mSess"' in TEMPLATE
    assert "tokens this waking" in TEMPLATE


def test_gauge_legend_says_right_now():
    assert "context right now" in TEMPLATE
    assert "context this session" not in TEMPLATE


# ── the hover explanations ────────────────────────────────────────────────

def test_every_metric_explains_itself():
    for phrase in (
        "a warm cache makes each reply faster",      # hit-rate
        "served from the provider's cache",          # reads
        "minus any cache-write premium",             # saved is NET (honest till)
        "throughput, not fullness",                  # session odometer
        "compacts older turns; nothing overflows",   # the gauge itself
    ):
        assert phrase in TEMPLATE, f"missing tooltip: {phrase}"


# ── capacity follows the active brain ─────────────────────────────────────

def test_ctx_max_follows_the_api():
    assert "d.context_window" in TEMPLATE
    assert "syncCtxMax(d.context_window)" in TEMPLATE
    assert "CTX_MAX=n;" in PANEL_JS


def test_api_model_reports_context_window(monkeypatch):
    import io
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: io.BytesIO(
        b'{"models":[{"id":"fixture-brain","provider":"local","context_window":32000}]}'))
    class Stub:
        model = "fixture-brain"
        context_window = 200000

    app = create_tower(agent=Stub(), scheduler=None)
    app.config["TESTING"] = True
    d = app.test_client().get("/api/model").get_json()
    assert d["context_window"] == 32000  # catalogue replaces stale boot value


def test_api_model_unknown_uses_documented_fallback(monkeypatch):
    import io
    from harness.agent import CONTEXT_WINDOW_DEFAULT
    monkeypatch.delenv("AGENT_CONTEXT_WINDOW", raising=False)
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: io.BytesIO(b'{"models":[]}'))
    class Bare:
        model = "m"

    app = create_tower(agent=Bare(), scheduler=None)
    app.config["TESTING"] = True
    d = app.test_client().get("/api/model").get_json()
    assert d["context_window"] == CONTEXT_WINDOW_DEFAULT
