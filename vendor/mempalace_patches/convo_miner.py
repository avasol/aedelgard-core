#!/usr/bin/env python3
"""
convo_miner.py — Mine conversations into the palace.

Ingests chat exports (Claude Code, ChatGPT, Slack, plain text transcripts).
Normalizes format, chunks by exchange pair (Q+A = one unit), files to palace.

Same palace as project mining. Different ingest strategy.
"""

import errno
import os
import re
import sys
import json
import hashlib
import logging
import stat
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from typing import Optional

from .backends import PalaceNotFoundError
from .collision_scan import assert_no_collisions
from .ids import (
    ID_RECIPE,
    make_convo_drawer_id,
    make_convo_sentinel_id,
    make_exchange_drawer_id,
)
from .normalize import normalize_conversations
from .entities import entities_metadata
from .palace import (
    NORMALIZE_VERSION,
    SKIP_DIRS,
    _metadata_matches_extract_mode,
    _validate_palace_fts5_after_mine,
    file_already_mined,
    get_collection,
    mine_lock,
    mine_palace_lock,
    prefetch_content_hashes,
    prefetch_mined_set,
)

logger = logging.getLogger("mempalace_mcp")


# Cached hall keywords — avoids re-reading config per drawer
_HALL_KEYWORDS_CACHE = None


def _detect_hall_cached(content: str) -> str:
    """Route content to a hall using cached keywords. Same logic as miner.detect_hall."""
    global _HALL_KEYWORDS_CACHE
    if _HALL_KEYWORDS_CACHE is None:
        from .config import MempalaceConfig

        _HALL_KEYWORDS_CACHE = MempalaceConfig().hall_keywords
    content_lower = content[:3000].lower()
    scores = {}
    for hall, keywords in _HALL_KEYWORDS_CACHE.items():
        score = sum(1 for kw in keywords if kw in content_lower)
        if score > 0:
            scores[hall] = score
    return max(scores, key=scores.get) if scores else "general"


def file_conversation_exchange(
    collection,
    *,
    wing: str,
    room: str,
    text: str,
    source_file: str,
    agent: str,
    authored_at: Optional[str] = None,
    extra_metadata: Optional[dict] = None,
) -> Optional[str]:
    """File one verbatim conversation exchange as a single drawer.

    Canonical write path for live agent integrations (e.g. Hermes) and
    their backfills — both must route here so routing, normalization,
    and metadata conventions stay identical between live and historical
    ingest. Builds the same metadata the convo miner writes so hallway
    traversal, entity search, and since/before date filters see
    integration drawers exactly like mined ones.

    ``wing`` and ``room`` are validated with the same ``sanitize_name``
    rules the MCP write tools apply, but a failed name falls back
    (``wing_general`` / ``conversations``) instead of erroring: this
    path files *live* turns, and dropping a turn over a config typo
    would break the verbatim / 100%-recall promise. The fallback is
    logged at warning level so the misconfiguration is visible.

    ``extra_metadata`` lets callers append integration-specific fields
    (e.g. ``source`` / ``session_id``); keys that collide with the
    canonical fields are ignored, so it cannot be used to overwrite or
    drop them. Returns the drawer id, or None when ``text`` is empty
    after stripping.
    """
    from .config import sanitize_name

    text = (text or "").strip()
    if not text:
        return None
    try:
        wing = sanitize_name(wing, "wing")
    except ValueError:
        logger.warning(
            "file_conversation_exchange: invalid wing %r — filing under wing_general", wing
        )
        wing = "wing_general"
    try:
        room = sanitize_name(room, "room")
    except ValueError:
        logger.warning(
            "file_conversation_exchange: invalid room %r — filing under conversations", room
        )
        room = "conversations"
    filed_at = datetime.now().isoformat()
    drawer_id = make_exchange_drawer_id(wing, room, source_file, filed_at, text)
    metadata = {
        "wing": wing,
        "room": room,
        "hall": _detect_hall_cached(text),
        "source_file": source_file,
        "chunk_index": 0,
        "added_by": agent,
        "filed_at": filed_at,
        "entities": entities_metadata(text),
        "authored_at": authored_at if authored_at is not None else filed_at,
        "ingest_mode": "convos",
        "extract_mode": "exchange",
        "normalize_version": NORMALIZE_VERSION,
        "id_recipe": ID_RECIPE,
    }
    if extra_metadata:
        for key, value in extra_metadata.items():
            metadata.setdefault(key, value)
    collection.upsert(ids=[drawer_id], documents=[text], metadatas=[metadata])
    return drawer_id


# File types that might contain conversations
CONVO_EXTENSIONS = {
    ".txt",
    ".md",
    ".json",
    ".jsonl",
}

# Directories inside conversation sources that never hold conversations.
# ``tool-results``: Claude Code pages large tool outputs to
# ``<session>/tool-results/*.txt`` inside ``~/.claude/projects/<slug>/``.
# They are raw machine dumps referenced from the transcript JSONL — mining
# them stores megabytes of command output as "memories" (field measurement:
# 12.8k drawers from tool-results files on one palace; a single file
# produced 3.6k). Extends the generic SKIP_DIRS set for the convo scanner
# only — project mining semantics are unchanged.
CONVO_SKIP_DIRS = SKIP_DIRS | {"tool-results"}

MIN_CHUNK_SIZE = 30
CHUNK_SIZE = 800  # chars per drawer — align with miner.py
_LINE_GROUP_SIZE = 25  # lines per fallback group when no paragraph breaks
_LINE_FALLBACK_MIN_NEWLINES = 20  # trigger line-group fallback above this newline count
DRAWER_UPSERT_BATCH_SIZE = 1000
MAX_FILE_SIZE = 500 * 1024 * 1024  # 500 MB — skip files larger than this.
# Matches miner.py at 500 MB. Long Claude Code sessions, multi-year
# ChatGPT exports, and lifetime Slack dumps routinely exceed 10 MB; the
# cap at that level silently dropped them with `continue`. Per-drawer
# size is bounded by CHUNK_SIZE, but larger source files still produce
# more drawers and therefore more embedding/storage work — and content
# is normalized and loaded fully into memory before chunking, so memory
# use also scales with source size.


def _path_within_root(path: Path, root: Path) -> bool:
    try:
        path.expanduser().resolve().relative_to(root.expanduser().resolve())
        return True
    except (OSError, ValueError):
        return False


def _is_regular_source_file(filepath: Path, root: Path) -> bool:
    if not _path_within_root(filepath, root):
        return False
    # O_NONBLOCK keeps the S_ISREG verdict below reachable: a blocking open
    # of a FIFO waits in the kernel for a writer, so a named pipe called
    # ``session.jsonl`` would hang this check instead of failing it. See the
    # matching comment in ``miner._read_text_no_follow``, including why the
    # EAGAIN branch re-checks the type and then opens without the flag.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = -1
    try:
        try:
            fd = os.open(filepath, flags)
        except OSError as exc:
            if exc.errno != errno.EAGAIN or not stat.S_ISREG(os.lstat(filepath).st_mode):
                raise
            fd = os.open(filepath, flags & ~getattr(os, "O_NONBLOCK", 0))
        st = os.fstat(fd)
        return stat.S_ISREG(st.st_mode) and st.st_size <= MAX_FILE_SIZE
    except OSError:
        return False
    finally:
        if fd != -1:
            try:
                os.close(fd)
            except OSError:
                pass


