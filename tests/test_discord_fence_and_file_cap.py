"""Fence-aware Discord chunking and >4000-char file attachment delivery.

Discord limits each message to 2,000 characters and parses Markdown fences
independently per message. Splitting inside a fenced code block without
closing and reopening the fence leaves chunk N unclosed and flips the closing
fence in chunk N+1 into an opening fence, inverting prose/code rendering and
inline backtick parity. Replies exceeding MAX_INLINE_CHARS (4,000 chars, >2
Discord messages) send a 2-message fence-safe inline preview and attach the
complete lossless reply as a Markdown file on the second message instead of
flooding the conversation with 10+ consecutive messages.
"""
from __future__ import annotations

import asyncio
import base64
import importlib.util
import re
from pathlib import Path

import pytest

pytest.importorskip("discord")

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"

_FENCE_LINE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")


def _load():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_fence_cap", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def m():
    return _load()


def _scan_fences(chunk: str) -> tuple[tuple[str, int, str] | None, list[tuple[str, list[str]]]]:
    """Parse fenced code blocks in a single Discord message.

    Returns ``(unclosed_fence, closed_blocks)`` where ``unclosed_fence`` is
    ``None`` when all fences in ``chunk`` are properly closed, and
    ``closed_blocks`` lists ``(header, body_lines)`` for each closed block.
    """
    open_fence: tuple[str, int, str] | None = None
    body: list[str] = []
    blocks: list[tuple[str, list[str]]] = []

    for line in chunk.split("\n"):
        match = _FENCE_LINE_RE.match(line)
        if open_fence is None:
            if match:
                marker = match.group(2)
                rest = match.group(3)
                # Backtick fence info strings may not contain backticks in CommonMark.
                if marker[0] == "`" and "`" in rest:
                    continue
                open_fence = (marker[0], len(marker), line.strip())
                body = []
        else:
            f_char, f_len, header = open_fence
            if (
                match
                and match.group(2)[0] == f_char
                and len(match.group(2)) >= f_len
                and match.group(3).strip() == ""
            ):
                blocks.append((header, list(body)))
                open_fence = None
                body = []
            else:
                body.append(line)
    return open_fence, blocks


def _outside_fence_text(chunk: str) -> str:
    """Return only lines outside fenced code blocks in ``chunk``."""
    open_fence: tuple[str, int] | None = None
    out: list[str] = []
    for line in chunk.split("\n"):
        match = _FENCE_LINE_RE.match(line)
        if open_fence is None:
            if match and not (match.group(2)[0] == "`" and "`" in match.group(3)):
                open_fence = (match.group(2)[0], len(match.group(2)))
            else:
                out.append(line)
        else:
            f_char, f_len = open_fence
            if (
                match
                and match.group(2)[0] == f_char
                and len(match.group(2)) >= f_len
                and match.group(3).strip() == ""
            ):
                open_fence = None
    return "\n".join(out)


class FakeSentMessage:
    _next_id = 1000

    def __init__(self, content, kw):
        FakeSentMessage._next_id += 1
        self.id = FakeSentMessage._next_id
        self.content = content
        self.kw = kw
        self.edits = []

    async def edit(self, **kw):
        self.edits.append(kw)


class FakeChannel:
    id = 555

    def __init__(self):
        self.sent: list[tuple[str | None, dict]] = []

    async def send(self, content=None, **kw):
        if "files" in kw and kw["files"] is not None:
            list(kw["files"])
        elif "files" in kw and kw["files"] is None:
            raise TypeError("'NoneType' object is not iterable")
        self.sent.append((content, kw))
        return FakeSentMessage(content, kw)


def _worker(m, channel):
    w = object.__new__(m.DiscordWorker)
    w.pending = m.PendingInteractions()
    w._stop_typing = lambda conv: None

    async def _resolve(conv):
        return channel

    w._resolve_channel = _resolve
    return w


# ── 1. Fence-aware chunk_text ──────────────────────────────────────────────


