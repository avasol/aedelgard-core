"""THE STEADY CAPTURE (harness/convo_capture.py) and its seams with the
trims, the rollover, auto-compaction and THE SPILL (Waybread).

1. Capture fires on the first finished turn of a channel after boot, then
   every AEDELGARD_CAPTURE_EVERY turns; 0 or no-palace mode turns it off.
2. An exchange filed by the capture is not filed again when a later trim,
   rollover carry or auto-compaction hands back a rewritten copy.
3. Body-written summary turns (trim bridge, /compress seed) are never filed.
4. A spilled tool result is filed as one line, never its head/tail stub.
5. A trim receipt's archive file is readable even when nothing was new, and
   an archive still mining blocks a concurrent duplicate.
"""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from harness import compaction, convo_capture, palace, palace_convo, rollover
from harness.bridge import inject_bridge


def _thread():
    return [
        {"role": "user", "content": "Which port does Tower use?"},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "run_shell", "input": {"command": "cat cfg"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "port=8080\n" + "x" * 4000}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Tower uses port 8080."}]},
        {"role": "user", "content": "And the keyring?"},
        {"role": "assistant", "content": "local-keyring.enc in the data root."},
    ]


def test_due_first_turn_then_every_n(monkeypatch):
    monkeypatch.setenv("AEDELGARD_CAPTURE_EVERY", "3")
    monkeypatch.delenv("AEDELGARD_NO_PALACE", raising=False)
    counts = {}
    fired = [convo_capture.due(counts, "tower") for _ in range(7)]
    assert fired == [True, False, False, True, False, False, True]


@pytest.mark.parametrize("env", [{"AEDELGARD_CAPTURE_EVERY": "0"},
                                 {"AEDELGARD_NO_PALACE": "1"}])
