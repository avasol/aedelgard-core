"""The journal fallback must emit the bounded, sanitized body it builds.

Regression guard for the LOST SANITIZATION (found 2026-11-02 by reading the
shipped source): `_journal_fallback` computed `item_content` — trimmed to
`max_chars` and scrubbed of base64 runs — and then interpolated `content`
instead, so both bounds were thrown away. The `max_chars=400` contract, and
the I-002 hygiene gate that claimed "journal fallback" among its call sites,
were both nominal.

Nothing here asserts an INTERNAL detail: each test states the contract the
caller relies on — a recall hit is short enough to read, and a binary run is
never carried into the prompt.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from harness import palace
from harness.journal import ConversationJournal


@pytest.fixture()
def journal(tmp_path):
    j = ConversationJournal(tmp_path)
    yield j
    palace.register_journal(None)  # never leak into other tests


def _write_journal_item(j, *, ts, channel="tower", role="assistant", content=""):
    item = {"id": "t", "ts": ts, "channel": channel, "role": role,
            "content": content}
    day_file = j.dir / f"{ts[:10]}.jsonl"
    with open(day_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(item) + "\n")


def _iso(minutes_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()


def _body_of(out: str) -> str:
    """The content after the `- `ts` [channel/role] ` prefix on the hit line."""
    return out.splitlines()[-1].split("] ", 1)[-1]


class TestJournalFallbackBounds:
    def test_long_entry_is_trimmed_to_max_chars(self, journal):
        """A 2000-char entry must not arrive whole — the caller asked for 400."""
        _write_journal_item(
            journal, ts=_iso(60),
            content="longrecalltopic " + "word " * 400)
        palace.register_journal(journal)
        out = palace._journal_fallback("longrecalltopic", max_chars=400)
        body = _body_of(out)
        assert len(body) <= 401, f"emitted {len(body)} chars for max_chars=400"
        assert body.endswith("…")

    def test_default_budget_is_honoured(self, journal):
        """No max_chars passed -> the 400 default must still bind."""
        _write_journal_item(
            journal, ts=_iso(60),
            content="defaultbudgettopic " + "verb " * 350)
        palace.register_journal(journal)
        body = _body_of(palace._journal_fallback("defaultbudgettopic"))
        assert len(body) <= 401, f"emitted {len(body)} chars under the default"

    def test_embedded_base64_run_is_scrubbed(self, journal):
        """A binary run in a recall hit must never reach the prompt."""
        b64 = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=" * 10
        _write_journal_item(
            journal, ts=_iso(60),
            content=f"pixelpayload words here EMBEDDED {b64} tail")
        palace.register_journal(journal)
        out = palace._journal_fallback("pixelpayload", max_chars=400)
        assert "[binary omitted]" in out
        assert b64[:30] not in out

    def test_raw_newlines_stay_flattened(self, journal):
        """One hit is one line — a multi-line entry must not break the list."""
        _write_journal_item(
            journal, ts=_iso(60),
            content="flattentopic first part\nsecond part\nthird part")
        palace.register_journal(journal)
        out = palace._journal_fallback("flattentopic")
        hit = out.splitlines()[-1]
        assert "\n" not in hit
        assert "second part" in hit and "third part" in hit
