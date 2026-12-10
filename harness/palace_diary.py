"""Diary drawer path — boundary-aware chunking and the diary read/write tools.

Extracted from `harness/palace.py`, which stays under its code-health line
ratchet. The chunking constants and helpers are moved verbatim; the two tool
entry points only gained the palace's path decisions as arguments (see below).
`harness.palace` re-exports all of these names, so every existing caller — and
every test that reaches for them through `harness.palace` — is unchanged.

Three things are supplied by the parent module instead of being resolved here,
because they are the PALACE's decisions and callers patch them there:

  * ``palace_path``   — ``harness.palace._palace_path()`` (MEMPALACE_PATH),
  * ``archive_root``  — ``harness.palace._archive_root()`` (PALACE_ARCHIVE_ROOT),
  * ``default_agent`` — ``harness.palace.DEFAULT_DIARY_AGENT``.

Nothing here reaches back into `harness.palace`, so the import graph stays
acyclic: ``palace`` -> ``palace_diary``.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime

from . import palace_io
from . import palace_mine_guard as mine_guard

# ONE log stream with the parent module: palace WAL/diary warnings must keep
# landing where operators (and tower/status) already look for them.
log = logging.getLogger("aedelgard.palace")

# The diary drawer shape MemPalace's `mcp_server.tool_diary_write` files: every
# entry lands in room `diary` / hall `hall_diary`, under the writing agent's
# wing, chunked, with the parent entry id repeated on each chunk so a long
# reflection can be reassembled. The harness reproduces that contract exactly;
# stock is only replaced for the chunk BOUNDARIES it guillotines.
DIARY_ROOM = "diary"
DIARY_HALL = "hall_diary"
DIARY_TYPE = "diary_entry"
DIARY_CHUNK_SIZE_DEFAULT = 800

# Boundary preference, in order: paragraph -> line -> sentence -> whitespace ->
# hard cut. A sentence ends at `[.!?]` followed by whitespace: the punctuation
# closes the sentence it belongs to, the whitespace after it is a separator and
# is dropped (never carried into the next chunk).
_DIARY_SENTENCE_END = re.compile(r"[.!?]+(?=\s)")
_DIARY_WHITESPACE = re.compile(r"\s")


def _split_diary_chunks(text: str, chunk_size: int = DIARY_CHUNK_SIZE_DEFAULT) -> list[str]:
    """Split *text* into chunks of at most *chunk_size*, on natural boundaries.

    THE GUILLOTINE THIS REPLACES: stock `tool_diary_write` slices with
    ``range(0, len(entry), chunk_size)``, so the 800th character of a
    reflection lands wherever it lands — mid-word ("...at character 800."
    becomes a continuation chunk starting "cter 800."), mid-sentence, mid-line.
    The drawer is real, the text is intact, but every chunk boundary is a scar
    that recall has to read through.

    This splits greedily, preferring (in order) a paragraph break (``\\n\\n``),
    a line break (``\\n``), a sentence end, then any whitespace, and only hard
    cuts when the text is one unbroken blob (a base64 run, a URL without
    spaces). A boundary is taken only when it is past the middle of the window
    — the same floor mempalace's own ``chunk_text`` applies — because a break
    near the start of the window shreds the entry into confetti instead of
    packing it.

    Invariants (tests/test_diary_write_chunking.py):
      * ``1 <= len(chunk) <= chunk_size`` for every chunk,
      * ``chunk == chunk.lstrip()`` (no stray leading whitespace),
      * zero non-whitespace characters dropped: the chunks carry exactly the
        tokens of the input, in order.
    """
    content = (text or "").strip()
    try:
        chunk_size = int(chunk_size)
    except (TypeError, ValueError):
        chunk_size = DIARY_CHUNK_SIZE_DEFAULT
    if chunk_size <= 0:  # a non-positive window could never advance
        chunk_size = DIARY_CHUNK_SIZE_DEFAULT
    if not content:
        return []

    chunks: list[str] = []
    start = 0
    n = len(content)
    while start < n:
        # Invariant: every chunk begins on a non-whitespace character.
        while start < n and content[start].isspace():
            start += 1
        if start >= n:
            break
        end = min(start + chunk_size, n)
        if end < n:
            floor = start + chunk_size // 2
            cut = -1
            p = content.rfind("\n\n", start, end)          # paragraph
            if p > floor:
                cut = p
            if cut < 0:
                p = content.rfind("\n", start, end)        # line
                if p > floor:
                    cut = p
            if cut < 0:
                ends = [m.end() for m in
                        _DIARY_SENTENCE_END.finditer(content, start, end)]
                if ends and ends[-1] > floor:              # sentence
                    cut = ends[-1]
            if cut < 0:
                last_ws = None
                for m in _DIARY_WHITESPACE.finditer(content, start, end):
                    last_ws = m.start()
                if last_ws is not None and last_ws > floor:  # word
                    cut = last_ws
                elif last_ws is not None and last_ws > start:
                    # Prefer an earlier word/line break over slicing an unbroken token mid-word
                    cut = last_ws
            if cut > start:
                end = cut
            # else: unbroken blob — hard cut at chunk_size (…never mid-loop).
        chunk = content[start:end].strip()
        if chunk:
            chunks.append(chunk)
        start = end
    return chunks


def _mcp_chunk_size(_mcp) -> int:
    """MemPalace's configured chunk size (bundles disagree on where it lives)."""
    try:
        size = int(getattr(_mcp._config, "chunk_size", DIARY_CHUNK_SIZE_DEFAULT))
    except (AttributeError, TypeError, ValueError):
        return DIARY_CHUNK_SIZE_DEFAULT
    return size if size > 0 else DIARY_CHUNK_SIZE_DEFAULT


