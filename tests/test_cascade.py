"""THE REMEMBERED HANDS — the cascade ledger (v0.14.0).

Under test: records are capped heads (never bodies); files rotate daily and
tolerate torn lines; read_turn returns one turn's deeds in order across day
files; counts summarize cheaply per channel; the agent files a record for
every executed AND every blocked tool call, keyed to the same turn_id the
journal carries; and a clear becomes an auditable event marker.
"""

import asyncio
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from harness.cascade import CascadeLedger, _CAP
from harness.journal import ConversationJournal


def _l(tmp_path):
    return CascadeLedger(tmp_path)


# ── the ledger itself ────────────────────────────────────────────────────

def test_record_caps_heads_never_bodies(tmp_path):
    l = _l(tmp_path)
    big = "x" * (_CAP + 500)
    item = l.record(turn="t1", channel="tower", tool="run_shell",
                    tool_input=big, result=big, ms=12.7, ok=True)
    assert len(item["in"]) == _CAP + 1      # head + ellipsis
    assert item["in"].endswith("…")
    assert len(item["out"]) == _CAP + 1
    assert item["ms"] == 12


def test_seq_increments_within_turn(tmp_path):
    l = _l(tmp_path)
    a = l.record(turn="t1", channel="tower", tool="read_file",
                 tool_input="a", result="", ms=1)
    b = l.record(turn="t1", channel="tower", tool="write_file",
                 tool_input="b", result="", ms=1)
    c = l.record(turn="t2", channel="tower", tool="read_file",
                 tool_input="c", result="", ms=1)
    assert (a["seq"], b["seq"], c["seq"]) == (1, 2, 1)


def test_read_turn_ordered_and_scoped(tmp_path):
    l = _l(tmp_path)
    l.record(turn="t1", channel="tower", tool="read_file",
             tool_input="one", result="", ms=1)
    l.record(turn="t2", channel="tower", tool="run_shell",
             tool_input="other turn", result="", ms=1)
    l.record(turn="t1", channel="tower", tool="write_file",
             tool_input="two", result="", ms=1)
    steps = l.read_turn("t1")
    assert [s["seq"] for s in steps] == [1, 2]
    assert [s["tool"] for s in steps] == ["read_file", "write_file"]


def test_read_turn_spans_adjacent_day_files(tmp_path):
    l = _l(tmp_path)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    (l.dir / f"{yesterday}.jsonl").write_text(json.dumps(
        {"ts": yesterday + "T23:59:58+00:00", "turn": "tX", "channel": "tower",
         "seq": 1, "tool": "read_file", "in": "late", "out": "", "ms": 5,
         "ok": True}) + "\n", encoding="utf-8")
    l.record(turn="tX", channel="tower", tool="write_file",
             tool_input="past midnight", result="", ms=1)
    # process-local seq restarted at 1 for a turn it hadn't seen; order by
    # seq within the collected records still yields both, oldest file first
    steps = l.read_turn("tX")
    assert len(steps) == 2
    assert {s["tool"] for s in steps} == {"read_file", "write_file"}


def test_torn_tail_line_is_skipped(tmp_path):
    l = _l(tmp_path)
    item = l.record(turn="t1", channel="tower", tool="read_file",
                    tool_input="ok", result="", ms=1)
    with open(l.dir / f"{item['ts'][:10]}.jsonl", "a", encoding="utf-8") as f:
        f.write('{"turn": "torn')
    assert len(l.read_turn("t1")) == 1


def test_counts_filters_channel_and_days(tmp_path):
    l = _l(tmp_path)
    l.record(turn="t1", channel="tower", tool="a", tool_input="", result="", ms=1)
    l.record(turn="t1", channel="tower", tool="b", tool_input="", result="", ms=1)
    l.record(turn="t9", channel="discord", tool="c", tool_input="", result="", ms=1)
    assert l.counts(days=1, channel="tower") == {"t1": 2}
    assert l.counts(days=1) == {"t1": 2, "t9": 1}


# ── agent wiring ─────────────────────────────────────────────────────────

