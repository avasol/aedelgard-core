"""Conversation serialization and convo_miner exchange-boundary helpers.

Extracted verbatim from `harness/palace.py`, which stays under its code-health
line ratchet. Nothing here is new behaviour: every function is the same code
that used to live in the parent module, moved so the archive serializer and the
exchange-boundary renderer have a home of their own.

`harness.palace` re-exports all of these names (``_B64_RUN``,
``contains_binary_run``, ``sanitize_binary_payloads``, ``is_binary_noise``,
``_image_placeholder``, ``_render_result_content``,
``_serialize_message_body``, ``_serialize_message``, ``_is_human_user_turn``,
``_escape_quote_markers``, ``_format_conversation_transcript``), so every
existing caller — and every test that reaches for them through
`harness.palace` — is unchanged.

Two shapes matter here, and both are verified at the DESTINATION:

  * a mined ``.md`` must never carry a base64 payload, so every string that
    reaches a transcript passes through :func:`sanitize_binary_payloads`;
  * stock MemPalace's ``convo_miner.chunk_exchanges`` opens a new exchange on
    any line whose ``strip()`` starts with ``>``, so only the first line of a
    human user turn may carry that marker — everywhere else a leading ``>`` is
    escaped to ``|``.

Only the standard library is imported (`json`, `re`), and nothing here reaches
back into `harness.palace`, so the import graph stays acyclic:
``palace`` -> ``palace_convo``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

_B64_RUN = re.compile(r"[A-Za-z0-9+/=]{300,}")

# Background/scheduler channels whose outcomes are filed deliberately
# (`palace_add_drawer`, `palace_diary_write`, `memory_log`) and whose verbatim
# transcripts already live in the append-only journal. Archiving them again
# only buries deliberate memory under scheduler scaffolding.
EXCLUDED_ARCHIVE_CHANNELS = frozenset({"drone", "heartbeat", "reflection", "steward"})

_EXCLUDED_PREFIXES = ("trim_", "request_too_large_", "max_tokens_")


def is_excluded_archive_channel(channel_id: str | None) -> bool:
    """True iff *channel_id* is an automated channel that must not be archived.

    Normalizes case/whitespace and iteratively strips the wrapper prefixes the
    agent puts in front of a channel for trims, 413 retries and max-token
    recoveries, so ``trim_drone`` and ``request_too_large_drone`` are the same
    channel as ``drone``. User-facing channels (``tower``, ``default``, numeric
    chat IDs, ``dead_drop``, ``morning``, ``goodnight``, ``trim_tower`` ...) and
    empty/None inputs are never excluded.
    """
    if not isinstance(channel_id, str):
        return False
    base = channel_id.strip().lower()
    if not base:
        return False
    stripped = True
    while stripped:
        stripped = False
        for prefix in _EXCLUDED_PREFIXES:
            if base.startswith(prefix) and len(base) > len(prefix):
                base = base[len(prefix):].strip()
                stripped = True
    return base in EXCLUDED_ARCHIVE_CHANNELS


CONVO_HASH_LEDGER = "archived_exchange_hashes.json"
MAX_CONVO_HASH_LEDGER = 50_000


def _split_exchanges(messages: list[dict]) -> list[list[dict]]:
    """Group *messages* into exchange units (one human turn + its replies).

    A human user turn opens a new unit; assistant replies and tool_result-only
    user messages stay attached to the enclosing unit, so a tool round-trip is
    never split across two drawers. Leading non-user messages before the first
    human turn form an initial unit.
    """
    groups: list[list[dict]] = []
    current: list[dict] = []
    for msg in messages or []:
        if _is_human_user_turn(msg) and current:
            groups.append(current)
            current = []
        current.append(msg)
    if current:
        groups.append(current)
    return groups


def _render_exchange_body(exchange_msgs: list[dict]) -> str:
    """Render one exchange exactly as `_format_conversation_transcript` does.

    The body only — no channel header and no archive timestamp — so the same
    exchange hashes identically across trims, rollovers and retries.
    """
    lines: list[str] = []
    for msg in exchange_msgs or []:
        body = _escape_quote_markers(_serialize_message_body(msg).strip("\n"))
        if not body.strip():
            continue
        if _is_human_user_turn(msg):
            rendered = body.split("\n")
            for i, line in enumerate(rendered):
                if line.strip():
                    rendered[i] = f"> {line}"
                    break
            lines.append("\n".join(rendered))
        else:
            lines.append(body)
        lines.append("")
    return "\n".join(lines).strip()


def _exchange_content_hash(exchange_msgs: list[dict]) -> str:
    """SHA-256 hex digest of an exchange's rendered body ("" if empty)."""
    body = _render_exchange_body(exchange_msgs)
    if not body:
        return ""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def filter_new_exchanges(messages: list[dict],
                         seen_hashes: set[str]) -> tuple[list[dict], list[str]]:
    """Drop exchanges already archived, or repeated earlier in this batch.

    Returns ``(kept_messages, new_hashes)``. An exchange with an empty hash
    (nothing renderable) is dropped: a hashless drawer can never be deduped.
    """
    kept: list[dict] = []
    new_hashes: list[str] = []
    seen = set(seen_hashes or set())
    for exchange in _split_exchanges(messages):
        digest = _exchange_content_hash(exchange)
        if not digest or digest in seen:
            continue
        seen.add(digest)
        new_hashes.append(digest)
        kept.extend(exchange)
    return kept, new_hashes