def _register_file(
    collection,
    source_file: str,
    wing: str,
    agent: str,
    extract_mode: str,
    content_hash: Optional[str] = None,
):
    """Write a sentinel so file_already_mined() returns True for 0-chunk files.

    Without this, files that normalize to nothing or produce zero chunks are
    re-read and re-processed on every mine run because nothing was written to
    ChromaDB on the first pass.

    Stamps source_mtime like every real drawer does, so a file that later
    grows past the min-chunk-size floor (e.g. a short session that gets
    extended) is correctly detected as changed on the next mine instead of
    being skipped forever by this sentinel.

    Also used to register a file recognized as a content-duplicate of an
    already-mined transcript under a different path (see
    ``prefetch_content_hashes``) — stamping it here means the next run skips
    it via the cheap mtime check instead of re-normalizing and re-hashing it.
    """
    try:
        source_mtime = os.path.getmtime(source_file)
    except OSError:
        source_mtime = None
    sentinel_id = make_convo_sentinel_id(source_file, extract_mode)
    meta = {
        "wing": wing,
        "room": "_registry",
        "source_file": source_file,
        "added_by": agent,
        "filed_at": datetime.now().isoformat(),
        "ingest_mode": "registry",
        "extract_mode": extract_mode,
        "normalize_version": NORMALIZE_VERSION,
        "id_recipe": ID_RECIPE,
    }
    if source_mtime is not None:
        meta["source_mtime"] = source_mtime
    if content_hash is not None:
        meta["content_hash"] = content_hash
    collection.upsert(
        documents=[f"[registry] {source_file}"],
        ids=[sentinel_id],
        metadatas=[meta],
    )


def _source_file_delete_ids(collection, source_file: str, extract_mode: str) -> list[str]:
    """Collect drawer IDs for one source file and extraction mode.

    Legacy conversation drawers did not carry extract_mode; treat those as
    exchange-mode rows so schema rebuilds can still clean them up without
    deleting newer general-mode drawers for the same transcript.
    """
    ids: list[str] = []
    offset = 0
    while True:
        batch = collection.get(
            where={"source_file": source_file},
            limit=1000,
            offset=offset,
            include=["metadatas"],
        )
        batch_ids = batch.get("ids") or []
        metadatas = batch.get("metadatas") or []
        for drawer_id, meta in zip(batch_ids, metadatas):
            if _metadata_matches_extract_mode(meta or {}, extract_mode):
                ids.append(drawer_id)
        if not batch_ids:
            break
        offset += len(batch_ids)
    return ids


# =============================================================================
# CHUNKING — exchange pairs for conversations
# =============================================================================


def chunk_exchanges(
    content: str,
    chunk_size: int = None,
    min_chunk_size: int = None,
) -> list:
    """
    Chunk by exchange pair: one > turn + AI response = one unit.
    Falls back to paragraph chunking if no > markers.

    Optional params override module-level defaults when provided.

    Raises ``ValueError`` if ``chunk_size`` is not a positive integer or
    ``min_chunk_size`` is negative. A non-positive ``chunk_size`` would
    cause ``_chunk_by_exchange`` below to loop forever — ``content[:0]``
    is empty, ``content[0:]`` is the whole string, and the remainder
    never shrinks.
    """
    if chunk_size is None:
        chunk_size = CHUNK_SIZE
    if min_chunk_size is None:
        min_chunk_size = MIN_CHUNK_SIZE

    if chunk_size <= 0:
        raise ValueError(f"chunk_size must be > 0, got {chunk_size}")
    if min_chunk_size < 0:
        raise ValueError(f"min_chunk_size must be >= 0, got {min_chunk_size}")

    lines = content.split("\n")
    quote_lines = sum(1 for line in lines if line.strip().startswith(">"))

    if quote_lines >= 3:
        return _chunk_by_exchange(lines, chunk_size, min_chunk_size)
    else:
        return _chunk_by_paragraph(content, chunk_size, min_chunk_size)


def _chunk_by_exchange(lines: list, chunk_size: int, min_chunk_size: int) -> list:
    """One user turn (>) + the AI response that follows = one or more chunks.

    The full AI response is preserved verbatim.  When the combined
    user-turn + response exceeds chunk_size the response is split across
    consecutive drawers so nothing is silently discarded.

    The active session date is tracked across exchange units too, so a header
    that opened an earlier turn still stamps a later header-less one.
    """
    chunks = []
    active_date = None
    i = 0

    while i < len(lines):
        line = lines[i]
        if line.strip().startswith(">"):
            user_turn = line.strip()
            i += 1

            ai_lines = []
            while i < len(lines):
                next_line = lines[i]
                if next_line.strip().startswith(">") or next_line.strip().startswith("---"):
                    break
                # Preserve the line as-is — blank lines and indentation carry meaning
                # (paragraph breaks, list/code structure) and must survive verbatim.
                ai_lines.append(next_line)
                i += 1

            # Join on newline (not space) so line structure, blank lines, and
            # indentation reach the drawer unchanged. Trim only trailing blank
            # lines produced by the loop stopping at the next `>` turn.
            ai_response = "\n".join(ai_lines).rstrip("\n")
            content = f"{user_turn}\n{ai_response}" if ai_response else user_turn

            # Emit with the date inherited from earlier turns, then advance:
            # _emit_bounded honours a header inside this turn for the slices
            # after it, so a mid-turn stamp can never reach back to earlier ones.
            _emit_bounded(chunks, content, chunk_size, min_chunk_size, active_date=active_date)
            unit_headers = _session_date_headers(content)
            if unit_headers:
                active_date = unit_headers[-1][1]
        else:
            # A header sitting between turns is not a chunk in exchange mode,
            # but it still governs the date of the turns that follow.
            stray_date = _session_date_of_line(line)
            if stray_date is not None:
                active_date = stray_date
            i += 1

    return chunks


# ── LIVING-MEMORY: speaker-aware boundary chunking ─────────────────────────
# Stock mempalace 3.8.0 ``_emit_bounded`` cut a turn with a hard guillotine
# (`content[i : i + chunk_size]`), so a word or contraction straddling the cut
# was sliced in half ("... I'm" -> "'m thinking ...") and every continuation
# drawer lost the speaker prefix it continued, reading as unattributed speech.
# Measured on the G1 Track A LoCoMo audit (2026-12-04): mis-split words plus
# unattributed continuation chunks corrupted recall for multi-speaker
# transcripts. This overlay splits on the widest natural boundary that fits
# (\n\n -> \n -> sentence end -> whitespace -> hard cut only when the window
# holds no boundary at all), tracks the active speaker across lines and
# re-prepends a short label ("Alice: ", "[date] Bob: ") to continuation
# chunks. Invariants: 1 <= len(drawer) <= chunk_size, sequential chunk_index,
# no word sliced while a boundary is available, no token dropped, and
# guaranteed forward progress on pathological input. Re-cut against mempalace
# 3.8.0; upstream candidate.
_SPEAKER_LABEL_RE = re.compile(r"((?:\[[^\]\n]{1,40}\]\s*)?[A-Z][A-Za-z0-9 ._'\-]{0,40}:)\s")