def test_due_off(monkeypatch, env):
    monkeypatch.delenv("AEDELGARD_CAPTURE_EVERY", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert not any(convo_capture.due({}, "tower") for _ in range(20))


def test_default_every_is_upstream_interval(monkeypatch):
    monkeypatch.delenv("AEDELGARD_CAPTURE_EVERY", raising=False)
    assert convo_capture.every() == 15
    monkeypatch.setenv("AEDELGARD_CAPTURE_EVERY", "nonsense")
    assert convo_capture.every() == 15


def test_capture_skips_automated_channels():
    with patch("asyncio.get_running_loop") as loop:
        assert convo_capture.capture("drone", _thread()) is False
    loop.assert_not_called()


def test_key_survives_auto_compaction_and_spill_and_carry():
    original = _thread()
    _, keys = palace_convo.filter_new_exchanges(original, set())
    assert len(keys) == 2

    # Auto-compaction rewrites the old tool result in place.
    compacted = [dict(m) for m in original]
    compaction.maybe_auto_compact(compacted, budget=10, fresh_messages=0, min_chars=100,
                                   min_saved_tokens=0)
    assert "[AUTO-COMPACTED" in str(compacted[2]["content"])
    assert palace_convo.filter_new_exchanges(compacted, set(keys)) == ([], [])

    # The rollover carry keeps only user words + final answer, with a header.
    carry = rollover.build_carry(original, keep=2, bridge=lambda _older: None)
    assert carry and palace_convo.filter_new_exchanges(carry, set(keys)) == ([], [])


def test_legacy_full_body_hashes_still_count_as_seen():
    ex = _thread()[4:]
    legacy = palace_convo._exchange_content_hash(ex)
    assert palace_convo.filter_new_exchanges(ex, {legacy}) == ([], [])


def test_bridge_and_compress_seed_are_never_filed():
    bridged = inject_bridge(_thread()[4:], "Earlier we found port 8080.")
    kept, keys = palace_convo.filter_new_exchanges(bridged, set())
    assert len(keys) == 1 and "Context bridge" not in str(kept)
    seed = [{"role": "user", "content": "[SYSTEM:COMPRESS] The conversation so far was distilled."},
            {"role": "assistant", "content": "Understood."}]
    assert palace_convo.filter_new_exchanges(seed, set()) == ([], [])


def test_spilled_tool_result_is_one_line_in_the_archive():
    stub = ("head " * 400 + "\n\n[SPILL 0123456789ab] 52,000 chars of tool output kept locally — "
            "read more with spill_read(id=\"0123456789ab\")\n\n" + "tail " * 300)
    msgs = [{"role": "user", "content": "grep it"},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": stub}]},
            {"role": "assistant", "content": "Found it."}]
    text = palace_convo._format_conversation_transcript("tower", msgs, "ts")
    assert "[SPILL" not in text and "head head" not in text
    assert "[tool output left out: 52,000 chars, spilled locally, not memory]" in text


@pytest.mark.anyio
async def test_trim_receipt_file_written_even_when_nothing_new(tmp_path):
    mine = AsyncMock(return_value=True)
    with patch.object(palace, "mine_batch_dir", mine):
        await palace.archive_conversation("tower", _thread(), batch_dir=tmp_path / "conversation_tower_a")
        receipt = tmp_path / "conversation_trim_tower_b"
        await palace.archive_conversation("trim_tower", _thread(), batch_dir=receipt,
                                          keep_readable=True)
    assert mine.await_count == 1
    assert "Which port does Tower use?" in (receipt / f"{receipt.name}.md").read_text(encoding="utf-8")
    assert not (receipt / "new").exists()


@pytest.mark.anyio
async def test_trim_receipt_mines_only_new_exchanges(tmp_path):
    mine = AsyncMock(return_value=True)
    with patch.object(palace, "mine_batch_dir", mine):
        await palace.archive_conversation("tower", _thread()[:4], batch_dir=tmp_path / "conversation_tower_a")
        receipt = tmp_path / "conversation_trim_tower_b"
        await palace.archive_conversation("trim_tower", _thread(), batch_dir=receipt,
                                          keep_readable=True)
    assert mine.await_args.args[0] == receipt / "new"
    mined = (receipt / "new" / f"{receipt.name}.md").read_text(encoding="utf-8")
    assert "And the keyring?" in mined and "Which port" not in mined
    assert "Which port" in (receipt / f"{receipt.name}.md").read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_archive_still_mining_blocks_a_concurrent_duplicate(tmp_path):
    gate = asyncio.Event()
    calls = []

    async def slow_mine(batch_dir, **_kw):
        calls.append(batch_dir)
        await gate.wait()
        return True

    with patch.object(palace, "mine_batch_dir", slow_mine):
        first = asyncio.create_task(palace.archive_conversation(
            "tower", _thread(), batch_dir=tmp_path / "conversation_tower_a"))
        await asyncio.sleep(0)
        await palace.archive_conversation("trim_tower", _thread(),
                                          batch_dir=tmp_path / "conversation_trim_tower_b")
        gate.set()
        await first
    assert len(calls) == 1
    assert len(palace_convo.read_exchange_hash_ledger(tmp_path)) == 2


def test_respond_captures_after_a_finished_turn(monkeypatch):
    import harness.agent as ag
    monkeypatch.setenv("AEDELGARD_CAPTURE_EVERY", "2")
    monkeypatch.delenv("AEDELGARD_NO_PALACE", raising=False)
    a = object.__new__(ag.MindAgent)
    a._running_turns, a._halted_turns, a._turn_plans = set(), set(), {}
    a.memory, a.working_dir, a.last_media, a.conversations = None, ".", {}, {}
    a._maybe_rollover = lambda _ch: None

    async def inner(user_message, channel_id, *_a, **_kw):
        a.conversations.setdefault(channel_id, []).extend(
            [{"role": "user", "content": user_message},
             {"role": "assistant", "content": "ok " + user_message}])
        return "ok"

    a._respond_inner = inner
    seen = []
    monkeypatch.setattr(convo_capture, "capture",
                        lambda ch, msgs: seen.append((ch, len(msgs))))
    for text in ("one", "two", "three"):
        assert asyncio.run(a.respond(text, channel_id="tower", origin="system")) == "ok"
    assert seen == [("tower", 2), ("tower", 6)]