def _mcp_sanitized(_mcp, attr: str, value, *args):
    """Run one of MemPalace's own sanitizers; pass *value* through if absent.

    Feature-detected, never guessed: bundle generations expose different
    sanitizer signatures, so a ``TypeError`` falls back to the one-argument
    form and a missing sanitizer leaves the value untouched.
    """
    fn = getattr(_mcp, attr, None)
    if not callable(fn):
        return value
    for call_args in (args, ()):
        try:
            return fn(value, *call_args)
        except TypeError:
            continue
        except Exception:
            return value
    return value


def _mcp_collection_error(_mcp) -> str:
    """The bundle's own 'no palace' / collection error message, if it has one."""
    probe = getattr(_mcp, "_collection_error_or_no_palace", None)
    if callable(probe):
        try:
            err = probe()
        except Exception as e:
            return f"{type(e).__name__}: {e}"
        if isinstance(err, dict) and err.get("error"):
            return str(err["error"])
        if err:
            return str(err)
    return "palace collection unavailable"


def _mine_already_running_diag(exc: BaseException):
    """Diagnosis when *exc* is MemPalace's `MineAlreadyRunning`, else None.

    The in-process write loads the palace's HNSW to embed, so a miner that
    started between the I-066 probe and this call surfaces as
    MineAlreadyRunning. That is the same wound the probe guards: defer the
    entry to the unmined queue, never lose it and never fall through to a full
    mine. Bundles without the class simply report None (the caller re-raises).
    """
    try:
        from mempalace.palace import MineAlreadyRunning as _MAR
    except Exception:
        return None
    if not (isinstance(_MAR, type) and isinstance(exc, _MAR)):
        return None
    return mine_guard.classify_failure(1, "", str(exc))


def _open_corridor() -> dict | None:
    """The open compass corridor, or None if the mind is drifting / compass fails.

    Best-effort by design: the diary is a write path, so a missing registry, a
    corrupt one, or an import that is not installed must never cost the entry.
    A corridor without a slug is not a heading — treated as drift.
    """
    try:
        from .compass import current
        c = current()
    except Exception:
        return None
    if isinstance(c, dict) and c.get("slug"):
        return c
    return None


