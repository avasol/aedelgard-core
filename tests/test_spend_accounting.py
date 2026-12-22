"""The four ways the dollar figures used to come out low. Every price here is made up."""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from harness import cost_ledger, drone_service, economy, price_book  # noqa: E402

M = 1_000_000
STEPPED = {"id": "long", "provider": "openai",
           "cost": {"input_per_1m": 10.0, "output_per_1m": 50.0, "cached_input_per_1m": 1.0},
           "cost_ladder": {"context_step": {"above_tokens": 272_000, "input_per_1m": 20.0,
                                            "output_per_1m": 75.0, "cached_input_per_1m": 2.0}}}
CLAUDE = {"id": "claude-x", "provider": "anthropic",
          "cost": {"input_per_1m": 4.0, "output_per_1m": 20.0, "cache_write_per_1m": 5.0}}


def _report(root, rows, catalogue=None, drone=()):
    (root / "memory").mkdir(exist_ok=True)
    (root / "drone").mkdir(exist_ok=True)
    (root / "aedelsten-catalogue.json").write_text(
        json.dumps(catalogue or {"models": [STEPPED, CLAUDE]}), encoding="utf-8")
    for path, lines in (("memory/cost_ledger.jsonl", rows), ("drone/ledger.jsonl", drone)):
        (root / path).write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")
    return economy.report(root, today=date(2026, 12, 1))


def _row(model, provider, ts="2026-11-30T10:00:00", inp=0, read=0, write=0, out=0, **extra):
    return dict(ts=ts, model=model, provider=provider, input=inp, cache_read=read,
                cache_write=write, output=out, **extra)


def test_a_prompt_over_the_step_bills_the_whole_call_at_the_higher_tier(tmp_path):
    under = _report(tmp_path, [_row("long", "openai", inp=72_000, read=200_000, out=1000)])
    assert under["period"]["usd"] == pytest.approx(0.72 + 0.20 + 0.05)
    over = _report(tmp_path, [_row("long", "openai", inp=73_000, read=200_000, out=1000)])
    assert over["period"]["usd"] == pytest.approx(1.46 + 0.40 + 0.075)
    assert over["period"]["no_cache_usd"] == pytest.approx(273_000 * 20 / M + 0.075)


@pytest.mark.parametrize("row, usd", [
    (dict(cache_write_1h=M), 8.0),                       # recorded: all 1-hour, 2x input
    (dict(cache_write_1h=0), 5.0),                       # recorded: all 5-minute
    (dict(), 8.0),                                       # older row, after the 1-hour change
    (dict(ts="2026-10-24T10:00:00"), 5.0),               # older row, before it
])
def test_one_hour_cache_writes_bill_at_twice_input(tmp_path, row, usd):
    report = _report(tmp_path, [_row("claude-x", "anthropic", write=M, **row)])
    assert report["period"]["usd"] == pytest.approx(usd)


def test_ledger_records_the_one_hour_share(tmp_path):
    usage = type("U", (), {"input_tokens": 1, "cache_creation_input_tokens": 7, "output_tokens": 1,
                           "cache_creation": type("C", (), {"ephemeral_1h_input_tokens": 7})()})()
    cost_ledger.record_response(tmp_path, "m", "anthropic", type("R", (), {"usage": usage})(), "x")
    assert json.loads((tmp_path / "cost_ledger.jsonl").read_text())["cache_write_1h"] == 7


def test_the_price_book_keeps_retired_prices_and_tiers(tmp_path):
    old = {"models": [{"id": "gone", "provider": "openai",
                       "cost": {"input_per_1m": 3.0, "output_per_1m": 9.0}}]}
    fresh = [STEPPED, {"id": "gone", "provider": "openai", "cost": {"input_per_1m": None}}]
    book = price_book.merge(old, fresh)
    book = price_book.merge({"prices": book, "models": [{k: STEPPED[k] for k in ("id", "provider", "cost")}]}, [])
    by_id = {e["id"]: e for e in book}
    assert by_id["gone"]["cost"]["input_per_1m"] == 3.0
    assert by_id["long"]["context_step"]["above_tokens"] == 272_000
    report = _report(tmp_path, [_row("gone", "openai", inp=M)], {"models": [], "prices": book})
    assert report["period"]["usd"] == pytest.approx(3.0) and report["period"]["unpriced_calls"] == 0


def test_drone_jobs_cut_off_keep_their_spend_and_unpriced_ones_say_so(tmp_path):
    def start(job, source="openai"):
        return {"event": "start", "job_id": job, "model": job, "source": source}

    def call(job, usd, step=1):
        return {"event": "call", "job_id": job, "step": step, "input": 100, "output": 5, "usd": usd}

    drone = [start("cut"), call("cut", 0.25), call("cut", 0.5, 2),
             start("blank"), call("blank", 0), {"event": "end", "job_id": "blank", "steps": 1, "usd": 0},
             start("home", "local"), call("home", 0), {"event": "end", "job_id": "home", "steps": 1, "usd": 0}]
    d = _report(tmp_path, [], drone=drone)["drone"]
    models = {m["model"]: m for m in d["models"]}
    assert models["cut"]["usd"] == pytest.approx(0.75) and models["cut"]["steps"] == 2
    assert (models["blank"]["unpriced_jobs"], models["home"]["unpriced_jobs"], d["unpriced_jobs"]) == (1, 0, 1)


def test_drone_price_follows_the_long_prompt_tier():
    price = drone_service.price_for(STEPPED)
    assert price({"prompt_tokens": 100_000}) == pytest.approx(1.0)
    assert price({"prompt_tokens": 300_000}) == pytest.approx(6.0)
