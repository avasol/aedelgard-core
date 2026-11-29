"""Acceptance tests for automatic local pre-150k middle compaction & archive logging (SPEC §2.4)."""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import compaction  # noqa: E402


def _make_long_tool_output(label: str, repeats: int = 80) -> str:
    return "\n".join(
        f"Line {i}: {label} processed record {i} with verified checksum abcdef{i:04d} in module worker_{i % 5}."
        for i in range(repeats)
    )


def _build_thread(num_old_tool_turns: int = 4, num_recent_turns: int = 12) -> list[dict]:
    msgs: list[dict] = []
    for i in range(num_old_tool_turns):
        msgs.append({"role": "user", "content": f"Inspect item {i}"})
        msgs.append({
            "role": "assistant",
            "content": [{"type": "tool_use", "id": f"toolu_{i}", "name": "read_file", "input": {"path": f"f{i}.py"}}],
        })
        msgs.append({
            "role": "user",
            "content": [{
                "type": "tool_result",
                "tool_use_id": f"toolu_{i}",
                "content": _make_long_tool_output(f"artifact_{i}"),
            }],
        })
        msgs.append({"role": "assistant", "content": f"Reviewed item {i}."})
    for j in range(num_recent_turns):
        msgs.append({"role": "user", "content": f"Recent question {j}"})
        msgs.append({"role": "assistant", "content": f"Recent answer {j}"})
    return msgs


def test_maybe_auto_compact_noop_below_trigger_threshold():
    msgs = _build_thread()
    snapshot = str(msgs)
    # Huge budget -> far below 85% trigger -> must NOT mutate (preserves prompt cache!)
    res = compaction.maybe_auto_compact(msgs, budget=200_000)
    assert res is None
    assert str(msgs) == snapshot


def test_maybe_auto_compact_compresses_old_tool_results_and_preserves_pairs():
    msgs = _build_thread(num_old_tool_turns=4, num_recent_turns=12)
    # Add one large recent tool_result inside the fresh tail that MUST remain verbatim.
    recent_big = _make_long_tool_output("fresh_tail", repeats=60)
    msgs.append({
        "role": "assistant",
        "content": [{"type": "tool_use", "id": "toolu_fresh", "name": "read_file", "input": {"path": "fresh.py"}}],
    })
    msgs.append({
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "toolu_fresh", "content": recent_big}],
    })
    msgs.append({"role": "assistant", "content": "Done."})

    # Choose budget right around current token size so trigger (85%) fires.
    approx_tokens = sum(len(str(m.get("content", ""))) // 4 for m in msgs)
    res = compaction.maybe_auto_compact(msgs, budget=approx_tokens)

    assert res is not None
    assert res["compacted_blocks"] == 4
    assert res["tokens_after"] < res["tokens_before"]

    # Every old tool_result keeps its tool_use_id and starts with [AUTO-COMPACTED]
    old_results = [
        b for m in msgs[:-compaction.AUTO_COMPACT_FRESH_MESSAGES]
        if isinstance(m.get("content"), list)
        for b in m["content"]
        if isinstance(b, dict) and b.get("type") == "tool_result"
    ]
    assert len(old_results) == 4
    assert [b["tool_use_id"] for b in old_results] == ["toolu_0", "toolu_1", "toolu_2", "toolu_3"]
    for b in old_results:
        assert b["content"].startswith("[AUTO-COMPACTED")
        assert len(b["content"]) < 2000

    # Recent tail tool_result stays untouched verbatim.
    fresh_block = msgs[-2]["content"][0]
    assert fresh_block["tool_use_id"] == "toolu_fresh"
    assert fresh_block["content"] == recent_big

    # Second call on already-compacted messages is idempotent (does not double-compact).
    res2 = compaction.maybe_auto_compact(msgs, budget=max(1, res["tokens_after"]))
    assert res2 is None


def test_maybe_auto_compact_strips_old_images_keeps_recent_images():
    msgs: list[dict] = []
    for i in range(6):
        msgs.append({
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A" * 4000}},
                {"type": "text", "text": f"turn {i}"},
            ],
        })
        msgs.append({"role": "assistant", "content": f"reply {i}"})
    approx_tokens = sum(len(str(m.get("content", ""))) // 4 for m in msgs)
    res = compaction.maybe_auto_compact(msgs, budget=approx_tokens, fresh_messages=4)
    assert res is not None
    assert res["images_removed"] >= 2
    # Most recent user turn's image stays intact.
    last_user = msgs[-2]
    assert any(b.get("type") == "image" for b in last_user["content"])


def test_maybe_auto_compact_for_trim_recomputes_sizes_and_total():
    msgs = _build_thread(num_old_tool_turns=4, num_recent_turns=12)
    est = lambda m: max(1, len(str(m.get("content", ""))) // 4)
    sizes = [est(m) for m in msgs]
    total = sum(sizes)
    new_sizes, new_total = compaction.maybe_auto_compact_for_trim(
        msgs, sizes, total, total, est
    )
    assert new_total < total
    assert len(new_sizes) == len(msgs)
    assert sum(new_sizes) == new_total


def test_archive_to_palace_logs_warning_when_mine_returns_false(tmp_path, monkeypatch, caplog):
    from harness import palace

    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)

    async def _fail_mine(*args, **kwargs):
        return False

    monkeypatch.setattr(palace, "mine_batch_dir", _fail_mine)
    items = [{"message_idx": 1, "tool_use_id": "toolu_1234567890ab", "content": "x" * 100}]
    with caplog.at_level(logging.WARNING, logger="aedelgard.compaction"):
        asyncio.run(compaction._archive_to_palace(items))
    assert any(
        rec.levelno >= logging.WARNING and "mine" in rec.getMessage().lower()
        for rec in caplog.records
    )


def test_maybe_auto_compact_marker_is_honest_about_journal(tmp_path):
    """maybe_auto_compact never writes tool results to the journal, so its
    marker must not falsely claim 'verbatim in journal'.
    """
    from harness.journal import ConversationJournal

    journal = ConversationJournal(tmp_path)
    journal.append("user", "please inspect the build output", channel="tower")
    journal.append("assistant", "done", channel="tower")

    sentinel = "UNIQUE_TOOL_OUTPUT_SENTINEL_994182\n" + _make_long_tool_output("audit", repeats=80)
    msgs = [
        {"role": "user", "content": "run check"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "tu_1", "name": "run_shell", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": sentinel}]},
        {"role": "assistant", "content": "ok"},
    ] + [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"recent turn {i}"}
        for i in range(12)
    ]
    res = compaction.maybe_auto_compact(
        msgs,
        budget=200,
        fresh_messages=6,
    )
    assert res is not None and res["compacted_blocks"] >= 1
    compacted_text = msgs[2]["content"][0]["content"]
    # Confirm the original tool output is NOT in the journal.
    journal_text = "\n".join(p.read_text(encoding="utf-8") for p in sorted(journal.dir.glob("*.jsonl")))
    assert "UNIQUE_TOOL_OUTPUT_SENTINEL_994182" not in journal_text
    # Therefore the marker must not claim the verbatim original is in the journal.
    assert "verbatim in journal" not in compacted_text.lower()
    assert compacted_text.startswith("[AUTO-COMPACTED ")
    assert "not in journal" in compacted_text.lower()