def test_fenced_code_block_balanced_across_chunks_and_backtick_parity_kept(m):
    intro = "Here is the read-only diagnostic output from `/var/lib/app`:\n\n"
    code_lines = [
        f'ledger.jsonl:{i}: {{"ts": "2026-12-22T20:{i % 60:02d}:00+01:00", "verdict": "ok", "step": {i}}}'
        for i in range(1, 75)
    ]
    outro = (
        "\n\nIf you want `alpha.jsonl` (`49` lines), `beta.jsonl` (`95` lines), "
        "or slices of `gamma.jsonl` (`817` lines) pasted verbatim, say the word."
    )
    text = intro + "```text\n" + "\n".join(code_lines) + "\n```" + outro

    chunks = m.chunk_text(text, 2000)
    assert len(chunks) >= 3
    assert all(0 < len(c) <= 2000 for c in chunks)

    collected_code_lines: list[str] = []
    for idx, chunk in enumerate(chunks):
        unclosed, blocks = _scan_fences(chunk)
        assert unclosed is None, f"chunk {idx} left fence unclosed: {unclosed!r}\n{chunk}"
        for header, body in blocks:
            assert header == "```text"
            assert body, f"chunk {idx} emitted an empty code fence stub"
            collected_code_lines.extend(body)
        prose = _outside_fence_text(chunk)
        assert prose.count("`") % 2 == 0, f"chunk {idx} broke inline backtick parity:\n{prose}"

    assert collected_code_lines == code_lines


def test_dangling_opening_fence_at_end_of_chunk_moves_to_next_chunk(m):
    # Reproduces the exact boundary where `...heading\n\n```text` landed at the
    # tail of chunk N with zero code lines inside chunk N.
    filler = ("Paragraph line with `inline_token` and steady width.\n") * 38
    # Trim filler so filler + "\n```python" is ~1990 chars (fits in 2000), while
    # the first code line pushes past 2000.
    prefix = filler[:1980].rsplit("\n", 1)[0] + "\n\n"
    assert 1920 <= len(prefix) <= 1985
    code = "\n".join(f"x_{i} = compute_value({i})" for i in range(40))
    text = prefix + "```python\n" + code + "\n```\nDone."

    chunks = m.chunk_text(text, 2000)
    assert all(0 < len(c) <= 2000 for c in chunks)
    for idx, chunk in enumerate(chunks):
        unclosed, blocks = _scan_fences(chunk)
        assert unclosed is None, f"chunk {idx} left unclosed fence"
        for _, body in blocks:
            assert body, f"chunk {idx} has an empty stub fence"
    assert "```python" not in chunks[0]
    assert chunks[1].lstrip("\n").startswith("```python\nx_0 = compute_value(0)")


def test_closing_fence_just_past_limit_never_emits_empty_reopened_block(m):
    lines = [f"row-{i:03d}: " + ("v" * 40) for i in range(39)]
    block_body = "\n".join(lines)
    # Tune last line so "```json\n" + block_body is ~1998 chars and "\n```" overflows 2000.
    head = "```json\n" + block_body
    pad_needed = 1998 - len(head)
    if pad_needed > 0:
        lines[-1] += "z" * pad_needed
    elif pad_needed < 0:
        lines = lines[:37]
        head = "```json\n" + "\n".join(lines)
        lines[-1] += "z" * max(0, 1998 - len(head))
    text = "```json\n" + "\n".join(lines) + "\n```\nTrailing note."

    chunks = m.chunk_text(text, 2000)
    assert len(chunks) == 2
    assert all(0 < len(c) <= 2000 for c in chunks)
    reconstructed: list[str] = []
    for idx, chunk in enumerate(chunks):
        unclosed, blocks = _scan_fences(chunk)
        assert unclosed is None, f"chunk {idx} unclosed"
        assert len(blocks) == 1
        assert blocks[0][1], f"chunk {idx} emitted empty code block"
        reconstructed.extend(blocks[0][1])
    assert reconstructed == lines


