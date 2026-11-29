"""THE LIFETIME LEDGER — every API call's tokens, kept across wakings.

usage_totals is per-waking by design: it dies with the process. This ledger
keeps the same counts on disk (memory/cost_ledger.jsonl, one line per call) so
the mind can answer "how much have I used, today / this month / ever?" — and
the record travels with the mind.

TOKENS ONLY, never dollars (THE HONEST TILL): a brokered brain is a flat
subscription, a local brain is free, an unpriced brain has no honest price.
Dollars belong to the price card, computed server-side for the current brain.
"""
import io
import json
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import cost_ledger  # noqa: E402

U = {"input": 100, "cache_read": 20, "cache_write": 5, "output": 50}


def _rows(mem):
    p = Path(mem) / "cost_ledger.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_record_appends_one_line_under_the_memory_dir(tmp_path):
    cost_ledger.record(tmp_path, "claude-x", "anthropic", U)
    cost_ledger.record(tmp_path, "claude-x", "anthropic", U)
    rows = _rows(tmp_path)
    assert len(rows) == 2
    r = rows[0]
    assert r["model"] == "claude-x" and r["provider"] == "anthropic"
    assert (r["input"], r["cache_read"], r["cache_write"], r["output"]) == (100, 20, 5, 50)
    assert r["ts"][:10] == date.today().isoformat()


def test_record_never_raises(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    cost_ledger.record(blocker / "sub", "m", "p", U)        # unwritable path
    cost_ledger.record(tmp_path, "m", "p", {"input": None})  # junk usage
    cost_ledger.record(tmp_path, "m", "p", None)            # no usage at all


def test_summary_day_month_lifetime(tmp_path):
    lines = [
        {"ts": "2026-10-05T09:00:00", "model": "a", "provider": "p", "input": 10, "cache_read": 1, "cache_write": 2, "output": 3},
        {"ts": "2026-10-05T10:00:00", "model": "a", "provider": "p", "input": 10, "cache_read": 1, "cache_write": 2, "output": 3},
        {"ts": "2026-10-01T10:00:00", "model": "a", "provider": "p", "input": 100, "cache_read": 0, "cache_write": 0, "output": 0},
        {"ts": "2026-09-30T10:00:00", "model": "a", "provider": "p", "input": 1000, "cache_read": 0, "cache_write": 0, "output": 0},
    ]
    p = tmp_path / "cost_ledger.jsonl"
    p.write_text("\n".join(json.dumps(l) for l in lines) + "\nnot json\n\n", encoding="utf-8")
    s = cost_ledger.summary(tmp_path, today=date(2026, 10, 5))
    assert s["day"] == {"input": 20, "cache_read": 2, "cache_write": 4, "output": 6, "calls": 2}
    assert s["month"]["input"] == 120 and s["month"]["calls"] == 3
    assert s["lifetime"]["input"] == 1120 and s["lifetime"]["calls"] == 4
    assert s["since"] == "2026-09-30"


def test_summary_includes_rolling_rates_and_limits(tmp_path):
    lines = [
        {"ts": "2026-11-19T12:00:10", "model": "gemini-4-argon", "provider": "gemini", "input": 1000, "cache_read": 9000, "cache_write": 0, "output": 500},
        {"ts": "2026-11-19T12:00:40", "model": "gemini-4-argon", "provider": "gemini", "input": 2000, "cache_read": 18000, "cache_write": 0, "output": 1000},
        {"ts": "2026-11-19T15:59:30", "model": "gemini-4-argon", "provider": "gemini", "input": 3000, "cache_read": 27000, "cache_write": 0, "output": 500},
        {"ts": "2026-11-19T15:59:50", "model": "gemini-4-argon", "provider": "gemini", "input": 1000, "cache_read": 9000, "cache_write": 0, "output": 500},
    ]
    p = tmp_path / "cost_ledger.jsonl"
    p.write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
    now = datetime(2026, 11, 19, 16, 0, 0)
    s = cost_ledger.summary(tmp_path, today=now, model="gemini-4-argon", context_window=1048576)
    rates = s["rates"]
    assert rates["rpm_60s"] == 2
    assert rates["tpm_60s"] == 41000
    assert rates["peak_rpm_today"] >= 2
    assert rates["peak_tpm_today"] >= 41000
    assert rates["rpd_today"] == 4
    assert rates["cache_hit_pct_today"] == 90.0
    assert rates["max_prompt_today"] == 30000
    limits = s["limits"]
    assert limits["context_window"] == 1048576
    assert limits["output_limit"] >= 32768
    assert limits["rpm_limit"] >= 150
    assert limits["tpm_limit"] >= 2000000


def test_summary_without_a_ledger_is_zero(tmp_path):
    s = cost_ledger.summary(tmp_path)
    for k in ("day", "month", "lifetime"):
        assert s[k] == {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0, "calls": 0}
    assert s["since"] is None


def test_tokens_only_never_dollars(tmp_path):
    cost_ledger.record(tmp_path, "claude-x", "anthropic", U)
    blob = json.dumps(cost_ledger.summary(tmp_path)) + json.dumps(_rows(tmp_path))
    for word in ("usd", "cost", "price", "$", "dollar"):
        assert word not in blob.lower(), f"ledger speaks money ({word!r}) — THE HONEST TILL"
    assert not hasattr(cost_ledger, "PRICING")


def test_agent_records_every_api_call(tmp_path):
    from harness.agent import GaladrielAgent
    a = GaladrielAgent.__new__(GaladrielAgent)
    a.model = "claude-x"
    a.provider = SimpleNamespace(name="anthropic")
    a.memory = SimpleNamespace(memory_dir=tmp_path)
    a.usage_totals = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0,
                      "calls": 0, "hit_calls": 0}
    resp = SimpleNamespace(usage=SimpleNamespace(
        input_tokens=100, cache_read_input_tokens=20, cache_creation_input_tokens=5,
        output_tokens=50), stop_reason="end_turn", content=[])
    a._log_usage(resp)
    a._log_usage(resp)
    rows = _rows(tmp_path)
    assert len(rows) == 2 and rows[1]["output"] == 50 and rows[1]["provider"] == "anthropic"
    assert a.usage_totals["calls"] == 2  # the per-waking ledger is untouched


