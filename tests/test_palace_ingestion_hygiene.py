"""Acceptance tests for Palace ingestion hygiene.

Verifies:
1. Automated background channels (drone, heartbeat, reflection, steward and
   their trim_/request_too_large_/max_tokens_ variants) are excluded from
   archive_conversation() and do not produce dangling trim archive receipts.
2. Per-exchange SHA-256 content-hash deduplication skips whole-batch repeats
   and strips already-archived exchanges from partially overlapping batches.
3. Failed mines do not poison the hash ledger, and the ledger is FIFO-bounded.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from harness import palace, palace_convo


def _exchanges():
    return [
        {"role": "user", "content": "What port does Tower listen on?"},
        {"role": "assistant", "content": "Tower listens on loopback port 8080."},
        {"role": "user", "content": "Where is the local keyring stored?"},
        {"role": "assistant", "content": "Inside local-keyring.enc in the data root."},
    ]


def _third_exchange():
    return [
        {"role": "user", "content": "How are unit tests executed?"},
        {"role": "assistant", "content": "Run pytest from the project virtual environment."},
    ]


@pytest.mark.parametrize(
    "channel_id",
    [
        "drone",
        "DRONE",
        "trim_drone",
        "request_too_large_drone",
        "max_tokens_drone",
        "heartbeat",
        "trim_heartbeat",
        "reflection",
        "trim_reflection",
        "steward",
        "request_too_large_steward",
    ],
)
def test_excluded_archive_channels_true(channel_id):
    assert palace_convo.is_excluded_archive_channel(channel_id) is True
    assert palace.is_excluded_archive_channel(channel_id) is True


@pytest.mark.parametrize(
    "channel_id",
    [
        "tower",
        "default",
        "trim_tower",
        "request_too_large_tower",
        "1476176768099553402",
        "trim_1476176768099553402",
        "dead_drop",
        "morning",
        "goodnight",
        "",
        None,
    ],
)
def test_user_and_deliberate_channels_not_excluded(channel_id):
    assert palace_convo.is_excluded_archive_channel(channel_id) is False


def test_split_exchanges_keeps_tool_roundtrip_inside_single_exchange():
    msgs = [
        {"role": "user", "content": "Check git status"},
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": "run_shell", "input": {"command": "git status"}}],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "clean"}],
        },
        {"role": "assistant", "content": "Working tree is clean."},
        {"role": "user", "content": "Thanks"},
        {"role": "assistant", "content": "Anytime."},
    ]
    groups = palace_convo._split_exchanges(msgs)
    assert len(groups) == 2
    assert len(groups[0]) == 4
    assert len(groups[1]) == 2


def test_filter_new_exchanges_dedups_seen_and_in_batch_repeats():
    ex = _exchanges()
    dup_batch = ex + ex[:2] + _third_exchange()

    kept, hashes = palace_convo.filter_new_exchanges(dup_batch, set())
    assert len(hashes) == 3
    assert len(kept) == 6  # 3 unique exchanges (2 messages each)

    # Re-filtering with first two hashes seen keeps only the third exchange
    kept2, hashes2 = palace_convo.filter_new_exchanges(ex + _third_exchange(), set(hashes[:2]))
    assert len(hashes2) == 1
    assert hashes2[0] == hashes[2]
    assert len(kept2) == 2
    assert kept2[0]["content"] == "How are unit tests executed?"


def test_exchange_hash_ledger_roundtrip_corrupt_recovery_and_fifo_cap(tmp_path):
    assert palace_convo.read_exchange_hash_ledger(tmp_path) == []

    # Corrupt file recovers gracefully
    (tmp_path / palace_convo.CONVO_HASH_LEDGER).write_text("{not json", encoding="utf-8")
    assert palace_convo.read_exchange_hash_ledger(tmp_path) == []

    palace_convo.record_exchange_hashes(tmp_path, ["h1", "h2", "h3"], max_entries=4)
    assert palace_convo.read_exchange_hash_ledger(tmp_path) == ["h1", "h2", "h3"]

    # Duplicate h2 is ignored; h4 and h5 evict oldest (h1) under cap=4
    palace_convo.record_exchange_hashes(tmp_path, ["h2", "h4", "h5"], max_entries=4)
    assert palace_convo.read_exchange_hash_ledger(tmp_path) == ["h2", "h3", "h4", "h5"]


@pytest.mark.anyio
async def test_archive_conversation_skips_excluded_channels(tmp_path):
    mock_mine = AsyncMock(return_value=True)
    with patch.object(palace, "mine_batch_dir", mock_mine):
        for ch in ("drone", "trim_drone", "heartbeat", "reflection", "steward"):
            batch_dir = tmp_path / f"conversation_{ch}_2026-12-15T10-00-00"
            await palace.archive_conversation(ch, _exchanges(), batch_dir=batch_dir)
            assert not batch_dir.exists()

    mock_mine.assert_not_awaited()


@pytest.mark.anyio
async def test_archive_conversation_dedups_full_and_partial_overlaps(tmp_path):
    mock_mine = AsyncMock(return_value=True)
    b1 = tmp_path / "conversation_tower_2026-12-15T10-00-01"
    b2 = tmp_path / "conversation_tower_2026-12-15T10-00-02"
    b3 = tmp_path / "conversation_tower_2026-12-15T10-00-03"

    with patch.object(palace, "mine_batch_dir", mock_mine):
        # First archive writes and mines both exchanges
        await palace.archive_conversation("tower", _exchanges(), batch_dir=b1)
        assert mock_mine.await_count == 1
        assert (b1 / f"{b1.name}.md").exists()

        # Exact repeat is completely skipped (no file written, no mine call)
        await palace.archive_conversation("tower", _exchanges(), batch_dir=b2)
        assert mock_mine.await_count == 1
        assert not b2.exists()

        # Partial overlap (2 seen + 1 new) writes ONLY the new exchange
        await palace.archive_conversation("tower", _exchanges() + _third_exchange(), batch_dir=b3)
        assert mock_mine.await_count == 2
        written = (b3 / f"{b3.name}.md").read_text(encoding="utf-8")
        assert "How are unit tests executed?" in written
        assert "What port does Tower listen on?" not in written
        assert "Where is the local keyring stored?" not in written


@pytest.mark.anyio
async def test_archive_conversation_does_not_record_hashes_when_mine_fails(tmp_path):
    mock_mine = AsyncMock(return_value=False)
    b1 = tmp_path / "conversation_tower_2026-12-15T10-01-01"
    b2 = tmp_path / "conversation_tower_2026-12-15T10-01-02"

    with patch.object(palace, "mine_batch_dir", mock_mine):
        await palace.archive_conversation("tower", _exchanges(), batch_dir=b1)
        assert mock_mine.await_count == 1
        assert palace_convo.read_exchange_hash_ledger(tmp_path) == []

        # Retry succeeds and records hashes
        mock_mine.return_value = True
        await palace.archive_conversation("tower", _exchanges(), batch_dir=b2)
        assert mock_mine.await_count == 2
        assert len(palace_convo.read_exchange_hash_ledger(tmp_path)) == 2


def test_archive_dropped_slice_skips_excluded_channel_receipt():
    from harness.agent import MindAgent

    agent = MindAgent.__new__(MindAgent)
    agent._post_recovery_archive_tag = {}
    agent.journal = MagicMock()

    with patch("asyncio.create_task") as mock_task:
        agent._archive_dropped_slice("drone", _exchanges())

    mock_task.assert_not_called()
    assert "drone" not in agent._post_recovery_archive_tag
    agent.journal.append.assert_called_once()