def read_exchange_hash_ledger(archive_root: Path) -> list[str]:
    """Read the archived-exchange hash ledger; never raises.

    Missing, unreadable, corrupt or non-list JSON all read as ``[]`` — a damaged
    ledger must degrade to "dedup less", never to a failed archive.
    """
    try:
        raw = (Path(archive_root) / CONVO_HASH_LEDGER).read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, list):
            return []
        return [h for h in data if isinstance(h, str) and h]
    except Exception:
        return []


def record_exchange_hashes(archive_root: Path, new_hashes: list[str], *,
                           max_entries: int = MAX_CONVO_HASH_LEDGER) -> None:
    """Append *new_hashes* to the ledger, FIFO-capped and atomically written.

    Never raises: a ledger that cannot be written must not fail an archive that
    already succeeded.
    """
    try:
        root = Path(archive_root)
        ledger = read_exchange_hash_ledger(root)
        known = set(ledger)
        for digest in new_hashes or []:
            if not isinstance(digest, str) or not digest or digest in known:
                continue
            known.add(digest)
            ledger.append(digest)
        if max_entries is not None and max_entries >= 0 and len(ledger) > max_entries:
            ledger = ledger[len(ledger) - max_entries:]
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / (CONVO_HASH_LEDGER + ".tmp")
        tmp.write_text(json.dumps(ledger), encoding="utf-8")
        os.replace(tmp, root / CONVO_HASH_LEDGER)
    except Exception:
        return


def contains_binary_run(text: str, min_len: int = 300) -> bool:
    """True if *text* contains an unbroken run of >= min_len base64/binary chars.

    Detects both bare payloads and mixed chunks — e.g. JSON image-data tails,
    Claude thinking-block signatures ('signature': 'CAIS...'), or raw
    payloads embedded inside conversation transcripts.
    """
    if not text:
        return False
    if min_len == 300:
        return _B64_RUN.search(text.replace("\n", "")) is not None
    return re.search(rf"[A-Za-z0-9+/=]{{{min_len},}}", text.replace("\n", "")) is not None


def sanitize_binary_payloads(text: str) -> str:
    """Replace base64 runs >= 300 chars with a clean placeholder."""
    if not text:
        return ""
    return _B64_RUN.sub("[binary omitted]", text)


def is_binary_noise(text: str) -> bool:
    """True if *text* is a bare base64/binary payload or contains a binary payload run.

    (Widened to contains-a-run so mixed chunks with thinking signatures or image
    tails cannot slip through into memory or dreams).
    """
    return contains_binary_run(text, min_len=300)


def _image_placeholder(block: dict) -> str:
    src = block.get("source") or {}
    media = src.get("media_type") or "image"
    data = src.get("data") or ""
    kb = len(data) // 1024 if isinstance(data, str) else 0
    return f"[image omitted — {media}, {kb} KB]"


def _render_result_content(content) -> str:
    """Render a tool_result's content for the archive: text verbatim, images
    as a placeholder, anything else str()'d and capped. Never a payload."""
    if content is None:
        return ""
    if isinstance(content, str):
        if contains_binary_run(content):
            return sanitize_binary_payloads(content)
        return content
    if isinstance(content, list):
        out = []
        for b in content:
            if not isinstance(b, dict):
                out.append(sanitize_binary_payloads(str(b))[:4000])
                continue
            bt = b.get("type")
            if bt == "text":
                txt = b.get("text", "")
                if contains_binary_run(txt):
                    txt = sanitize_binary_payloads(txt)
                out.append(txt)
            elif bt == "image":
                out.append(_image_placeholder(b))
            else:
                out.append(sanitize_binary_payloads(str(b))[:4000])
        return "\n".join(out)
    return sanitize_binary_payloads(str(content))[:4000]