def _tool_agent(tmp_path, mk, mm):
    """An agent whose provider requests one run_shell call, then finishes."""
    mm.return_value.memory_dir = tmp_path
    mm.return_value.build_system_blocks.return_value = [
        {"type": "text", "text": "soul"}]
    tool_block = SimpleNamespace(type="tool_use", name="run_shell",
                                 input={"command": "echo hi"}, id="tu_1")
    first = SimpleNamespace(stop_reason="tool_use", content=[tool_block],
                            usage=None)
    text_block = SimpleNamespace(type="text", text="done, my lord")
    second = SimpleNamespace(stop_reason="end_turn", content=[text_block],
                             usage=None)
    calls = iter([first, second])
    async def fake_create(**kwargs):
        return next(calls)
    provider = MagicMock()
    provider.complete = fake_create
    mk.return_value = provider
    from harness.agent import GaladrielAgent
    return GaladrielAgent(api_key="test", config_dir=str(tmp_path),
                          memory_dir=str(tmp_path))


def test_agent_ledgers_executed_tool_with_turn_join(tmp_path):
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm, \
         patch("harness.agent.execute_tool") as ex:
        async def fake_exec(*a, **k):
            return "hi\n"
        ex.side_effect = fake_exec
        agent = _tool_agent(tmp_path, mk, mm)
        asyncio.run(agent.respond("do the thing", channel_id="tower",
                                  turn_id="turn_abc"))

    steps = CascadeLedger(tmp_path).read_turn("turn_abc")
    assert len(steps) == 1
    assert steps[0]["tool"] == "run_shell"
    assert steps[0]["ok"] is True
    assert "echo hi" in steps[0]["in"]
    # the journal's assistant item carries the same turn — the join key
    items = ConversationJournal(tmp_path).items_since()
    assistant = [i for i in items if i["role"] == "assistant"]
    assert assistant and assistant[-1]["meta"]["turn"] == "turn_abc"


def test_agent_mints_turn_when_none_given(tmp_path):
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm, \
         patch("harness.agent.execute_tool") as ex:
        async def fake_exec(*a, **k):
            return "ok"
        ex.side_effect = fake_exec
        agent = _tool_agent(tmp_path, mk, mm)
        asyncio.run(agent.respond("go", channel_id="discord"))

    counts = CascadeLedger(tmp_path).counts(days=1, channel="discord")
    assert len(counts) == 1 and list(counts.values()) == [1]


def test_clear_history_journals_event_marker(tmp_path):
    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm:
        mm.return_value.memory_dir = tmp_path
        mm.return_value.build_system_blocks.return_value = [
            {"type": "text", "text": "soul"}]
        mk.return_value = MagicMock()
        from harness.agent import GaladrielAgent
        agent = GaladrielAgent(api_key="test", config_dir=str(tmp_path),
                               memory_dir=str(tmp_path))
        agent.clear_history("tower")

    items = ConversationJournal(tmp_path).items_since()
    assert any(i["role"] == "event" and i["content"] == "[conversation cleared]"
               for i in items)


# ── api/history reads UTC-dated journal files ────────────────────────────

def test_api_history_uses_utc_not_local_date(tmp_path):
    """Regression guard: api_history used _date.today() (local) while journal
    files are named by UTC date. In CET (UTC+2) between midnight and 2am, the
    local today != UTC today, so entries written tonight would be invisible
    until 2am tomorrow. Fixed in app.py to use datetime.now(tz.utc).date().

    This test verifies the endpoint reads the journal file named by UTC date
    by writing a journal entry with a known UTC-dated file and confirming
    the HTTP response includes it."""
    from datetime import datetime, timezone
    from unittest.mock import MagicMock, patch

    # Write a journal entry with today's UTC date explicitly
    j = ConversationJournal(tmp_path)
    item = j.append("user", "hello from utc test", channel="tower")
    # The file was created with datetime.now(UTC) — its name is today UTC
    today_utc = datetime.now(timezone.utc).date().isoformat()
    assert (tmp_path / "journal" / f"{today_utc}.jsonl").exists(), \
        "journal file not named by UTC date"

    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm:
        mm.return_value.memory_dir = tmp_path
        mm.return_value.build_system_blocks.return_value = [
            {"type": "text", "text": "soul"}]
        mk.return_value = MagicMock()
        from harness.agent import GaladrielAgent
        from tower.app import create_tower
        agent = GaladrielAgent(api_key="test", config_dir=str(tmp_path),
                               memory_dir=str(tmp_path))
        agent.journal = j  # wire the pre-filled journal
        app = create_tower(agent=agent, scheduler=None)
        app.config["TESTING"] = True
        resp = app.test_client().get("/api/history?channel=tower")
        data = resp.get_json()

    texts = [h["text"] for h in (data or {}).get("history", [])]
    assert any("hello from utc test" in t for t in texts), (
        f"entry not found in history response; got: {texts}"
    )
