"""Curated Wake-Up L1 — a fast, read-only snapshot of the NEWEST palace drawers.

THE GHOST (2026-12). `mempalace wake-up` composes L0 from ``identity.txt`` and
L1 from the OLDEST 2,000 rows of the palace. On a body whose palace has grown
past a hundred thousand drawers, the wake-up block therefore described the
first day of the mind forever while the freshest work stayed invisible — and
the L0 stub ("No identity configured") rode into every prompt. Worse, the
answer is one indexed SQL read, yet MemoryStack loads chromadb and the
embedding model to produce it (a multi-second, GIL-holding stall per refresh).

So the wake-up cache is generated here instead:

  * ONE read-only ``sqlite3`` connection to ``<palace>/chroma.sqlite3``
    (``?mode=ro``, 5 s busy timeout, closed in ``finally``);
  * the NEWEST ``scan_limit`` embeddings of collection ``mempalace_drawers``
    (``ORDER BY e.id DESC`` — recency is the whole point);
  * hygiene: registry rooms, closet pointers, retired/superseded/historical/
    stale drawers, empty documents, pill-only drawers and non-matching wings
    are dropped, pill lines are cut from snippets, and duplicate
    ``source_file`` chunks and repeated texts collapse to their newest one;
  * one compact ``## L1 — RECENT PALACE`` block of ``- [room] snippet`` lines,
    capped at ``max_chars``.

No L0 (identity.txt is not a memory), no chromadb, no embedding model. When the
palace is absent, empty or unreadable the function returns ``""`` and the
caller keeps its own fallback path — a wake-up must never raise.

Every sqlite3 read runs under ``palace_io.LOCK`` (see ``harness/palace_io.py``):
a plain sqlite reader that skips the lock can deadlock against Chroma in
another thread of this process, and a wake-up is invoked on every prompt build.

Importable both as ``harness.palace_wakeup`` and as a bare module
(``python harness/palace_worker.py`` puts ``harness/`` on ``sys.path``).
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

try:  # package import: harness.palace_wakeup
    from . import palace_io, pills
except ImportError:  # run as a bare module (harness/ on sys.path)
    import palace_io  # type: ignore[no-redef]
    import pills  # type: ignore[no-redef]

log = logging.getLogger("aedelgard.palace.wakeup")

COLLECTION = "mempalace_drawers"
REGISTRY_ROOMS = ("_registry", "registry")
RETIRED_STATUSES = ("superseded", "historical", "stale", "retired")
# mempalace_closets summaries end in a pointer at the drawers they summarise:
# a pointer is an index entry, not a memory.
CLOSET_POINTERS = ("|→drawer_", "|->drawer_")
FRONTMATTER_TITLE = "# Agent-filed drawer"
L1_HEADER = "## L1 — RECENT PALACE"
SNIPPET_CHARS = 220
# Two drawers whose flattened, lower-cased text opens the same way are one
# memory filed twice (the same diary entry under two rooms): show it once.
DEDUP_PREFIX_CHARS = 120
# Drawers the mind filed on purpose (palace_add_drawer, the diary). L1 is built
# from these; auto-mined conversation chunks fill in only when none are in view.
DELIBERATE_AGENTS = ("agent-add",)
DELIBERATE_TYPES = ("diary_entry",)
# Mined text that is plumbing, not memory: tool results and the boot herald.
_PLUMBING = ("### tool_result", "## tool_result", "tool_result (id=")
_HERALD = " is awake — Mind "

_NEWEST_SQL = """
    SELECT e.id, e.embedding_id
      FROM embeddings e
      JOIN segments s ON s.id = e.segment_id
      JOIN collections c ON c.id = s.collection
     WHERE c.name = ?
     ORDER BY e.id DESC
     LIMIT ?