def _speaker_labels(content: str) -> list:
    """Return ``[(line_offset, label), ...]`` for every speaker-labelled line.

    A label is a short name at the start of a line — optionally preceded by a
    bracketed date stamp, ``Alice: `` or ``[2026-12-04] Bob: `` — followed by
    whitespace. The trailing whitespace is normalised to exactly one space so
    a breadcrumb prepended to a continuation chunk reads naturally.
    """
    labels = []
    offset = 0
    for line in content.split("\n"):
        # "Date: 2023-05-08" / "Session Date: 2023-05-08" also *look* like a
        # speaker label ("Date: ") — a standalone session-date header is a
        # stamp, not a speaker, so it is never carried as attribution.
        if _session_date_of_line(line) is None:
            match = _SPEAKER_LABEL_RE.match(line)
            if match:
                labels.append((offset, match.group(1).rstrip() + " "))
        offset += len(line) + 1
    return labels


# ── LIVING-MEMORY: session-date header carry-forward ───────────────────────
# Standalone session-date lines ("[date:2023-05-08]", "[2023-05-08]",
# "Date: 2023-05-08", "Session Date: 2023-05-08", "## Session 1 — 2023-05-08",
# "### 2023-05-08", "=== 2023-05-08 ===", "--- 2023-05-08 ---") mark the day a
# session took place, but they live on their own line — and ``_chunk_cut``
# prefers the nearest newline, so the header lands alone in drawer 0 while
# every continuation drawer (and every later paragraph that does not repeat
# the header) is filed with no date at all. Recall for "what did we discuss on
# 2023-05-08" then only hits the 18-character header drawer. This overlay
# tracks the active session date while slicing and re-prepends a compact
# "[date:YYYY-MM-DD] " breadcrumb to drawers that would otherwise lose it,
# alongside the speaker label they already carry. Detection is a strict
# whole-line match on a short (<= 64 char) line, so ordinary prose that merely
# mentions a date ("On 2023-05-08 we visited ...") never matches; a drawer that
# already begins with the date, or whose speaker label already carries a
# bracketed date ("[2023-05-08] Bob: "), is never double-stamped. The combined
# breadcrumb obeys the same chunk_size // 4 cap as the speaker label: when a
# tiny budget cannot hold both, attribution wins and the date breadcrumb is
# dropped rather than starving the payload.
_ISO_DATE_PATTERN = r"\d{4}-\d{2}-\d{2}"
_SESSION_DATE_MAX_LEN = 64  # a real header line is short; prose is not
_SESSION_DATE_HEADER_RES = (
    # [date:2023-05-08] / [2023-05-08] / (date: 2023-05-08)
    re.compile(
        rf"^[\[(]\s*(?:session\s+)?(?:date\s*:?\s*)?(?P<date>{_ISO_DATE_PATTERN})\s*[\])]$",
        re.IGNORECASE,
    ),
    # Date: 2023-05-08 / Session Date: 2023-05-08 / Date — 2023-05-08
    re.compile(
        rf"^(?:session\s+)?date\s*[:\-—–]\s*(?P<date>{_ISO_DATE_PATTERN})$",
        re.IGNORECASE,
    ),
    # ## Session 1 — 2023-05-08 / ### 2023-05-08 / ## 2023-05-08
    re.compile(
        rf"^#{{1,6}}\s*(?:session\b[^#\n]{{0,40}}?)?(?P<date>{_ISO_DATE_PATTERN})$",
        re.IGNORECASE,
    ),
    # === 2023-05-08 === / --- 2023-05-08 ---
    re.compile(rf"^(?:=|-){2,}\s*(?P<date>{_ISO_DATE_PATTERN})\s*(?:=|-){2,}$"),
    # Session 1 — 2023-05-08 (bare, no heading marker)
    re.compile(
        rf"^session\b[^#\n]{{0,40}}?(?P<date>{_ISO_DATE_PATTERN})$",
        re.IGNORECASE,
    ),
)
# A drawer "starts with the date" when its first characters are a bare,
# bracketed, or "[date:...]"-labelled ISO stamp — the shape the breadcrumb
# itself uses. Used to suppress a second stamp on a drawer that kept its header.
_LEADING_DATE_RE = re.compile(
    rf"^[\[(]?\s*(?:session\s+)?(?:date\s*:?\s*)?(?P<date>{_ISO_DATE_PATTERN})",
    re.IGNORECASE,
)
# A speaker label that already carries a bracketed date ("[2023-05-08] Bob: ")
# is left exactly as it is — stamping a session date next to it would put two
# dates on one drawer.
_BRACKETED_DATE_RE = re.compile(
    rf"[\[(]\s*(?:session\s+)?(?:date\s*:?\s*)?{_ISO_DATE_PATTERN}\s*[\])]",
    re.IGNORECASE,
)


def _session_date_of_line(line: str) -> Optional[str]:
    """The ISO session date when ``line`` is a standalone session-date header.

    Only WHOLE lines count: the stripped line must match one of the documented
    header shapes and fit in ``_SESSION_DATE_MAX_LEN`` characters, so ordinary
    prose that merely mentions a date ("On 2023-05-08 we visited ...") never
    matches — which is what keeps a breadcrumb off unrelated drawers.
    """
    stripped = line.strip()
    if not stripped or len(stripped) > _SESSION_DATE_MAX_LEN:
        return None
    for pattern in _SESSION_DATE_HEADER_RES:
        match = pattern.match(stripped)
        if match:
            return match.group("date")
    return None


def _session_date_headers(content: str) -> list:
    """Return ``[(offset, "YYYY-MM-DD"), ...]`` for standalone session-date lines.

    ``offset`` is the index where the stripped line begins, so a slice that
    starts on the header can be recognised and left un-restamped.
    """
    headers = []
    offset = 0
    for line in content.split("\n"):
        session_date = _session_date_of_line(line)
        if session_date is not None:
            headers.append((offset + (len(line) - len(line.lstrip())), session_date))
        offset += len(line) + 1
    return headers


def _date_breadcrumb(date: Optional[str]) -> str:
    """Compact breadcrumb stamped onto a drawer that would otherwise lose its date."""
    return f"[date:{date}] " if date else ""