def test_tilde_and_four_backtick_outer_fences_with_inner_triple_backticks(m):
    inner_lines = (
        ["Here is a nested example:", "```python", "print('hi')", "```"]
        + [f"detail line {i}: " + ("m" * 50) for i in range(55)]
    )
    tilde_lines = [f"echo step_{i} " + ("s" * 45) for i in range(50)]
    text = (
        "````markdown\n"
        + "\n".join(inner_lines)
        + "\n````\n\n~~~bash\n"
        + "\n".join(tilde_lines)
        + "\n~~~\n"
    )

    chunks = m.chunk_text(text, 2000)
    assert len(chunks) >= 3
    assert all(0 < len(c) <= 2000 for c in chunks)

    md_recovered: list[str] = []
    sh_recovered: list[str] = []
    for idx, chunk in enumerate(chunks):
        unclosed, blocks = _scan_fences(chunk)
        assert unclosed is None, f"chunk {idx} unclosed: {unclosed}"
        for header, body in blocks:
            assert body
            if header.startswith("````"):
                assert header == "````markdown"
                md_recovered.extend(body)
            elif header.startswith("~~~"):
                assert header == "~~~bash"
                sh_recovered.extend(body)

    assert md_recovered == inner_lines
    assert sh_recovered == tilde_lines


def test_overlong_single_line_inside_fence_hard_cuts_within_limit(m):
    giant = "Q" * 4500
    text = f"```text\n{giant}\n```"
    chunks = m.chunk_text(text, 2000)
    assert len(chunks) >= 3
    assert all(0 < len(c) <= 2000 for c in chunks)

    payload = []
    for idx, chunk in enumerate(chunks):
        unclosed, blocks = _scan_fences(chunk)
        assert unclosed is None, f"chunk {idx} unclosed"
        assert len(blocks) == 1
        assert blocks[0][0] == "```text"
        payload.append("".join(blocks[0][1]))
    assert "".join(payload) == giant


def test_overlong_prose_line_does_not_split_inline_code_span_unbalanced(m):
    # Single line >2000 chars with no newlines and an inline code span straddling 2000.
    left = "word " * 399  # 1995 chars
    assert len(left) == 1995
    span = "`important_identifier`"
    right = " tail" * 80
    text = left + span + right

    chunks = m.chunk_text(text, 2000)
    assert len(chunks) == 2
    assert all(0 < len(c) <= 2000 for c in chunks)
    assert "".join(chunks) == text
    for idx, chunk in enumerate(chunks):
        assert chunk.count("`") % 2 == 0, f"chunk {idx} split inside inline code span"


def test_prose_prefers_newline_boundary_never_cuts_mid_line(m):
    lines = [
        f"Bullet {i:02d}: clean prose sentence with normal words and natural length."
        for i in range(60)
    ]
    text = "\n".join(lines)
    chunks = m.chunk_text(text, 2000)
    assert len(chunks) >= 3
    assert "".join(chunks) == text
    # Every chunk except the final one must end on a newline, never mid-word.
    for idx, chunk in enumerate(chunks[:-1]):
        assert chunk.endswith("\n"), f"chunk {idx} cut mid-line instead of at newline:\n{chunk[-80:]!r}"


# ── 2. Over-4000-char file attachment delivery ─────────────────────────────


