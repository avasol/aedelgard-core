"""THE COLD-START FINGERPRINT (docs/SPEC_prefix_fingerprint.md — lever 6).

The ledger can say cache_write was 0 or 4,855. It could not say WHY: a cold
start and a steady append looked alike until you counted writes and reasoned
backwards. This pins the record: a fingerprint of the CACHEABLE prefix (never
the clock) plus an explicit `cold` flag on the row.

Under test:
1. The fingerprint covers the cacheable block only — the dynamic tail (daily
   logs + clock) must not move it.
2. It never raises; a body that does not cache has no prefix and returns None.
3. record() gains prefix_fp / cold ONLY when supplied (old rows unchanged).
4. cold is true only on a write-with-no-read.
5. summary() totals ignore the new fields (THE HONEST TILL, unchanged).
"""
import json
from pathlib import Path

from harness import cost_ledger, prefix_fingerprint

U = {"input": 100, "cache_read": 20, "cache_write": 5, "output": 50}

# The real shape: block 0 cached (stable), block 1 not (dynamic tail).
def _blocks(stable="SOUL + constitution + scars", tail="daily log 2026-11-01 17:45"):
    return [
        {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": tail},
    ]


def _rows(mem):
    p = Path(mem) / "cost_ledger.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ── 1. the fingerprint sees the prefix, not the clock ──────────────────

def test_same_prefix_fingerprints_identically():
    a = prefix_fingerprint.fingerprint(_blocks())
    b = prefix_fingerprint.fingerprint(_blocks())
    assert a == b and isinstance(a, str) and len(a) == 12


def test_changed_stable_block_changes_the_fingerprint():
    a = prefix_fingerprint.fingerprint(_blocks(stable="SOUL v1"))
    b = prefix_fingerprint.fingerprint(_blocks(stable="SOUL v2"))
    assert a != b


def test_the_dynamic_tail_does_not_move_the_fingerprint():
    # The clock and today's log live in block 1 — exactly what must not count.
    a = prefix_fingerprint.fingerprint(_blocks(tail="daily log 2026-11-01 17:45"))
    b = prefix_fingerprint.fingerprint(_blocks(tail="daily log 2026-11-02 08:00"))
    assert a == b


def test_multiple_cached_blocks_join_and_order_matters():
    x = {"type": "text", "text": "A", "cache_control": {"type": "ephemeral"}}
    y = {"type": "text", "text": "B", "cache_control": {"type": "ephemeral"}}
    assert prefix_fingerprint.fingerprint([x, y]) != \
        prefix_fingerprint.fingerprint([y, x])


def test_no_cached_block_means_no_prefix():
    assert prefix_fingerprint.fingerprint(
        [{"type": "text", "text": "only a dynamic tail"}]) is None
    assert prefix_fingerprint.fingerprint([]) is None


def test_fingerprint_never_raises():
    for junk in (None, [None], [{"text": None}], ["a string"], [7], [{}]):
        prefix_fingerprint.fingerprint(junk)


# ── 2/3. the row ───────────────────────────────────────────────────────

def test_record_writes_the_tags_when_supplied(tmp_path):
    cost_ledger.record(tmp_path, "m", "anthropic", U,
                       prefix_fp="abc123def456", cold=True)
    r = _rows(tmp_path)[0]
    assert r["prefix_fp"] == "abc123def456" and r["cold"] is True


def test_record_omits_the_tags_when_not_supplied(tmp_path):
    cost_ledger.record(tmp_path, "m", "anthropic", U)
    r = _rows(tmp_path)[0]
    assert "prefix_fp" not in r and "cold" not in r


def test_cold_is_true_only_on_a_write_with_no_read():
    assert cost_ledger.is_cold(cache_write=4855, cache_read=0) is True
    assert cost_ledger.is_cold(cache_write=252, cache_read=96000) is False
    assert cost_ledger.is_cold(cache_write=0, cache_read=0) is False
    assert cost_ledger.is_cold(cache_write=0, cache_read=96000) is False
    # junk must not raise, and must not claim a cold start
    assert cost_ledger.is_cold(None, None) is False


# ── 4. the totals are untouched ────────────────────────────────────────

def test_summary_totals_ignore_the_new_fields(tmp_path):
    cost_ledger.record(tmp_path, "m", "anthropic", U, prefix_fp="ffffffffffff", cold=True)
    s = cost_ledger.summary(tmp_path)
    assert s["day"] == {"input": 100, "cache_read": 20, "cache_write": 5,
                        "output": 50, "calls": 1}
    assert s["lifetime"]["calls"] == 1