def test_api_usage_serves_the_lifetime_ledger(tmp_path):
    from tower.app import create_tower
    import urllib.request
    cost_ledger.record(tmp_path, "claude-x", "anthropic", U)
    a = MagicMock()
    a.model = "claude-x"
    a.context_window = 1048576
    a.provider = SimpleNamespace(name="anthropic", _last_used=None, _rungs=[], _active=0)
    a.memory = SimpleNamespace(memory_dir=tmp_path, config_dir=tmp_path)
    a.last_usage = dict(U)
    a.usage_totals = {"input": 100, "cache_read": 20, "cache_write": 5, "output": 50,
                      "calls": 1, "hit_calls": 1}
    orig = urllib.request.urlopen
    urllib.request.urlopen = lambda *x, **k: io.BytesIO(b'{"models":[]}')
    try:
        app = create_tower(agent=a, scheduler=None)
        app.config["TESTING"] = True
        body = app.test_client().get("/api/usage").get_json()
    finally:
        urllib.request.urlopen = orig
    assert body["lifetime"]["lifetime"]["calls"] == 1
    assert body["lifetime"]["day"]["input"] == 100
    assert "rates" in body["lifetime"] and "limits" in body["lifetime"]
    assert "totals" in body and "price" in body  # existing keys unchanged


# ── recent(): the newest calls, one row each (the Status page's cache panel) ──

def _write(mem, lines):
    (Path(mem) / "cost_ledger.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _line(ts, **kw):
    row = {"ts": ts, "model": "m", "provider": "p", "input": 10, "cache_read": 0,
           "cache_write": 0, "output": 1}
    row.update(kw)
    return json.dumps(row)


def test_recent_returns_the_newest_calls_first_and_honours_n(tmp_path):
    _write(tmp_path, [_line(f"2026-11-27T10:00:{i:02d}", input=i) for i in range(5)])
    rows = cost_ledger.recent(tmp_path, 3)
    assert [r["input"] for r in rows] == [4, 3, 2]
    assert rows[0]["ts"] == "2026-11-27T10:00:04"
    assert len(cost_ledger.recent(tmp_path, 50)) == 5


def test_recent_rows_carry_the_counts_the_channel_and_the_cold_flag(tmp_path):
    _write(tmp_path, [
        _line("2026-11-27T10:00:00", cache_read=900, channel="tower", cold=False),
        _line("2026-11-27T10:00:01", cache_write=800, cold=True),
        _line("2026-11-27T10:00:02", cache_write=700),          # an old row: no cold key
    ])
    old, cold, warm = cost_ledger.recent(tmp_path, 3)
    assert warm == {"ts": "2026-11-27T10:00:00", "model": "m", "provider": "p", "input": 10,
                    "cache_read": 900, "cache_write": 0, "output": 1,
                    "channel": "tower", "cold": False}
    assert cold["cold"] is True and cold["channel"] is None
    assert old["cold"] is True          # derived the way record() derives it


def test_recent_skips_what_it_cannot_read_and_never_raises(tmp_path):
    assert cost_ledger.recent(tmp_path) == []                  # no ledger at all
    _write(tmp_path, ["not json", "[1, 2]", _line("2026-11-27T10:00:00", input="junk"), ""])
    rows = cost_ledger.recent(tmp_path)
    assert len(rows) == 1 and rows[0]["input"] == 0
    assert cost_ledger.recent(tmp_path, 0) == []
    assert cost_ledger.recent(tmp_path, "many") == []
    assert cost_ledger.recent(None) == []