def _leading_date_at(content: str, pos: int) -> Optional[str]:
    """The ISO date a slice starting at ``pos`` already opens with, if any.

    Used to suppress a breadcrumb on a drawer that kept its own header. Only a
    short lead-in (``[``, ``date:``, ``session ``) may precede the stamp, and a
    sentence that merely starts with a date is still just prose — over-matching
    here can only cost a breadcrumb, never duplicate one.
    """
    window = content[pos : pos + len(_ISO_DATE_PATTERN) + 16]
    match = _LEADING_DATE_RE.match(window)
    if not match:
        return None
    lead = window[: match.start("date")]
    return match.group("date") if len(lead) <= 16 else None


def _chunk_cut(content: str, pos: int, budget: int) -> int:
    """Exclusive end index for the piece starting at ``pos``, at most ``budget`` wide.

    Preference order, widest-first: paragraph break (``\\n\\n``), line break
    (``\\n``), sentence end (terminator + whitespace), any whitespace, and only
    then a hard cut — which is the sole option for a whitespace-free blob
    (hash, base64, minified code) and is what keeps that case terminating.
    """
    total = len(content)
    if pos + budget >= total:
        return total
    window = content[pos : pos + budget]
    cut = window.rfind("\n\n", 1)
    if cut > 0:
        return pos + cut + 2
    cut = window.rfind("\n", 1)
    if cut > 0:
        return pos + cut + 1
    last_ws = -1
    for i in range(len(window) - 1, 0, -1):
        char = window[i]
        if char in ".!?" and (i + 1 == len(window) or window[i + 1].isspace()):
            return pos + i + 1
        if last_ws < 0 and char.isspace():
            last_ws = i
    if last_ws > 0:
        return pos + last_ws
    return pos + budget


def _emit_bounded(
    chunks: list,
    content: str,
    chunk_size: int,
    min_chunk_size: int,
    active_date: Optional[str] = None,
) -> None:
    """Append ``content`` as one or more drawers, none exceeding ``chunk_size``.

    The ``min_chunk_size`` floor gates the WHOLE call (drops the input if
    its stripped length is at or below the floor, treated as noise). Once
    the input passes the floor, every slice is emitted so a small trailing
    remainder is preserved instead of silently dropped.

    Splitting is boundary-aware (see the LIVING-MEMORY blocks above): each
    slice ends on the widest natural boundary that fits, so a word or
    contraction is never cut in half while whitespace exists, and the
    active speaker label is re-prepended to continuation slices so a
    drawer keeps its attribution. A label wider than a quarter of
    ``chunk_size`` is not prepended — it would eat the budget — and the
    candidate slice is trimmed to fit either way, so every drawer stays
    within ``1..chunk_size``. The cursor always advances, so a
    whitespace-free blob degrades to a hard cut instead of looping.

    ``active_date`` is the session date already in force when ``content``
    begins (carried in from a previous paragraph or exchange). A standalone
    session-date header inside ``content`` supersedes it from that point on,
    and the resulting breadcrumb ``"[date:YYYY-MM-DD] "`` is prepended to
    every drawer that would otherwise be filed without its date — including
    the first drawer of an inherited-date paragraph. No drawer is stamped
    twice: a slice that already opens with the date (or whose speaker label
    already carries a bracketed date) is left alone, and a combined
    breadcrumb wider than ``chunk_size // 4`` drops the date part rather
    than starving the payload or losing attribution.
    """
    if chunk_size <= 0 or len(content.strip()) <= min_chunk_size:
        return

    total = len(content)
    labels = _speaker_labels(content)
    label_at = dict(labels)
    label_idx = -1  # last label seen at or before ``pos`` (monotonic cursor)
    headers = _session_date_headers(content)
    header_at = dict(headers)
    header_idx = -1  # last session-date header at or before ``pos``
    prefix_cap = chunk_size // 4
    pos = 0
    while pos < total:
        # Boundary whitespace is not payload: drop it so a prepended
        # breadcrumb sits at the very start of the drawer.
        while pos < total and content[pos].isspace():
            pos += 1
        if pos >= total:
            break
        while label_idx + 1 < len(labels) and labels[label_idx + 1][0] <= pos:
            label_idx += 1
        while header_idx + 1 < len(headers) and headers[header_idx + 1][0] <= pos:
            header_idx += 1
        own_label = label_at.get(pos)
        speaker = own_label if own_label else (labels[label_idx][1] if label_idx >= 0 else None)
        session_date = headers[header_idx][1] if header_idx >= 0 else active_date
        speaker_prefix = speaker if (speaker and not own_label) else ""
        if len(speaker_prefix) > prefix_cap:
            speaker_prefix = ""
        date_prefix = ""
        if session_date and not (speaker and _BRACKETED_DATE_RE.search(speaker)):
            # Skip when the slice itself still carries the date (either as a
            # standalone header line or as a leading "[date:...]" stamp).
            if pos not in header_at and _leading_date_at(content, pos) is None:
                date_prefix = _date_breadcrumb(session_date)
                if len(date_prefix) + len(speaker_prefix) > prefix_cap:
                    date_prefix = ""  # graceful fallback: attribution wins
        prefix = date_prefix + speaker_prefix
        budget = chunk_size - len(prefix)
        if budget < 1:  # a 1-2 char budget can never hold a label
            prefix, budget = "", chunk_size
        end = _chunk_cut(content, pos, budget)
        if end <= pos:  # defensive: always advance, never loop forever
            end = min(pos + max(1, budget), total)
        piece = content[pos:end].rstrip()
        if piece:
            chunks.append({"content": prefix + piece, "chunk_index": len(chunks)})
        pos = end


def _chunk_by_paragraph(content: str, chunk_size: int, min_chunk_size: int) -> list:
    """Fallback: chunk by paragraph breaks.

    A paragraph that repeats no session-date header inherits the date of the
    section it sits in — the active date is tracked ACROSS paragraphs (and
    across line-group fallback groups) and handed to ``_emit_bounded``, and a
    later header supersedes it from that paragraph on. Without this an
    unterminated session ("## Session 1 — 2023-05-08" followed by several
    header-less paragraphs) loses its date after the first paragraph.
    """
    chunks = []
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
    active_date = None

    # If no paragraph breaks and long content, chunk by line groups
    if len(paragraphs) <= 1 and content.count("\n") > _LINE_FALLBACK_MIN_NEWLINES:
        lines = content.split("\n")
        for i in range(0, len(lines), _LINE_GROUP_SIZE):
            group = "\n".join(lines[i : i + _LINE_GROUP_SIZE]).strip()
            _emit_bounded(chunks, group, chunk_size, min_chunk_size, active_date=active_date)
            group_headers = _session_date_headers(group)
            if group_headers:
                active_date = group_headers[-1][1]
        return chunks

    for para in paragraphs:
        # Emit with the date inherited from the preceding paragraphs, then
        # advance to this paragraph's last header for everything after it —
        # _emit_bounded already honours a header for the slices behind it, so
        # an inherited date can never overtake its own paragraph's section.
        _emit_bounded(chunks, para, chunk_size, min_chunk_size, active_date=active_date)
        para_headers = _session_date_headers(para)
        if para_headers:
            active_date = para_headers[-1][1]

    return chunks


