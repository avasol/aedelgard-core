"""THE EXACT WORD (docs/SPEC_convoy8.md, J1).

The palace finds by meaning. The journal holds every word verbatim. This
module builds a derived SQLite FTS5 index over `memory/journal/*.jsonl` so an
exact word or phrase can be found in a breath, and falls back to a linear
scan whenever FTS5 (or the store) is unavailable.

The store is body-local and derived, like the spill store: it lives under
`<data_root>/local/`, never rides in the mind zip, and deleting it loses
nothing — the next sync rebuilds it.

Nothing here ever raises: `search` is total. A hostile query is a query, not
a syntax error — user text is never handed to FTS5 raw.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

_SCHEMA_ITEMS = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS items USING fts5("
    "text, id UNINDEXED, ts UNINDEXED, channel UNINDEXED, role UNINDEXED, "
    "file UNINDEXED)"
)
_SCHEMA_FILES = (
    "CREATE TABLE IF NOT EXISTS _files (file TEXT PRIMARY KEY, offset INTEGER)"
)
_DEFAULT_LIMIT = 20
_MAX_LIMIT = 100
_SNIPPET = 300
_DEMOTED_SCAN_MIN = 100

# Automated scheduler/heartbeat sources kept searchable when they are the only
# match or explicitly requested via channel=..., but DEMOTED below interactive
# sessions in unfiltered search to prevent "recall blindness" (adapted from
# NousResearch/hermes-agent tools/session_search_tool.py, MIT License).
DEMOTED_CHANNELS = frozenset({
    "heartbeat", "wake", "morning", "goodnight", "reflection",
    "dream", "dreams", "cron", "scheduler",
})
AUTOMATED_TEXT_PREFIXES = (
    "💓 **Heartbeat**",
    "🌅 **Morning**",
    "🌙 **Goodnight**",
    "🪞 **Reflection**",
    "🧝‍♀️ **Cycled**",
    "[SYSTEM:HEARTBEAT",
    "[SYSTEM:WAKE",
    "[SYSTEM:REFLECTION",
    "[SYSTEM:MORNING",
    "[SYSTEM:GOODNIGHT",
)


def is_automated_entry(channel: str | None, text: str | None = None) -> bool:
    """Return True if a journal entry originated from an automated scheduler tick
    or is a scheduler echo banner on the tower surface."""
    ch = (channel or "").strip().lower()
    if ch in DEMOTED_CHANNELS:
        return True
    if text:
        stripped = text.lstrip()
        if any(stripped.startswith(prefix) for prefix in AUTOMATED_TEXT_PREFIXES):
            return True
    return False


def _db_path(data_root) -> Path:
    """The store's path: `<data_root>/local/journal_fts.sqlite3`."""
    return Path(data_root) / "local" / "journal_fts.sqlite3"


def _journal_dir(data_root) -> Path:
    return Path(data_root) / "memory" / "journal"


def _open_store(data_root) -> sqlite3.Connection:
    """Open (creating if needed) the store, private on POSIX. Raises on error."""
    p = _db_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=5)
    conn.execute(_SCHEMA_ITEMS)
    conn.execute(_SCHEMA_FILES)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return conn


# ── what is indexed ──────────────────────────────────────────────────────

def _blocks_text(value) -> str | None:
    """If `value` is a block list, the text of its text blocks; else None."""
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped.startswith("["):
            return None
        try:
            value = json.loads(value)
        except Exception:
            return None
    if not isinstance(value, list):
        return None
    texts = []
    for block in value:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            texts.append(block["text"])
    return "\n".join(texts)


def _content_text(content) -> str:
    """The indexable text of one item's content. Blocks reduce to their text;
    image blocks and base64 never enter the index."""
    blocks = _blocks_text(content)
    if blocks is not None:
        return blocks
    if isinstance(content, str):
        return content
    return str(content)


# ── sync ─────────────────────────────────────────────────────────────────