def _serialize_message_body(msg: dict) -> str:
    """Render a message's CONTENT only — no role heading.

    The heading-free form is what the convo_miner exchange transcript needs:
    a leading ``## user`` / ``## assistant`` is invisible to stock MemPalace's
    boundary detectors, so the exchange format carries the body alone under a
    single ``> `` turn marker. All binary/image/thinking sanitization is
    identical to :func:`_serialize_message` because both share this function.
    """
    content = msg.get("content") if isinstance(msg, dict) else None
    parts: list[str] = []
    if isinstance(content, str):
        raw_str = str(content)
        if contains_binary_run(raw_str):
            raw_str = sanitize_binary_payloads(raw_str)
        parts.append(raw_str)
    elif isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                parts.append(str(block))
                continue
            btype = block.get("type", "?")
            if btype == "text":
                txt = block.get("text", "")
                if contains_binary_run(txt):
                    txt = sanitize_binary_payloads(txt)
                parts.append(txt)
            elif btype == "tool_use":
                raw_input = block.get("input", {})
                raw_str = json.dumps(raw_input) if isinstance(raw_input, (dict, list)) else str(raw_input)
                if contains_binary_run(raw_str):
                    raw_str = sanitize_binary_payloads(raw_str)
                parts.append(
                    f"### tool_use: {block.get('name', '?')} "
                    f"(id={block.get('id', '?')})\n\n"
                    f"```json\n{raw_str}\n```"
                )
            elif btype == "tool_result":
                parts.append(
                    f"### tool_result (id={block.get('tool_use_id', '?')})\n\n"
                    f"{_render_result_content(block.get('content', ''))}"
                )
            elif btype in ("thinking", "redacted_thinking"):
                parts.append("[thinking — omitted]")
            elif btype == "image":
                parts.append(_image_placeholder(block))
            else:
                raw_str = str(block)
                if contains_binary_run(raw_str):
                    raw_str = sanitize_binary_payloads(raw_str)
                parts.append(f"[{btype} block]\n\n{raw_str[:4000]}")
    else:
        raw_str = str(content)
        if contains_binary_run(raw_str):
            raw_str = sanitize_binary_payloads(raw_str)
        parts.append(raw_str)
    return "\n\n".join(parts)


def _serialize_message(msg: dict) -> str:
    """Render a single API-format message as a markdown section."""
    role = msg.get("role", "?")
    body = _serialize_message_body(msg)
    heading = f"## {role}"
    return f"{heading}\n\n{body}" if body else heading


def _is_human_user_turn(msg: dict) -> bool:
    """True iff *msg* is a user message that carries actual human input.

    A ``role == "user"`` message holding only ``tool_result`` blocks is
    mid-turn tool output, not a new turn: counting it as a turn boundary would
    split an exchange in which the assistant called a tool. Everything else
    the human can send — non-empty string content, text blocks, images, or any
    non-dict item — opens an exchange.
    """
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                return True
            btype = block.get("type")
            if btype == "tool_result":
                continue
            if btype == "text":
                if str(block.get("text") or "").strip():
                    return True
                continue
            if btype == "image":
                return True
        return False
    return False


def _escape_quote_markers(text: str) -> str:
    """Neutralize leading ``>`` on every line so it cannot spoof a turn boundary.

    Stock MemPalace's exchange chunker opens a new exchange on any line whose
    ``strip()`` starts with ``>``. Only the first line of a human user turn is
    allowed to carry that marker; everywhere else a leading ``>`` (markdown
    blockquote, pasted reply, tool output) becomes ``|`` — leading whitespace
    and the rest of the line are preserved verbatim.
    """
    if not text:
        return ""
    out = []
    for line in text.split("\n"):
        stripped = line.lstrip()
        if stripped.startswith(">"):
            indent = line[: len(line) - len(stripped)]
            out.append(f"{indent}|{stripped[1:]}")
        else:
            out.append(line)
    return "\n".join(out)


def _format_conversation_transcript(channel_id: str, messages: list[dict],
                                    archived_ts: str) -> str:
    """Render a conversation in stock MemPalace convo_miner exchange format.

    Each human user turn opens with ``> `` on its first non-empty line; the
    assistant replies (and ``tool_result``-only user messages) follow inside
    the same exchange with any leading ``>`` escaped. That is the shape
    ``mempalace.convo_miner.chunk_exchanges`` pairs into one verbatim drawer
    per question + answer, rather than ``\\n\\n`` paragraph splits.
    """
    messages = list(messages or [])
    lines = [
        f"# Conversation archive — channel {channel_id}",
        "",
        f"- archived: {archived_ts}",
        f"- message count: {len(messages)}",
        "",
        "---",
        "",
    ]
    for msg in messages:
        body = _escape_quote_markers(_serialize_message_body(msg).strip("\n"))
        if not body.strip():
            continue
        if _is_human_user_turn(msg):
            rendered = body.split("\n")
            for i, line in enumerate(rendered):
                if line.strip():
                    rendered[i] = f"> {line}"
                    break
            lines.append("\n".join(rendered))
        else:
            lines.append(body)
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"