# =============================================================================
# ROOM DETECTION — topic-based for conversations
# =============================================================================

TOPIC_KEYWORDS = {
    "technical": [
        "code",
        "python",
        "function",
        "bug",
        "error",
        "api",
        "database",
        "server",
        "deploy",
        "git",
        "test",
        "debug",
        "refactor",
    ],
    "architecture": [
        "architecture",
        "design",
        "pattern",
        "structure",
        "schema",
        "interface",
        "module",
        "component",
        "service",
        "layer",
    ],
    "planning": [
        "plan",
        "roadmap",
        "milestone",
        "deadline",
        "priority",
        "sprint",
        "backlog",
        "scope",
        "requirement",
        "spec",
    ],
    "decisions": [
        "decided",
        "chose",
        "picked",
        "switched",
        "migrated",
        "replaced",
        "trade-off",
        "alternative",
        "option",
        "approach",
    ],
    "problems": [
        "problem",
        "issue",
        "broken",
        "failed",
        "crash",
        "stuck",
        "workaround",
        "fix",
        "solved",
        "resolved",
    ],
}


def detect_convo_room(content: str) -> str:
    """Score conversation content against topic keywords."""
    content_lower = content[:3000].lower()
    scores = {}
    for room, keywords in TOPIC_KEYWORDS.items():
        score = sum(1 for kw in keywords if kw in content_lower)
        if score > 0:
            scores[room] = score
    if scores:
        return max(scores, key=scores.get)
    return "general"


# =============================================================================
# PALACE OPERATIONS
# =============================================================================


# =============================================================================
# SCAN FOR CONVERSATION FILES
# =============================================================================


def scan_convos(convo_dir: str, include_subagents: bool = False) -> list:
    """Find all potential conversation files.

    Skips symlinks and oversized files. Each skipped symlink is logged to
    ``sys.stderr`` with a ``  SKIP: <relative-path> (symlink)`` line so the
    caller can tell why an apparent conversation directory yielded no files.

    By default, directories named ``subagents`` are skipped: Claude Code
    records Explore/Plan/Grep subagent transcripts there, and on typical
    workspaces they outnumber main session files by one to two orders of
    magnitude. Pass ``include_subagents=True`` to mine them anyway.

    The match is case-insensitive on the directory name only (``subagents``
    or ``Subagents``), so directories like ``mysubagents`` or
    ``subagentsbackup`` are not affected.
    """
    # A direct conversation file is a valid source. For a file, feed only
    # its basename through the existing directory validation loop.
    requested_path = Path(convo_dir).expanduser()
    single_file = requested_path.is_file()
    convo_path = (requested_path.parent if single_file else requested_path).resolve()
    scan_entries = (
        [(str(convo_path), [], [requested_path.name])] if single_file else os.walk(convo_path)
    )
    files = []
    for root, dirs, filenames in scan_entries:
        dirs[:] = [
            d
            for d in dirs
            if d not in CONVO_SKIP_DIRS and (include_subagents or d.lower() != "subagents")
        ]
        for filename in filenames:
            if filename.endswith(".meta.json"):
                continue
            filepath = Path(root) / filename
            if filepath.suffix.lower() in CONVO_EXTENSIONS:
                # Skip symlinks and oversized files
                if filepath.is_symlink():
                    rel = filepath.relative_to(convo_path).as_posix()
                    try:
                        print(f"  SKIP: {rel} (symlink)", file=sys.stderr)
                    except OSError:
                        pass
                    continue
                # Skip files exceeding size limit, or those whose stat() raises
                # (permission denied, racing delete, broken symlink that
                # survived the earlier is_symlink check). Both branches log
                # to stderr to match the SKIP: (symlink) line above; silent
                # drops at this gate were the original #923 complaint.
                try:
                    file_stat = filepath.stat()
                    # Drop non-regular entries (FIFO, socket, device node)
                    # before any reader touches them — see the matching
                    # gate in ``miner.scan_project``.
                    if not stat.S_ISREG(file_stat.st_mode):
                        print(
                            f"  SKIP: {filepath.name} (not a regular file)",
                            file=sys.stderr,
                        )
                        continue
                    file_size = file_stat.st_size
                    if file_size > MAX_FILE_SIZE:
                        print(
                            f"  SKIP: {filepath.name} ({file_size / (1024 * 1024):.1f} MB)"
                            f" exceeds {MAX_FILE_SIZE // (1024 * 1024)} MB limit",
                            file=sys.stderr,
                        )
                        continue
                except OSError as exc:
                    # Prefer ``exc.strerror`` so the path isn't duplicated in
                    # the output (see the matching comment in
                    # ``miner.scan_project``).
                    print(
                        f"  SKIP: {filepath.name} (stat error: {exc.strerror or exc})",
                        file=sys.stderr,
                    )
                    continue
                if not _is_regular_source_file(filepath, convo_path):
                    continue
                files.append(filepath)
    return files


# =============================================================================
# MINE CONVERSATIONS
# =============================================================================