def test_deliver_over_4000_chars_sends_two_preview_chunks_and_attaches_full_file(m):
    assert getattr(m, "MAX_INLINE_CHARS", None) == 4000

    code_lines = [
        f'event_{i:03d}: {{"status": "ok", "detail": "{"d" * 60}"}}'
        for i in range(180)
    ]
    big_text = (
        "Summary header before the diagnostic block.\n\n```json\n"
        + "\n".join(code_lines)
        + "\n```\n\nFinal conclusion with `balanced_token`."
    )
    assert len(big_text) > 15000

    ch = FakeChannel()
    w = _worker(m, ch)
    asyncio.run(
        w._deliver(
            "123",
            big_text,
            None,
            reply_to="999",
            options=["Approve", "Hold"],
            pill_group_id="grp_big",
        )
    )

    # Capped at 2 inline preview messages instead of 8+ chunks.
    assert len(ch.sent) == 2
    for idx, (content, _) in enumerate(ch.sent):
        assert content is not None and 0 < len(content) <= 2000
        unclosed, _ = _scan_fences(content)
        assert unclosed is None, f"preview message {idx} has unclosed fence:\n{content}"
        assert _outside_fence_text(content).count("`") % 2 == 0

    first_content, first_kw = ch.sent[0]
    assert first_content.startswith("Summary header before the diagnostic block.")
    assert len(first_content) > 1000, "preview chunk 0 should pack code lines, not stop at a 45-char intro"
    assert getattr(first_kw.get("reference"), "message_id", None) == 999
    assert first_kw.get("mention_author") is False
    assert "files" not in first_kw
    assert "view" not in first_kw

    second_content, second_kw = ch.sent[1]
    assert second_kw.get("reference") is None
    assert "reply.md" in second_content
    assert second_kw.get("view") is not None
    assert [b.label for b in second_kw["view"].children] == ["Approve", "Hold"]

    files = second_kw.get("files")
    assert files and len(files) == 1
    attached = files[0]
    assert attached.filename == "reply.md"
    attached.fp.seek(0)
    assert attached.fp.read() == big_text.encode("utf-8")


def test_deliver_at_or_below_4000_chars_stays_inline_without_file(m):
    exact_4000 = ("a" * 1999) + "\n" + ("b" * 2000)
    assert len(exact_4000) == 4000

    ch = FakeChannel()
    w = _worker(m, ch)
    asyncio.run(w._deliver("123", exact_4000))

    assert len(ch.sent) == 2
    assert "".join(c for c, _ in ch.sent) == exact_4000
    assert all("files" not in kw for _, kw in ch.sent)


def test_deliver_over_4000_chars_avoids_filename_collision_with_user_attachment(m):
    user_att = {
        "name": "reply.md",
        "media_type": "text/markdown",
        "data_b64": base64.b64encode(b"existing-attachment").decode("ascii"),
    }
    big_text = ("Section line for oversized output.\n") * 200
    assert len(big_text) > 4000

    ch = FakeChannel()
    w = _worker(m, ch)
    asyncio.run(w._deliver("123", big_text, [user_att]))

    assert len(ch.sent) == 2
    second_content, second_kw = ch.sent[1]
    files = second_kw.get("files")
    assert files and len(files) == 2
    by_name = {}
    for f in files:
        f.fp.seek(0)
        by_name[f.filename] = f.fp.read()
    assert by_name["reply.md"] == b"existing-attachment"
    other_names = [n for n in by_name if n != "reply.md"]
    assert len(other_names) == 1 and other_names[0].endswith(".md")
    assert by_name[other_names[0]] == big_text.encode("utf-8")
    assert other_names[0] in second_content


def test_deliver_over_4000_chars_falls_back_to_full_chunks_when_10_files_full(m):
    ten_atts = [
        {
            "name": f"f{i}.txt",
            "media_type": "text/plain",
            "data_b64": base64.b64encode(f"payload-{i}".encode()).decode("ascii"),
        }
        for i in range(10)
    ]
    big_text = ("Line of text that must not be dropped.\n") * 150
    assert len(big_text) > 4000

    ch = FakeChannel()
    w = _worker(m, ch)
    asyncio.run(w._deliver("123", big_text, ten_atts))

    # Cannot attach an 11th file (Discord cap is 10), so all chunks send inline.
    assert len(ch.sent) >= 3
    assert "".join(c for c, _ in ch.sent) == big_text
    assert len(ch.sent[-1][1]["files"]) == 10


def test_deliver_over_4000_chars_tolerates_discord_module_none(m, monkeypatch):
    monkeypatch.setattr(m, "discord", None)
    ch = FakeChannel()
    w = _worker(m, ch)
    asyncio.run(w._deliver("123", "x" * 4500))
    assert len(ch.sent) == 2
    files = ch.sent[1][1].get("files")
    assert files and len(files) == 1
    assert files[0].filename == "reply.md"