def sync(data_root) -> int:
    """Incrementally index new complete lines. Returns items added. Raises only
    on store failure (the caller's `search` catches that and falls back)."""
    conn = _open_store(data_root)
    added = 0
    try:
        for path in sorted(_journal_dir(data_root).glob("*.jsonl")):
            name = path.name
            try:
                size = path.stat().st_size
            except OSError:
                continue
            row = conn.execute(
                "SELECT offset FROM _files WHERE file = ?", (name,)
            ).fetchone()
            offset = int(row[0]) if row else 0
            if size < offset:
                conn.execute("DELETE FROM items WHERE file = ?", (name,))
                offset = 0
            if size <= offset:
                continue
            try:
                data = path.read_bytes()[offset:size]
            except OSError:
                continue
            cut = data.rfind(b"\n")
            if cut < 0:
                continue  # no complete line yet
            chunk = data[: cut + 1]
            for line in chunk.decode("utf-8", "replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if not isinstance(item, dict):
                    continue
                conn.execute(
                    "INSERT INTO items (text, id, ts, channel, role, file) "
                    "VALUES (?,?,?,?,?,?)",
                    (
                        _content_text(item.get("content", "")),
                        str(item.get("id", "")),
                        str(item.get("ts", "")),
                        str(item.get("channel", "")),
                        str(item.get("role", "")),
                        name,
                    ),
                )
                added += 1
            conn.execute(
                "INSERT INTO _files (file, offset) VALUES (?, ?) "
                "ON CONFLICT(file) DO UPDATE SET offset = excluded.offset",
                (name, offset + len(chunk)),
            )
        conn.commit()
    finally:
        conn.close()
    return added


# ── query building ───────────────────────────────────────────────────────

def _tokens(query: str):
    """(tokens, phrase). A query wrapped in double quotes is one exact phrase;
    otherwise each whitespace word is its own token."""
    q = query.strip()
    if len(q) >= 2 and q.startswith('"') and q.endswith('"'):
        inner = q[1:-1].strip()
        return ([inner] if inner else []), True
    words = q.split()
    return words, False


def _quote(word: str) -> str:
    return '"' + word.replace('"', '""') + '"'


def _match_expr(tokens, phrase: bool) -> str:
    if phrase:
        return _quote(tokens[0])
    return " ".join(_quote(w) for w in tokens)


def _snippet(text: str, tokens) -> str:
    low = text.lower()
    best = -1
    for tok in tokens:
        pos = low.find(tok.lower())
        if pos != -1 and (best == -1 or pos < best):
            best = pos
    if best < 0:
        return text[:_SNIPPET]
    start = max(0, best - 100)
    return text[start:start + _SNIPPET]


def _clamp_limit(limit) -> int:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        return _DEFAULT_LIMIT
    if n < 1:
        return 1
    if n > _MAX_LIMIT:
        return _MAX_LIMIT
    return n


def _hits_from_rows(rows, tokens) -> list:
    out = []
    for r in rows:
        out.append({
            "id": r[0],
            "ts": r[1],
            "channel": r[2],
            "role": r[3],
            "snippet": _snippet(r[4] or "", tokens),
        })
    return out


def _fts_search(data_root, tokens, phrase, *, channel, role, since, until,
                limit) -> list:
    conn = sqlite3.connect(str(_db_path(data_root)), timeout=5)
    try:
        sql = "SELECT id, ts, channel, role, text FROM items WHERE items MATCH ?"
        params = [_match_expr(tokens, phrase)]
        if channel is not None:
            sql += " AND channel = ?"
            params.append(str(channel))
        if role is not None:
            sql += " AND role = ?"
            params.append(str(role))
        if since is not None:
            s = str(since)
            sql += " AND substr(ts, 1, ?) >= ?"
            params.extend([len(s), s])
        if until is not None:
            u = str(until)
            sql += " AND substr(ts, 1, ?) <= ?"
            params.extend([len(u), u])
        sql += " ORDER BY ts DESC LIMIT ?"
        scan_limit = max(limit * 5, _DEMOTED_SCAN_MIN) if channel is None else limit
        params.append(scan_limit)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    if channel is None and rows:
        interactive = [r for r in rows if not is_automated_entry(r[2], r[4])]
        automated = [r for r in rows if is_automated_entry(r[2], r[4])]
        rows = (interactive + automated)[:limit]
    return _hits_from_rows(rows, tokens)


# ── fallback ─────────────────────────────────────────────────────────────

def _fallback(data_root, tokens, phrase, *, channel, role, since, until,
              limit) -> list:
    needle = tokens[0] if phrase else None
    hits = []
    for path in sorted(_journal_dir(data_root).glob("*.jsonl")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except Exception:
                continue
            if not isinstance(item, dict):
                continue
            if channel is not None and str(item.get("channel", "")) != str(channel):
                continue
            if role is not None and str(item.get("role", "")) != str(role):
                continue
            ts = str(item.get("ts", ""))
            if since is not None and ts[:len(str(since))] < str(since):
                continue
            if until is not None and ts[:len(str(until))] > str(until):
                continue
            body = _content_text(item.get("content", ""))
            low = body.lower()
            if phrase:
                ok = needle.lower() in low
            else:
                ok = all(tok.lower() in low for tok in tokens)
            if not ok:
                continue
            ch_str = str(item.get("channel", ""))
            hits.append({
                "id": str(item.get("id", "")),
                "ts": ts,
                "channel": ch_str,
                "role": str(item.get("role", "")),
                "snippet": _snippet(body, tokens),
                "_auto": is_automated_entry(ch_str, body) if channel is None else False,
            })
    hits.sort(key=lambda h: (not h.get("_auto", False), h["ts"]), reverse=True)
    for h in hits:
        h.pop("_auto", None)
    return hits[:limit]


# ── search ───────────────────────────────────────────────────────────────

def search(data_root, query, *, channel=None, role=None, since=None,
           until=None, limit=20) -> list:
    """Find exact words/phrases in the verbatim journal. Never raises."""
    try:
        if not isinstance(query, str) or not query.strip():
            return []
        tokens, phrase = _tokens(query)
        if not tokens:
            return []
        lim = _clamp_limit(limit)
        try:
            sync(data_root)
            return _fts_search(data_root, tokens, phrase, channel=channel,
                               role=role, since=since, until=until, limit=lim)
        except Exception:
            return _fallback(data_root, tokens, phrase, channel=channel,
                             role=role, since=since, until=until, limit=lim)
    except Exception:
        return []