def _extract_authored_at(filepath):
    """Most-recent message timestamp in a transcript, used as the drawer's authored date.

    Both Claude Code and Codex JSONL transcripts carry a top-level ISO-8601
    ``timestamp`` on each line. We take the max so ``authored_at`` reflects when the
    content was actually written, independent of when it was mined (``filed_at``).
    This restores chronology: a session from days ago keeps its real date even when
    re-mined today, instead of every drawer collapsing to ingest time. Returns None
    for formats without per-line timestamps (e.g. plain ``.md``).
    """
    path = Path(filepath)
    if path.suffix != ".jsonl":
        return None
    latest = None
    try:
        with path.open(encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    ts = json.loads(line).get("timestamp")
                except (ValueError, TypeError, AttributeError):
                    continue
                # ISO-8601 timestamps are strings; guard against a non-string
                # ``timestamp`` so a malformed line can't raise TypeError on compare.
                if isinstance(ts, str) and (latest is None or ts > latest):
                    latest = ts
    except OSError:
        return None
    return latest


def _file_chunks_locked(
    collection,
    source_file,
    chunks,
    wing,
    room,
    agent,
    extract_mode,
    authored_at=None,
    content_hash=None,
):
    """Lock the source file, purge stale drawers, and upsert fresh chunks.

    Combines the per-file serialization that prevents concurrent agents from
    duplicating work (via mine_lock) with the rebuild contract
    (purge-before-insert so stale drawers never survive) that fires on
    either a normalize-version bump OR a changed/grown source file (mtime
    differs from what's stored) -- transcripts are not assumed immutable,
    since a Claude Code session keeps appending to its own file while
    active and /compact or /clear can rewrite one in place.

    Returns (drawers_added, room_counts_delta, skipped).
    """
    room_counts_delta: dict = defaultdict(int)
    drawers_added = 0
    with mine_lock(source_file):
        # Re-check after lock — another agent may have just finished this file
        # at the current schema/mtime. A stale hit here returns False, so we
        # still fall through to the purge+rebuild path below.
        if file_already_mined(collection, source_file, check_mtime=True, extract_mode=extract_mode):
            return 0, room_counts_delta, True

        # Purge stale drawers first. Fires both on a normalize-schema bump
        # (file_already_mined() returned False for pre-v2 drawers) and on a
        # changed/grown transcript (mtime differs) — clean them out so the
        # source doesn't end up with mixed old/new drawers.
        #
        # A failed purge must abort this file's mine attempt rather than
        # fall through to upsert: proceeding on top of an unpurged (or
        # partially purged) set produces duplicate/stale drawers under
        # mixed schema versions, with no operator-visible signal beyond a
        # debug log (#105 — convo_miner's own instance of the same swallow
        # already fixed for miner.py at #23). Returning here leaves the old
        # drawers' stored mtime untouched, so the next mine still sees a
        # mismatch and retries.
        try:
            delete_ids = _source_file_delete_ids(collection, source_file, extract_mode)
            if delete_ids:
                collection.delete(ids=delete_ids)
        except Exception as exc:
            print(
                f"  ! [skip] stale-drawer purge failed for {source_file!r} "
                f"({exc!r}); leaving existing drawers untouched, will retry "
                f"on the next mine",
                file=sys.stderr,
            )
            logger.debug("Stale-drawer purge failed for %s", source_file, exc_info=True)
            return 0, room_counts_delta, True

        # Batch chunks into bounded upserts so large transcripts keep most of
        # the embedding speedup without one huge Chroma/SQLite request. Keep
        # one filed_at per source file so all transcript drawers share an
        # ingest timestamp.
        #
        # Every drawer of this pass carries ``chunk_total`` so
        # ``file_already_mined`` / ``prefetch_mined_set`` can tell a complete
        # multi-batch mine from one that crashed mid-file (#2183). Without it
        # a stable mtime + any surviving drawer permanently skips the file
        # and the missing exchanges never come back.
        filed_at = datetime.now().isoformat()
        try:
            source_mtime = os.path.getmtime(source_file)
        except OSError:
            source_mtime = None
        chunk_total = len(chunks)
        try:
            for batch_start in range(0, len(chunks), DRAWER_UPSERT_BATCH_SIZE):
                batch_docs: list = []
                batch_ids: list = []
                batch_metas: list = []
                for chunk in chunks[batch_start : batch_start + DRAWER_UPSERT_BATCH_SIZE]:
                    chunk_room = (
                        chunk.get("memory_type", room) if extract_mode == "general" else room
                    )
                    if extract_mode == "general":
                        room_counts_delta[chunk_room] += 1
                    drawer_id = make_convo_drawer_id(
                        wing, chunk_room, source_file, extract_mode, chunk["chunk_index"]
                    )
                    batch_docs.append(chunk["content"])
                    batch_ids.append(drawer_id)
                    meta = {
                        "wing": wing,
                        "room": chunk_room,
                        "hall": _detect_hall_cached(chunk["content"]),
                        "source_file": source_file,
                        "chunk_index": chunk["chunk_index"],
                        "added_by": agent,
                        "filed_at": filed_at,
                        "entities": entities_metadata(chunk["content"]),
                        "authored_at": authored_at if authored_at is not None else filed_at,
                        "ingest_mode": "convos",
                        "extract_mode": extract_mode,
                        "normalize_version": NORMALIZE_VERSION,
                        "id_recipe": ID_RECIPE,
                        "chunk_total": chunk_total,
                    }
                    if source_mtime is not None:
                        meta["source_mtime"] = source_mtime
                    # Stamp content_hash only on chunk 0 so multi-conversation
                    # privacy-export hashes are not O(N²)-duplicated across every
                    # chunk row. ``prefetch_content_hashes`` still finds them —
                    # it scans all drawers and splits comma-joined hash fields.
                    if content_hash is not None and chunk.get("chunk_index", 0) == 0:
                        meta["content_hash"] = content_hash
                    batch_metas.append(meta)
                assert_no_collisions(list(zip(batch_ids, batch_metas)), collection)
                try:
                    collection.upsert(
                        documents=batch_docs,
                        ids=batch_ids,
                        metadatas=batch_metas,
                    )
                    drawers_added += len(batch_docs)
                except Exception as e:
                    if "already exists" not in str(e).lower():
                        raise
        except Exception:
            # A successful earlier batch has the source's current mtime and
            # chunk_total. Leaving those drawers behind would make the next
            # run treat the incomplete set as fully filed (#2183 / #2122).
            try:
                delete_ids = _source_file_delete_ids(collection, source_file, extract_mode)
                if delete_ids:
                    collection.delete(ids=delete_ids)
            except Exception:
                logger.warning(
                    "Failed to clean partial convo drawers after upsert error for %s",
                    source_file,
                    exc_info=True,
                )
            raise
    return drawers_added, room_counts_delta, False


def _is_ai_tool_path(path: Path) -> bool:
    """Return True when `path` lives inside a known AI-tool storage dir.

    Detected paths (exact-segment match — substrings like `.gemini-backup`
    or `.codex-archive` do NOT match):
      - any segment ``.codex`` (Codex CLI sessions / archives)
      - any segment ``.gemini`` (Gemini CLI sessions under ~/.gemini/tmp/...)
      - the consecutive segment pair ``.claude/projects`` (Claude Code).
        ``.claude`` alone is NOT matched — that is the settings/config dir,
        not a conversation source.

    Used by ``_resolve_wing`` to default the destination wing to
    ``wing_api`` when the user hasn't passed an explicit ``--wing``.
    """
    try:
        parts = path.resolve().parts
    except (OSError, RuntimeError):
        return False

    if ".codex" in parts:
        return True
    if ".gemini" in parts:
        return True
    for i in range(len(parts) - 1):
        if parts[i] == ".claude" and parts[i + 1] == "projects":
            return True
    return False


def _split_new_and_duplicate_conversations(
    conversations: list,
    wing: str,
    source_file: str,
    mined_content_hashes: dict,
) -> tuple:
    """Hash each conversation and split them into (new, duplicate) lists.

    A conversation is a duplicate when its hash is already registered under
    a *different* source_file in the same wing — mining the same transcript
    into a second wing is a deliberate re-file, not a repeat, so the lookup
    is scoped to (wing, hash). Returns ([(hash, text), ...] new, [(hash,
    dup_source_file), ...] duplicates).
    """
    new_items = []
    duplicates = []
    for conversation in conversations:
        content_hash = hashlib.sha256(conversation.strip().encode("utf-8")).hexdigest()
        dup_source = mined_content_hashes.get((wing, content_hash))
        if dup_source is None or dup_source == source_file:
            new_items.append((content_hash, conversation))
        else:
            duplicates.append((content_hash, dup_source))
    return new_items, duplicates


def _is_unchanged_since_last_mine(source_file: str, mined_mtimes: dict) -> bool:
    """True iff source_file was mined at the current schema AND its on-disk
    mtime still matches what was stored -- the mtime-aware replacement for
    "we've seen this source_file before" (transcripts are not immutable).

    False (re-mine) whenever the file isn't in mined_mtimes at all, its
    stored mtime is None (never recorded -- pre-mtime-tracking drawer, or
    getmtime failed when it was written), or getmtime fails right now
    (treat as changed rather than silently trusting stale data).
    """
    if source_file not in mined_mtimes:
        return False
    stored_mtime = mined_mtimes[source_file]
    if stored_mtime is None:
        return False
    try:
        current_mtime = os.path.getmtime(source_file)
    except OSError:
        return False
    return abs(stored_mtime - current_mtime) < 0.001


def _resolve_wing(convo_path: Path, wing: Optional[str]) -> str:
    """Determine the destination wing for ``mine_convos``.

    Precedence (first match wins):

      1. Explicit ``wing`` argument from the user — always wins, even on
         an AI-tool path. Empty string is treated as "no wing".
      2. AI-tool path detection — defaults to ``wing_api`` so Claude
         Code / Codex / Gemini conversations group under a single wing
         dedicated to API-sourced content.
      3. Basename fallback — sanitized via ``config.normalize_wing_name``
         (lowercase, spaces/hyphens collapsed to underscores). Shared
         single source of truth with ``cmd_init``,
         ``room_detector_local``, and ``miner.load_config`` so all
         wing-slug producers stay in sync (per #1194 consolidation).
    """
    from .config import normalize_wing_name

    if wing:
        return wing
    if _is_ai_tool_path(convo_path):
        return "wing_api"
    return normalize_wing_name(convo_path.name)


def mine_convos(
    convo_dir: str,
    palace_path: str,
    wing: str = None,
    agent: str = "mempalace",
    limit: int = 0,
    dry_run: bool = False,
    extract_mode: str = "exchange",
    include_subagents: bool = False,
):
    """Mine a directory of conversation files into the palace.

    extract_mode:
        "exchange" — default exchange-pair chunking (Q+A = one unit)
        "general"  — general extractor: decisions, preferences, milestones, problems, emotions
    include_subagents:
        False (default) — skip Claude Code ``subagents/`` directories
        True            — also mine subagent transcripts

    The real work is in :func:`_mine_convos_impl`; this wrapper holds the
    per-palace flock around it so two concurrent ``mempalace mine --mode
    convos`` invocations against the same palace can't pile up. This
    mirrors the pattern in :func:`mempalace.miner.mine`. The lock is
    non-blocking: ``MineAlreadyRunning`` propagates to the CLI (which
    renders a holder-aware message and exits non-zero) or to in-process
    callers that expect to coexist with another writer.

    Dry-run skips the lock — it never writes to the palace and so cannot
    corrupt anything, and skipping the lock lets dry-run probes coexist
    with a live mine.

    Chunking parameters (chunk_size, min_chunk_size) are read from
    MempalaceConfig inside :func:`_mine_convos_impl` so `config.json`
    governs both this path and the project-file miner in `miner.py`.
    """
    if dry_run:
        return _mine_convos_impl(
            convo_dir,
            palace_path,
            wing=wing,
            agent=agent,
            limit=limit,
            dry_run=dry_run,
            extract_mode=extract_mode,
            include_subagents=include_subagents,
        )

    with mine_palace_lock(palace_path):
        return _mine_convos_impl(
            convo_dir,
            palace_path,
            wing=wing,
            agent=agent,
            limit=limit,
            dry_run=dry_run,
            extract_mode=extract_mode,
            include_subagents=include_subagents,
        )


def _compute_hallways_for_wing_safe(wing, collection, drawers_filed, config=None):
    """Auto-populate the associative graph from the entities just mined.

    Best-effort: hallway computation must never fail an otherwise-good mine, and is
    skipped when nothing new was filed.
    """
    if drawers_filed <= 0:
        return
    try:
        from .hallways import compute_hallways_for_wing

        compute_hallways_for_wing(wing, col=collection, config=config)
    except Exception as exc:
        print(f"  (hallways skipped: {exc})")


def _normalize_convo_conversations(
    filepath: Path,
    source_file: str,
    cfg_min_chunk_size: int,
    collection,
    wing: str,
    agent: str,
    extract_mode: str,
    dry_run: bool,
) -> Optional[list]:
    """Normalize a transcript file into its individual conversations,
    registering it as filed when there's nothing worth mining. Returns None
    when the caller should skip the file (normalize failed, or normalized
    content is too short to chunk).

    Kept as separate conversations rather than joined into one string so
    dedup can hash and skip per conversation — a Claude.ai privacy export
    bundles every conversation into a single file, and hashing the joined
    bundle means one new conversation added to a re-export changes the
    whole-file hash and hides the conversations that didn't change.
    """
    try:
        conversations = [c for c in normalize_conversations(str(filepath)) if c]
    except (OSError, ValueError):
        if not dry_run:
            _register_file(collection, source_file, wing, agent, extract_mode)
        return None

    total_len = sum(len(c.strip()) for c in conversations)
    if not conversations or total_len < cfg_min_chunk_size:
        if not dry_run:
            _register_file(collection, source_file, wing, agent, extract_mode)
        return None

    return conversations


def _open_convo_collection(
    palace_path: str,
    *,
    dry_run: bool,
):
    """Open the conversation collection without creating it during dry-run."""
    if not dry_run:
        return get_collection(palace_path)

    try:
        return get_collection(
            palace_path,
            create=False,
            read_only=True,
        )
    except PalaceNotFoundError:
        # A missing palace or uninitialized collection represents empty
        # prior state to a dry-run. Do not create either one.
        return None


def _mine_convos_impl(
    convo_dir: str,
    palace_path: str,
    wing: str = None,
    agent: str = "mempalace",
    limit: int = 0,
    dry_run: bool = False,
    extract_mode: str = "exchange",
    include_subagents: bool = False,
):
    from .config import MempalaceConfig

    palace_config = MempalaceConfig(palace_path=palace_path)
    cfg_chunk_size = palace_config.chunk_size
    # Only override convo_miner's MIN_CHUNK_SIZE when the user has set
    # min_chunk_size explicitly. min_chunk_size_explicit returns the
    # validated value or None — None keeps convo's lower 30-char floor
    # (more permissive than the 50-char project default, so short
    # exchanges aren't dropped). Using the validated accessor (not raw
    # _file_config) means a garbage/negative/bool config value can't
    # TypeError the length gate below or ValueError out of
    # chunk_exchanges and abort convo ingest.
    explicit_min = palace_config.min_chunk_size_explicit
    cfg_min_chunk_size = explicit_min if explicit_min is not None else MIN_CHUNK_SIZE

    convo_path = Path(convo_dir).expanduser().resolve()
    wing = _resolve_wing(convo_path, wing)

    files = scan_convos(convo_dir, include_subagents=include_subagents)

    print(f"\n{'=' * 55}")
    print("  MemPalace Mine -- Conversations")
    print(f"{'=' * 55}")
    print(f"  Wing:    {wing}")
    print(f"  Source:  {convo_path}")
    limit_suffix = f" (limit: {limit} new)" if limit > 0 else ""
    print(f"  Files:   {len(files)}{limit_suffix}")
    print(f"  Palace:  {palace_path}")
    if dry_run:
        print("  DRY RUN -- nothing will be filed")
    print(f"{'-' * 55}\n")

    collection = _open_convo_collection(
        palace_path,
        dry_run=dry_run,
    )

    # Bulk pre-fetch already-mined source_file -> stored mtime in one
    # paginated pass instead of `len(files)` separate WHERE-source_file
    # queries. On a 150k-drawer palace each per-file query costs ~2s, so a
    # 2000-file sweep used to spend >1h just deciding to skip.
    # prefetch_mined_set() does the same decisions in a single scan; loop
    # body becomes an O(1) dict lookup + a cheap local mtime comparison.
    mined_mtimes: dict = (
        prefetch_mined_set(collection, extract_mode=extract_mode) if collection is not None else {}
    )
    # content_hash -> source_file for transcripts already filed. Repeated
    # exports from Claude/ChatGPT commonly land under a new filename each
    # run even when the conversation itself is unchanged, so the
    # source_file-keyed skip above ("mined_mtimes") never recognizes them —
    # this catches the same conversation reappearing at a new path.
    mined_content_hashes: dict = (
        prefetch_content_hashes(collection, extract_mode=extract_mode)
        if collection is not None
        else {}
    )

    total_drawers = 0
    files_mined = 0
    files_skipped = 0
    files_processed = 0
    room_counts = defaultdict(int)

    for i, filepath in enumerate(files, 1):
        files_processed = i
        source_file = str(filepath)

        # Skip only if already filed at the current NORMALIZE_VERSION AND
        # unchanged on disk since. Transcripts are NOT assumed immutable:
        # a Claude Code session keeps appending to the same file while
        # active, and /compact or /clear can rewrite one in place -- so
        # "we've seen this source_file before" alone is not sufficient.
        # Falling through re-mines: _file_chunks_locked purges this
        # source_file's stale drawers before inserting fresh ones, so this
        # never leaves duplicates behind.
        if _is_unchanged_since_last_mine(source_file, mined_mtimes):
            files_skipped += 1
            continue

        if not _is_regular_source_file(filepath, Path(convo_dir).expanduser().resolve()):
            files_skipped += 1
            continue

        conversations = _normalize_convo_conversations(
            filepath,
            source_file,
            cfg_min_chunk_size,
            collection,
            wing,
            agent,
            extract_mode,
            dry_run,
        )
        if conversations is None:
            continue

        # Hash and dedup per conversation, not per file: a Claude/ChatGPT
        # privacy export bundles every conversation into one file, so a
        # re-export that adds one new conversation changes the whole-file
        # hash and would hide the conversations that didn't change if we
        # hashed the joined bundle. Conversations whose hash is already
        # filed under a different source_file in this wing are dropped;
        # the rest are re-joined and mined as usual.
        new_items, duplicates = _split_new_and_duplicate_conversations(
            conversations, wing, source_file, mined_content_hashes
        )
        if not new_items:
            if not dry_run:
                _register_file(collection, source_file, wing, agent, extract_mode)
            dup_source = duplicates[0][1]
            print(
                f"  = [{i:4}/{len(files)}] {filepath.name[:50]:50} "
                f"duplicate of {Path(dup_source).name}"
            )
            files_skipped += 1
            continue

        content = "\n\n".join(text for _, text in new_items)
        content_hash = ",".join(h for h, _ in new_items)

        # Chunk — either exchange pairs or general extraction
        if extract_mode == "general":
            from .general_extractor import extract_memories

            chunks = extract_memories(content, chunk_size=cfg_chunk_size)
            # Each chunk already has memory_type; use it as the room name
        else:
            chunks = chunk_exchanges(
                content,
                chunk_size=cfg_chunk_size,
                min_chunk_size=cfg_min_chunk_size,
            )

        if not chunks:
            if not dry_run:
                _register_file(collection, source_file, wing, agent, extract_mode)
            continue

        # Detect room from content (general mode uses memory_type instead)
        if extract_mode != "general":
            room = detect_convo_room(content)
        else:
            room = None  # set per-chunk below

        if dry_run:
            if extract_mode == "general":
                from collections import Counter

                type_counts = Counter(c.get("memory_type", "general") for c in chunks)
                types_str = ", ".join(f"{t}:{n}" for t, n in type_counts.most_common())
                print(f"    [DRY RUN] {filepath.name} -> {len(chunks)} memories ({types_str})")
            else:
                print(f"    [DRY RUN] {filepath.name} -> room:{room} ({len(chunks)} drawers)")
            total_drawers += len(chunks)
            # Track room counts
            if extract_mode == "general":
                for c in chunks:
                    room_counts[c.get("memory_type", "general")] += 1
            else:
                room_counts[room] += 1
            files_mined += 1
            if limit > 0 and files_mined >= limit:
                break
            continue

        if extract_mode != "general":
            room_counts[room] += 1

        # Lock + purge stale + file fresh chunks. Lock serializes concurrent
        # agents; purge removes pre-v2 drawers so the schema bump applies.
        drawers_added, room_delta, skipped = _file_chunks_locked(
            collection,
            source_file,
            chunks,
            wing,
            room,
            agent,
            extract_mode,
            authored_at=_extract_authored_at(filepath),
            content_hash=content_hash,
        )
        if skipped:
            files_skipped += 1
            continue
        for r, n in room_delta.items():
            room_counts[r] += n

        for h, _ in new_items:
            mined_content_hashes[(wing, h)] = source_file
        total_drawers += drawers_added
        files_mined += 1
        print(f"  + [{i:4}/{len(files)}] {filepath.name[:50]:50} +{drawers_added}")
        if limit > 0 and files_mined >= limit:
            break

    if not dry_run:
        # Compute hallways before the FTS5 validation: the latter opens a direct sqlite
        # connection to the Chroma DB, which can invalidate the live collection handle on
        # some Chroma builds and make the hallway fetch fail.
        _compute_hallways_for_wing_safe(wing, collection, total_drawers, config=palace_config)
        _validate_palace_fts5_after_mine(palace_path)

    print(f"\n{'=' * 55}")
    print("  Done.")
    print(f"  Files processed: {files_processed - files_skipped}")
    print(f"  Files skipped (already filed): {files_skipped}")
    print(f"  Drawers filed: {total_drawers}")
    if room_counts:
        print("\n  By room:")
        for room, count in sorted(room_counts.items(), key=lambda x: x[1], reverse=True):
            print(f"    {room:20} {count} files")
    print('\n  Next: mempalace search "what you\'re looking for"')
    print(f"{'=' * 55}\n")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python convo_miner.py <convo_dir> [--palace PATH] [--limit N] [--dry-run]")
        sys.exit(1)
    from .config import MempalaceConfig

    mine_convos(sys.argv[1], palace_path=MempalaceConfig().palace_path)