def _stamp_single_entry_corridor(_mcp, result) -> None:
    """Stamp the open corridor onto a single-chunk entry stock already filed.

    Stock's `tool_diary_write` owns the write and returns only an entry id, so
    the corridor is added IN PLACE afterwards: read the drawer's metadata, merge
    the stamp, write it back. Every step is best-effort (a stock/mock backend
    without a readable collection, an unknown id, any error) — the entry is
    already saved and `diary_write` must still succeed. Caller holds
    ``palace_io.LOCK`` around this read-modify-write.
    """
    try:
        if not isinstance(result, dict):
            return
        eid = result.get("entry_id")
        if not eid or not hasattr(_mcp, "_get_collection"):
            return
        c = _open_corridor()
        if not c:
            return
        col = _mcp._get_collection(create=True)
        if col is None:
            return
        got = col.get(ids=[eid], include=["metadatas"]) or {}
        metas = got.get("metadatas") or []
        meta = dict(metas[0] or {}) if metas else {}
        meta["corridor"] = c["slug"]
        meta["corridor_name"] = c.get("name") or c["slug"]
        col.update(ids=[eid], metadatas=[meta])
    except Exception as e:
        log.warning(f"diary corridor stamp failed (swallowed): {e}")


def _write_diary_chunks(_mcp, entry: str, topic: str, agent_name: str,
                        chunk_size: int, default_agent: str = "agent") -> dict:
    """Batch-write an oversized diary entry as boundary-aligned chunks.

    ONE `col.add` for the whole entry, carrying MemPalace's exact diary
    metadata contract (wing / room / hall / topic / type / agent / filed_at /
    date / chunk_index / parent_entry_id / parent_drawer_id and
    ``<entry_id>_chunk_<NNNNNN>`` ids) — the same batching stock does, so the
    entry is embedded once, not once per chunk. When a compass corridor is
    open, every chunk also carries ``corridor`` / ``corridor_name``; when the
    mind is drifting, both keys are omitted.

    The entry id is content-addressed (wing, topic, date, text), so a retried
    write of the same filing targets the SAME ids: the write-ahead record and
    the eventual add agree.
    """
    entry = _mcp_sanitized(_mcp, "sanitize_content", entry) or ""
    topic = _mcp_sanitized(_mcp, "sanitize_name", topic, "topic") or "general"
    norm_agent = (_mcp_sanitized(_mcp, "sanitize_name", agent_name, "agent_name")
                  or default_agent).lower()
    wing = norm_agent if norm_agent.startswith("wing_") else f"wing_{norm_agent.replace(' ', '_')}"

    now = datetime.now()
    filed_at = now.isoformat()
    date = now.strftime("%Y-%m-%d")
    entry_id = (
        f"diary_{wing}_{now.strftime('%Y%m%d_%H%M%S%f')}_"
        f"{hashlib.sha256(entry.encode('utf-8')).hexdigest()[:12]}"
    )

    chunks = _split_diary_chunks(entry, chunk_size=chunk_size)
    if not chunks:
        return {"error": "empty entry — nothing saved."}

    base_meta = {
        "wing": wing,
        "room": DIARY_ROOM,
        "hall": DIARY_HALL,
        "topic": topic,
        "type": DIARY_TYPE,
        "agent": norm_agent,
        "filed_at": filed_at,
        "date": date,
    }
    # COMPASS: a diary filed under an open corridor belongs to that walk. The
    # same stamp `_stamp_corridor_for_batch` puts on mined drawers, so scoped
    # recall finds the reflection beside the work it reflects on.
    corridor = _open_corridor()
    if corridor:
        base_meta["corridor"] = corridor["slug"]
        base_meta["corridor_name"] = corridor.get("name") or corridor["slug"]
    if len(chunks) == 1:
        ids = [entry_id]
        metadatas = [{**base_meta, "chunk_index": 0}]
    else:
        ids = [f"{entry_id}_chunk_{idx:06d}" for idx in range(len(chunks))]
        metadatas = [
            {
                **base_meta,
                "chunk_index": idx,
                "parent_entry_id": entry_id,
                "parent_drawer_id": entry_id,
            }
            for idx in range(len(chunks))
        ]

    col = _mcp._get_collection(create=True)
    if col is None:
        return {"error": _mcp_collection_error(_mcp)}

    # WRITE-AHEAD: record the intent before the drawers commit. A WAL that
    # cannot be written must never cost the entry, and the ids are
    # content-addressed, so the record and a retry of this filing agree.
    _wal_log = getattr(_mcp, "_wal_log", None)
    if callable(_wal_log):
        try:
            _wal_log("diary_write", {"ids": ids, "wing": wing, "room": DIARY_ROOM,
                                     "topic": topic, "chunks": len(ids)})
        except Exception as e:
            log.warning(f"diary WAL record failed (swallowed): {e}")

    col.add(ids=ids, documents=chunks, metadatas=metadatas)
    return {"success": True, "entry_id": entry_id, "chunks": len(chunks)}