"""

_META_SQL = "SELECT id, key, string_value FROM embedding_metadata WHERE id IN ({})"


def _strip_frontmatter(text: str) -> str:
    """Drop an agent-filed drawer's header block (title .. closing ``---``).

    Those drawers are written as ``# Agent-filed drawer`` + ``- filed:`` /
    ``- wing:`` / ``- origin:`` + a ``---`` rule. The header is filing plumbing;
    only what follows the rule is memory.
    """
    body = text.lstrip()
    if not body.startswith(FRONTMATTER_TITLE):
        return body
    lines = body.splitlines()
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "\n".join(lines[index + 1:]).strip()
    return ""  # a header with no closing rule carries no memory


def _status(meta: dict) -> str:
    """Lifecycle stamp of a drawer (extension key first, then the legacy one)."""
    raw = meta.get("lifecycle_status") or meta.get("status") or ""
    return str(raw).strip().lower()


def _snippet(text: str, limit: int = SNIPPET_CHARS) -> str:
    """One flat line, capped — a wake-up line is a signpost, not a document."""
    flat = " ".join(text.split())
    if len(flat) > limit:
        return flat[:limit].rstrip() + "…"
    return flat


@palace_io.locked
def _newest_drawers(db_path: Path, scan_limit: int) -> list[dict]:
    """The newest *scan_limit* drawers of the drawers collection, newest first.

    Two indexed reads (embeddings page, then one batched metadata read — never
    N+1), on a read-only connection that is closed in ``finally``.
    """
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    want = max(1, min(int(scan_limit), 900))  # under SQLITE_MAX_VARIABLE_NUMBER
    db = None
    try:
        db = sqlite3.connect(uri, uri=True, timeout=5.0)
        rows = db.execute(_NEWEST_SQL, (COLLECTION, want)).fetchall()
        if not rows:
            return []
        marks = ",".join("?" * len(rows))
        metas = db.execute(_META_SQL.format(marks), [row[0] for row in rows]).fetchall()
    finally:
        if db is not None:
            db.close()
    by_id: dict = {}
    for eid, key, value in metas:
        by_id.setdefault(eid, {})[key] = value
    return [
        {"id": eid, "embedding_id": embedding_id, "meta": by_id.get(eid, {})}
        for eid, embedding_id in rows
    ]


def _curated_line(drawer: dict, wing: str | None, seen_sources: set,
                  seen_texts: set | None = None) -> str | None:
    """One ``- [room] snippet`` line for *drawer*, or None if it is noise.

    Order matters: cheap exclusions first, then the ``source_file`` and text
    dedups (which must only be recorded for a drawer we would actually show).
    A pill line (``[[options: …]]``) is a set of buttons, not a memory: it is
    cut from the snippet, and a drawer that held nothing else is dropped.
    """
    meta = drawer.get("meta") or {}
    doc = str(meta.get("chroma:document") or "").strip()
    room = str(meta.get("room") or "general").strip()
    if not doc or room in REGISTRY_ROOMS:
        return None
    if wing and str(meta.get("wing") or "") != wing:
        return None
    if _status(meta) in RETIRED_STATUSES:
        return None
    if any(pointer in doc for pointer in CLOSET_POINTERS):
        return None
    body = _snippet(pills.split(_strip_frontmatter(doc))[0])
    if not body:
        return None
    key = body.lower()[:DEDUP_PREFIX_CHARS]
    if seen_texts is not None and key in seen_texts:
        return None  # the same text already rode under another room
    source = str(meta.get("source_file") or "").strip()
    if source:
        if source in seen_sources:
            return None  # a file's newest chunk already spoke for it
        seen_sources.add(source)
    if seen_texts is not None:
        seen_texts.add(key)
    return f"- [{room}] {body}"


def _deliberate(drawer: dict) -> bool:
    """True for a drawer the mind filed on purpose, not one mined from a transcript."""
    meta = drawer.get("meta") or {}
    doc = str(meta.get("chroma:document") or "").lstrip()
    return (str(meta.get("agent") or "") in DELIBERATE_AGENTS
            or str(meta.get("type") or "") in DELIBERATE_TYPES
            or doc.startswith(FRONTMATTER_TITLE))


def _fragment(drawer: dict) -> bool:
    """A mined chunk that is plumbing or starts mid-sentence: never a wake-up line."""
    text = _strip_frontmatter(str((drawer.get("meta") or {}).get("chroma:document") or "")).lstrip()
    if not text or any(p in text[:80] for p in _PLUMBING) or _HERALD in text[:120]:
        return True
    first = text[0]
    return first.islower() or first.isdigit() or first in ".,;:)]}-–—…*"


def _render(drawers: list[dict], wing: str | None, max_chars: int,
            max_items: int) -> str:
    """Compose the L1 block under both caps; '' when nothing live survives.

    Built from deliberate drawers. Only when none is in view do mined chunks
    stand in, and then never a tool result, a boot banner or a mid-sentence cut.
    """
    return (_render_from([d for d in drawers if _deliberate(d)], wing, max_chars, max_items)
            or _render_from([d for d in drawers if not _fragment(d)], wing, max_chars, max_items))


def _render_from(drawers: list[dict], wing: str | None, max_chars: int,
                 max_items: int) -> str:
    lines: list[str] = []
    used = len(L1_HEADER)
    seen_sources: set = set()
    seen_texts: set = set()
    for drawer in drawers:
        if len(lines) >= max_items:
            break
        line = _curated_line(drawer, wing, seen_sources, seen_texts)
        if line is None:
            continue
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    if not lines:
        return ""
    return "\n".join([L1_HEADER, *lines])


@palace_io.locked
def build_curated_l1(palace_path, *, wing: str | None = None, max_chars: int = 1600,
                     max_items: int = 10, scan_limit: int = 400) -> str:
    """Curated ``## L1 — RECENT PALACE`` block for *palace_path*.

    Fast, read-only and non-throwing: the newest *scan_limit* drawers are read
    straight out of ``chroma.sqlite3``, filtered for noise, deduplicated by
    ``source_file`` and rendered as at most *max_items* lines within
    *max_chars*. Returns ``""`` when there is no palace, no sqlite database or
    nothing live to show, so callers can fall back to their own source.
    """
    db_path = Path(palace_path) / "chroma.sqlite3"
    if not db_path.is_file():
        return ""
    try:
        drawers = _newest_drawers(db_path, scan_limit)
        return _render(drawers, wing, max_chars, max_items)
    except Exception as e:  # a wake-up must never raise
        log.warning(f"curated L1 unavailable for {palace_path}: "
                    f"{type(e).__name__}: {e}")
        return ""
