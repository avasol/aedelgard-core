"""Acceptance tests for convo_miner exchange boundaries in harness/palace.py.

Verifies the destination shape directly against stock MemPalace 3.12.0's
``mempalace.convo_miner.chunk_exchanges`` so Q+A exchange pairs survive
verbatim without mid-exchange splits or spoofed turn boundaries.
"""
import base64
import os
import re
from unittest.mock import AsyncMock, patch

import pytest

from harness import palace

FAKE_PNG = base64.b64encode(os.urandom(8 * 1024)).decode()
B64_RUN = re.compile(r"[A-Za-z0-9+/=]{100,}")


def _sample_messages():
    return [
        {"role": "user", "content": "What port does Tower listen on?"},
        {"role": "assistant", "content": "Tower listens on loopback port 8080."},
        {"role": "user", "content": "Where is the local keyring stored?"},
        {"role": "assistant", "content": "Inside local-keyring.enc in the data root."},
        {"role": "user", "content": "How are unit tests executed?"},
        {"role": "assistant", "content": "Run pytest from the project virtual environment."},
    ]


def test_is_human_user_turn_distinguishes_tool_results():
    assert palace._is_human_user_turn({"role": "user", "content": "Hello there"})
    assert not palace._is_human_user_turn({"role": "user", "content": "   \n  "})
    assert not palace._is_human_user_turn({"role": "assistant", "content": "Hi"})
    assert not palace._is_human_user_turn({
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
        ],
    })
    assert palace._is_human_user_turn({
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
            {"type": "text", "text": "And check this too"},
        ],
    })
    assert palace._is_human_user_turn({
        "role": "user",
        "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": FAKE_PNG}},
        ],
    })


def test_escape_quote_markers_neutralizes_leading_gt():
    raw = "Normal line\n> quoted line\n  > indented quote\ninline > stays"
    escaped = palace._escape_quote_markers(raw)
    lines = escaped.splitlines()
    assert lines[0] == "Normal line"
    assert not lines[1].strip().startswith(">")
    assert "quoted line" in lines[1]
    assert not lines[2].strip().startswith(">")
    assert "indented quote" in lines[2]
    assert lines[3] == "inline > stays"


def test_chunk_exchanges_pairs_qa_into_single_units():
    cm = pytest.importorskip("mempalace.convo_miner")
    transcript = palace._format_conversation_transcript(
        "tower", _sample_messages(), "2026-12-15T08-00-00"
    )
    chunks = cm.chunk_exchanges(transcript)
    contents = [c["content"] for c in chunks]

    # Each Q+A pair must land together in the same chunk.
    assert any(
        "What port does Tower listen on?" in c and "loopback port 8080" in c
        for c in contents
    ), f"Q1+A1 split across chunks: {contents}"
    assert any(
        "Where is the local keyring stored?" in c and "local-keyring.enc" in c
        for c in contents
    ), f"Q2+A2 split across chunks: {contents}"
    assert any(
        "How are unit tests executed?" in c and "pytest" in c
        for c in contents
    ), f"Q3+A3 split across chunks: {contents}"


def test_multiline_user_turn_and_assistant_blockquote_do_not_spoof_boundaries():
    cm = pytest.importorskip("mempalace.convo_miner")
    messages = [
        {
            "role": "user",
            "content": "First question line.\nSecond question line.\n> pasted quote in user msg",
        },
        {
            "role": "assistant",
            "content": "Answer intro:\n> blockquoted citation in reply\nAnswer conclusion.",
        },
        {"role": "user", "content": "Second turn question?"},
        {"role": "assistant", "content": "Second turn answer."},
        {"role": "user", "content": "Third turn question?"},
        {"role": "assistant", "content": "Third turn answer."},
    ]
    transcript = palace._format_conversation_transcript(
        "tower", messages, "2026-12-15T08-00-00"
    )
    chunks = cm.chunk_exchanges(transcript)
    contents = [c["content"] for c in chunks]

    # Entire first exchange (multi-line user + blockquoted assistant reply) stays one unit.
    matching = [
        c for c in contents
        if "First question line." in c
        and "Second question line." in c
        and "pasted quote in user msg" in c
        and "blockquoted citation in reply" in c
        and "Answer conclusion." in c
    ]
    assert len(matching) == 1, f"Exchange 1 was split: {contents}"


def test_tool_roundtrip_stays_inside_enclosing_exchange():
    cm = pytest.importorskip("mempalace.convo_miner")
    messages = [
        {"role": "user", "content": "Check the service status."},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "tu_1", "name": "run_shell", "input": {"command": "echo active"}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu_1", "content": "> active (running)"},
            ],
        },
        {"role": "assistant", "content": "The service is active and running."},
        {"role": "user", "content": "What is the config path?"},
        {"role": "assistant", "content": "Config lives in config/ inside the data root."},
        {"role": "user", "content": "Any warnings?"},
        {"role": "assistant", "content": "Zero warnings logged."},
    ]
    transcript = palace._format_conversation_transcript(
        "tower", messages, "2026-12-15T08-00-00"
    )
    chunks = cm.chunk_exchanges(transcript)
    contents = [c["content"] for c in chunks]

    matching = [
        c for c in contents
        if "Check the service status." in c
        and "run_shell" in c
        and "active (running)" in c
        and "The service is active and running." in c
    ]
    assert len(matching) == 1, f"Tool roundtrip split the exchange: {contents}"


def test_transcript_preserves_image_and_binary_sanitization():
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": FAKE_PNG}},
                {"type": "text", "text": "Inspect this screenshot"},
            ],
        },
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "internal " + ("Z" * 400)},
                {"type": "text", "text": "Looks healthy."},
            ],
        },
    ]
    transcript = palace._format_conversation_transcript(
        "tower", messages, "2026-12-15T08-00-00"
    )
    assert "image omitted" in transcript
    assert "[thinking — omitted]" in transcript
    assert "Inspect this screenshot" in transcript
    assert "Looks healthy." in transcript
    assert not B64_RUN.search(transcript)


@pytest.mark.anyio
async def test_archive_conversation_uses_exchange_extract_mode_and_writes_transcript(tmp_path):
    batch_dir = tmp_path / "conversation_tower_2026-12-15T08-00-00"
    mock_mine = AsyncMock(return_value=True)

    with patch.object(palace, "mine_batch_dir", mock_mine):
        await palace.archive_conversation("tower", _sample_messages(), batch_dir=batch_dir)

    mock_mine.assert_awaited_once()
    _, kwargs = mock_mine.call_args
    assert kwargs.get("mode") == "convos"
    assert kwargs.get("extract") == "exchange"

    md_file = batch_dir / f"{batch_dir.name}.md"
    assert md_file.exists()
    written = md_file.read_text(encoding="utf-8")
    assert "> What port does Tower listen on?" in written
    assert "## user" not in written
    assert "## assistant" not in written


def test_transcript_leaves_out_the_replys_pill_line():
    """The pill line is the reply's buttons: filed, a long answer's last chunk
    became a drawer holding only the pills. Tool output keeps its text."""
    transcript = palace._format_conversation_transcript(
        "tower",
        [
            {"role": "user", "content": "ship it?"},
            {"role": "assistant", "content": "Suite is green.\n\n[[options: Merge | Wait]]"},
            {"role": "user", "content": "[[options: A | B]]"},
            {"role": "assistant", "content": "[[options: Only | Buttons]]"},
        ],
        "2026-12-19T10:00:00",
    )
    assert "Suite is green." in transcript
    assert "Merge | Wait" not in transcript
    assert "Only | Buttons" not in transcript
    assert "> [[options: A | B]]" in transcript  # the human's words stay verbatim