def diary_write(entry: str, topic: str = "general", agent_name: str = "agent", *,
                palace_path: str, archive_root, default_agent: str = "agent") -> str:
    """Write a diary entry. Each agent gets its own wing with a diary room.

    Use this to record end-of-session reflections: what happened, what was
    learned, what matters. Persistent across restarts.

    Entries that fit in one chunk go straight to MemPalace's own
    `tool_diary_write` (unchanged behaviour); an open compass corridor is then
    stamped onto the filed drawer in place, best-effort. Oversized entries are
    split on natural boundaries by `_split_diary_chunks` and written in ONE
    batched `col.add` under the same metadata contract — the stock writer's raw
    character guillotine never cuts a word in half here.
    """
    if not entry or not entry.strip():
        return "[diary write] empty entry — nothing saved."
    from .threat_scan import first_threat_message as _first_threat
    _threat_msg = _first_threat(entry, scope="all")
    if _threat_msg:
        return f"[diary write] refused: {_threat_msg}"
    lock_diag = mine_guard.probe_mine_lock(palace_path)
    if lock_diag is not None:  # I-066: never load a locked palace's HNSW to embed
        return mine_guard.defer_diary_entry(entry, topic, agent_name, lock_diag,
                                            archive_root=archive_root)
    try:
        from mempalace import mcp_server as _mcp
        chunk_size = _mcp_chunk_size(_mcp)
        if hasattr(_mcp, "_get_collection") and len(entry) > chunk_size:
            try:
                with palace_io.LOCK:
                    result = _write_diary_chunks(_mcp, entry, topic, agent_name,
                                                 chunk_size, default_agent)
            except Exception as e:
                diag = _mine_already_running_diag(e)
                if diag is None:
                    raise
                return mine_guard.defer_diary_entry(entry, topic, agent_name, diag,
                                                    archive_root=archive_root)
        else:
            _dw = _mcp.tool_diary_write
            with palace_io.LOCK:
                result = _dw(agent_name=agent_name, entry=entry, topic=topic)
                _stamp_single_entry_corridor(_mcp, result)
    except Exception as e:
        return f"[diary write] {type(e).__name__}: {e}"
    if isinstance(result, dict) and result.get("error"):
        return f"[diary write] {result['error']}"
    return f"Diary entry saved to wing `{agent_name}`, topic `{topic}`."


def diary_read(last_n: int = 10, agent_name: str = "agent") -> str:
    """Read the most recent N diary entries for an agent."""
    try:
        from mempalace.mcp_server import tool_diary_read as _dr
        with palace_io.LOCK:
            result = _dr(agent_name=agent_name, last_n=max(1, min(int(last_n), 50)))
    except Exception as e:
        return f"[diary read] {type(e).__name__}: {e}"

    if isinstance(result, dict) and result.get("error"):
        return f"[diary read] {result['error']}"

    entries = (result or {}).get("entries") or (result or {}).get("diary_entries") or []
    if not entries:
        return f"No diary entries yet for agent `{agent_name}`."

    lines = [f"**Diary — `{agent_name}` (last {len(entries)})**", ""]
    for e in entries:
        ts = e.get("timestamp") or e.get("filed_at") or "?"
        tp = e.get("topic", "?")
        txt = (e.get("entry") or e.get("content") or "").strip()
        lines.append(f"### {ts}  _(topic: {tp})_")
        lines.append(txt)
        lines.append("")
    return "\n".join(lines).rstrip()
