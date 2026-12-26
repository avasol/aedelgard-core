"""MemPalace integration — semantic search + verbatim archival.

Thin wrapper around `mempalace.searcher.search_memories`. The palace itself
lives at `MEMPALACE_PATH` (default `~/.mempalace/palace`). Seeded out-of-band
via `mempalace mine` — run that once against your `config/` and `memory/`
directories after install.

Imports of `mempalace` are deferred until first call so cold harness startup
does not pay ChromaDB + onnxruntime load cost when no palace tool is invoked.

Archival helpers (`archive_conversation`, `mine_batch_dir`) are used by
the compaction hook and by `/new` to preserve verbatim content before it
would otherwise be lost. Both are fire-and-forget from callers; failures
log a warning but never propagate.

Environment overrides:
    MEMPALACE_PATH           Palace directory (default ~/.mempalace/palace).
                             Read by the mempalace library itself.
    PALACE_ARCHIVE_ROOT      Where conversation/tool_result archives land.
                             Default ~/.mempalace/archive.
    PALACE_WAKE_UP_FILE      Cached wake-up snapshot path. Default is scoped to
                             this body: <MEMPALACE_PATH parent>/wake_up.md, else
                             ~/.mempalace/wake_up.md.
    PALACE_WAKE_UP_INJECT    Set to "0" to disable wake-up injection into
                             the dynamic system prompt block.
"""

import asyncio
import json
import logging
import random
import re
import os
import sys
from datetime import datetime
from pathlib import Path

log = logging.getLogger("aedelgard.palace")

DEFAULT_PALACE_PATH = str(Path.home() / ".mempalace" / "palace")
DEFAULT_ARCHIVE_ROOT = str(Path.home() / ".mempalace" / "archive")
DEFAULT_WAKE_UP_FILE = str(Path.home() / ".mempalace" / "wake_up.md")
DEFAULT_WING = "agent"
from . import palace_mine_guard as mine_guard
from . import kg_single, palace_provenance
from .crier import current_mind_version as _current_mind_version
from .palace_hnsw_guard import install_hnsw_quarantine_guard, restore_falsely_quarantined_hnsw, find_unindexed_hnsw_orphans, heal_unindexed_hnsw_orphans, query_collection_with_orphan_heal, flush_palace_hnsw_if_needed
install_hnsw_quarantine_guard()
from . import palace_io
from .palace_lifecycle import annotate as _annotate_lifecycle, lifecycle_from_meta, lifecycle_note
from . import palace_wakeup
from . import palace_map  # read-only SQLite views (/palace) + the fast taxonomy count
palace_io.install_chroma_lock()

# The diary drawer path — boundary-aware chunking, the batched oversized write
# and the diary tools — lives in harness/palace_diary.py. Its names (the private
# chunking helpers included) are re-exported here: callers and tests reach for
# them through harness.palace, and the body ships that surface.
from . import palace_diary
from .palace_stdio import _lf, _run_mempalace  # noqa: F401  (re-exported pipe helpers)
# The scoped (hall/corridor) direct-chroma search lives in harness/palace_scoped.py
# — extracted so this file and search() stay under the code-health ceilings. The
# names are bound HERE as well as the module, so both `palace.scoped_vector_search`
# and `palace.palace_scoped.scoped_vector_search` are patchable by callers/tests.
from . import palace_scoped
from .palace_scoped import ScopedUnavailable, scoped_vector_search  # noqa: F401
from .palace_diary import (  # noqa: F401  (re-exported surface, not used here)
    DIARY_CHUNK_SIZE_DEFAULT, DIARY_HALL, DIARY_ROOM, DIARY_TYPE,
    _DIARY_SENTENCE_END, _DIARY_WHITESPACE,
    _mcp_chunk_size, _mcp_collection_error, _mcp_sanitized,
    _mine_already_running_diag, _split_diary_chunks, _write_diary_chunks,
)

# Last mine diagnosis (palace_mine_guard.MineDiagnosis) — for cause-bearing reports.
LAST_MINE_DIAGNOSIS = None

# Cause-bearing report for the fast in-process filing path (palace_add_drawer).
# The wound of 2026-11-02: a TypeError raised by a kwarg mismatch with the
# bundled mempalace was swallowed at DEBUG and EVERY filing fell through to a
# full mine. Silent felt fine for a day; a counter makes it reportable.
LAST_FAST_DRAW_ERROR: str | None = None
FAST_DRAW_FAILURES = 0

# Budget for one full `mempalace mine`.
#
# MEASURED on this body (2026-11-02), live palace copy (~116k drawers, 794 MB
# sqlite, 187 MB HNSW), frozen interpreter: one 6 KB drawer 118.5-165.0 s; a
# 206-file daily_logs batch 184.7 s; a 364 KB batch 274.9 s (worst legitimate
# case). The mine is O(CORPUS), not O(batch): the post-mine passes (hallway
# recomputation, full `PRAGMA quick_check`) run AFTER the drawer has committed,
# whatever the batch size — the old 90 s budget killed successful mines. 600 s is
# ~2.2x that worst case and cannot leak a process (the guard reaps a timed-out
# mine, kill + wait, before re-raising); input is bounded upstream by
# mine_guard.preflight, so a larger budget only lets a bounded mine finish. A
# full-mine speed-up is a SEPARATE cut: those passes are the frozen bundle's own.
def _env_int(name: str, default: int) -> int:
    """Guarded int over os.environ.

    A malformed numeric env var must never take the palace (or boot) down with
    it: the guard is the body's standing rule for env parsing
    (tests/test_boot_safe_env_and_kin_parity.py enforces it across harness/).
    """
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        log.warning("bad numeric env %s=%r — using default %r",
                    name, os.environ.get(name), default)
        return default


MINE_TIMEOUT_SEC = _env_int("PALACE_MINE_TIMEOUT_SEC", 600)
WAKE_UP_TIMEOUT_SEC = 30

# Resolve mempalace CLI from running Python's venv; frozen builds run CLI in-process via palace_worker.py.
def _resolve_mempalace_bin() -> str | None:
    """Path to runnable `mempalace` console-script, or None for in-process (frozen app/absent script)."""
    import shutil
    # Frozen build (PyInstaller / py2app): no sibling console-script exists.
    if getattr(sys, "frozen", False):
        return None
    cand = Path(sys.executable).parent / "mempalace"
    if cand.exists():
        return str(cand)
    cand_exe = Path(sys.executable).parent / "mempalace.exe"  # Windows venv
    if cand_exe.exists():
        return str(cand_exe)
    on_path = shutil.which("mempalace")
    if on_path:
        return on_path
    return None  # fall back to in-process


MEMPALACE_BIN = _resolve_mempalace_bin()


def _mempalace_worker_command() -> list[str]:
    """argv prefix that launches the palace worker as a SEPARATE OS process.

    The worker is ``harness/palace_worker.py``; it reads a JSON request on stdin
    and runs exactly one command before exiting. On the frozen body there is no
    sibling ``python``, so the worker is run through the Shell's existing
    ``--run-mcp <mind_root> <server>`` script mode (the mind root must be a
    directory and the worker a file). In source/dev mode the running interpreter
    runs the worker directly.
    """
    worker = str(Path(__file__).resolve().parent / "palace_worker.py")
    if getattr(sys, "frozen", False):
        mind_root = str(Path(__file__).resolve().parents[1])
        return [sys.executable, "--run-mcp", mind_root, worker]
    return [sys.executable, worker]


def _reap_process_sync(proc) -> None:
    """Kill *proc* and wait on it so it cannot survive as an orphan.

    Synchronous on purpose: this runs on the timeout/cancellation path, where
    awaiting again is unsafe (the task may already be cancelled, and an await
    inside a cancelled task is itself a hazard). Kill+wait on a direct child is
    bounded and instant, and an op that outlives its timeout would otherwise keep
    mempalace's exclusive palace lock, failing every later mine. Never raises.
    """
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass
    try:
        proc.wait()
    except Exception:
        pass

async def _run_mempalace_direct(
    args: list[str], timeout: int
) -> tuple[int, str, str] | None:
    """Translate a mempalace CLI args list into a direct Python API call."""
    if not args:
        return None

    cmd = args[0]

    # ── wake-up ──────────────────────────────────────────────────
    if cmd == "wake-up":
        wing = None
        i = 1
        while i < len(args):
            if args[i] == "--wing" and i + 1 < len(args):
                wing = args[i + 1]; i += 2
            else:
                i += 1

        palace = _palace_path()
        curated = Path(palace) / "chroma.sqlite3"

        @palace_io.locked
        def _do_wakeup() -> str:
            if curated.is_file():
                # Fast read-only curated L1: no MemoryStack, no oldest-2000 L0.
                return palace_wakeup.build_curated_l1(palace, wing=wing)
            from mempalace.layers import MemoryStack
            return MemoryStack(palace_path=palace).wake_up(wing=wing)

        text = await asyncio.wait_for(palace_io.to_thread(_do_wakeup), timeout=timeout)
        return (0, text, "")

    # ── mine ─────────────────────────────────────────────────────
    if cmd == "mine":
        if len(args) < 2:
            return None  # need project_dir
        project_dir = args[1]
        wing_override = None
        agent = "mempalace"
        mode = None
        extract = None
        i = 2
        while i < len(args):
            if args[i] == "--wing" and i + 1 < len(args):
                wing_override = args[i + 1]; i += 2
            elif args[i] == "--agent" and i + 1 < len(args):
                agent = args[i + 1]; i += 2
            elif args[i] == "--mode" and i + 1 < len(args):
                mode = args[i + 1]; i += 2
            elif args[i] == "--extract" and i + 1 < len(args):
                extract = args[i + 1]; i += 2
            else:
                i += 1

        def _do_mine() -> tuple[int, str]:
            import io, contextlib
            out_buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(out_buf):
                    if mode == "convos":
                        from mempalace.convo_miner import mine_convos as _mc
                        _mc(
                            convo_dir=project_dir,
                            palace_path=_palace_path(),
                            wing=wing_override,
                            agent=agent,
                            extract_mode=extract or "exchange",
                        )
                    else:
                        from mempalace.miner import mine as _mine
                        _mine(
                            project_dir=project_dir,
                            palace_path=_palace_path(),
                            wing_override=wing_override,
                            agent=agent,
                        )
                return (0, out_buf.getvalue())
            except Exception as e:
                return (1, f"{type(e).__name__}: {e}")

        rc, out = await asyncio.wait_for(palace_io.to_thread(_do_mine), timeout=timeout)
        return (rc, out, "")

    return None  # unrecognised command — caller falls through


def _palace_path() -> str:
    return os.environ.get("MEMPALACE_PATH", DEFAULT_PALACE_PATH)


def _kg_path() -> str | None:
    """SQLite path for the knowledge graph.

    mempalace's KnowledgeGraph defaults to ~/.mempalace/knowledge_graph.sqlite3
    and honours NO env var, so on the native body (where MEMPALACE_PATH is
    redirected to the per-OS user data dir) the KG would otherwise land in the
    user's HOME — split from the drawers and outside the mind that gets backed
    up / relocated. We co-locate the KG sqlite BESIDE the palace dir so the
    whole mind lives in one place. Returns None to accept mempalace's own
    default when MEMPALACE_PATH is unset (preserves prior behaviour on the
    always-on host).
    """
    mp = os.environ.get("MEMPALACE_PATH")
    if not mp:
        return None
    # MEMPALACE_PATH points at <data>/palace; put the KG next to it as a sibling.
    return str(Path(mp).parent / "knowledge_graph.sqlite3")


def _archive_root() -> Path:
    return Path(os.environ.get("PALACE_ARCHIVE_ROOT", DEFAULT_ARCHIVE_ROOT))


# ─── Journal federation (v0.21.0 THE UNBROKEN THREAD) ─────────────
# Recall must never go blind between a trim and a mine. The agent registers
# its ConversationJournal at boot; palace search falls back to a lexical
# scan of recent verbatim day-files whenever the vector index misses or
# scores loose. "Awaiting a mine" becomes an impossible sentence.

_JOURNAL = None


def register_journal(journal) -> None:
    """Register the ConversationJournal so search() can federate over it."""
    global _JOURNAL
    _JOURNAL = journal


# Trivial-prompt classifier (adapted from NousResearch/hermes-agent
# agent/memory_provider.py, MIT License). Anchored and followed only by
# punctuation/whitespace so "k8s"/"note" do NOT match while "yes"/"thanks!" do.
import re as _trivial_re

TRIVIAL_PROMPT_RE = _trivial_re.compile(
    r"^(yes|no|ok|okay|sure|thanks|thank you|y|n|yep|nope|yeah|nah|"
    r"hi|hey|hello|yo|sup|"
    r"continue|go ahead|do it|proceed|got it|cool|nice|great|done|next|lgtm|k)"
    r"[\s!?.:;,\"'~\u2018\u2019\u201c\u201d\u2014\u2013\u2026()\[\]{}<>*&^%$#@!+=`\u00a0]*$",
    _trivial_re.IGNORECASE,
)


def is_trivial_prompt(text: str | None) -> bool:
    """Return True for empty input, slash commands, and bare acknowledgements
    so recall paths can skip low-signal one-word prompts."""
    stripped = (text or "").strip()
    if not stripped or stripped.startswith("/"):
        return True
    return bool(TRIVIAL_PROMPT_RE.match(stripped))


def _journal_fallback(query: str, days: int = 3, k: int = 3,
                      min_score: int = 1, max_chars: int = 400,
                      corridor: str | None = None) -> str:
    """Lexical scan of recent journal day-files for un-mined verbatim matches.

    Scores items by distinct query-term overlap; excludes items younger than
    5 minutes so a search never echoes the very question being asked. Returns
    a markdown section, or "" when there is nothing worth adding. Never raises.

    THE STAMPED THREAD (v0.21.2): journal entries carry a write-time
    `corridor` stamp. When a corridor-scoped search federates here, entries
    from that corridor outrank generic matches (score bonus), and each shown
    line names its corridor — "unmined, but from THIS corridor."
    """
    if _JOURNAL is None:
        return ""
    try:
        import re as _re
        from datetime import date as _date, timedelta as _td
        from datetime import datetime as _dt, timezone as _tz
        terms = set(_re.findall(r"[a-zA-Z0-9]{3,}", query.lower()))
        if not terms:
            return ""
        _corridor_slug = None
        if corridor:
            from .compass import slug as _to_slug
            _corridor_slug = _to_slug(corridor)
        cutoff = _dt.now(_tz.utc).timestamp() - 300
        scored = []
        today = _date.today()
        for d in range(days):
            day = (today - _td(days=d)).isoformat()
            for item in _JOURNAL.read_day(day):
                if item.get("role") not in ("user", "assistant"):
                    continue
                content = item.get("content") or ""
                low = content.lower()
                score = sum(1 for t in terms if t in low)
                if score < min_score:
                    continue
                if corridor and item.get("corridor") == _corridor_slug:
                    score += 100  # corridor kin outrank any generic match
                ts = item.get("ts", "")
                try:
                    if _dt.fromisoformat(ts).timestamp() > cutoff:
                        continue
                except Exception:
                    pass
                from .journal_index import is_automated_entry as _is_auto
                is_interactive = 0 if _is_auto(item.get("channel"), content) else 1
                scored.append((is_interactive, score, ts, item))
        if not scored:
            return ""
        scored.sort(key=lambda s: (s[0], s[1], s[2]), reverse=True)
        lines = ["### Unmined journal (verbatim, lexical match — not yet vector-indexed)"]
        for _is_inter, score, ts, item in scored[:k]:
            item_content = (item.get("content") or "").strip().replace("\n", " ")
            if contains_binary_run(item_content):
                item_content = sanitize_binary_payloads(item_content)
            if len(item_content) > max_chars:
                item_content = item_content[:max_chars] + "…"
            tag = f" 🧭{item['corridor']}" if item.get("corridor") else ""
            lines.append(
                f"- `{ts[:16]}` [{item.get('channel', '?')}/"
                f"{item.get('role', '?')}{tag}] {item_content}")
        return "\n".join(lines)
    except Exception as e:
        log.debug(f"journal fallback failed: {e}")
        return ""


def plan_archive_dir(channel_id: str) -> Path:
    """Pre-compute the archive batch dir for a conversation archive, so a
    caller can hold the path SYNCHRONOUSLY (for a trim receipt) while the
    archive+mine itself runs fire-and-forget."""
    ts = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(channel_id))
    return _archive_root() / f"conversation_{safe}_{ts}"


class _LexicalUnavailable(Exception):
    """The lexical fallback cannot run for this query (e.g. no searchable tokens).

    Distinct from an empty result set: an empty result means the fallback ran
    and honestly found nothing, whereas this signals the query could not be
    evaluated at all. Callers must report "cannot search" rather than "no
    matches" so a short tokenless query never masquerades as an absent match.
    """


@palace_io.locked
def _scoped_sqlite_search(path, query, want, wing, room, hall, corridor, include_stale):
    """Lexical, read-only recall when the vector index is known to diverge."""
    import sqlite3
    from .compass import slug
    tokens = re.findall(r"[\w]{3,}", query.lower())[:32]
    if not tokens:
        raise _LexicalUnavailable("query has no lexical tokens (all terms shorter than 3 characters)")
    clauses = []
    params = [" OR ".join('"' + t.replace('"', '""') + '"' for t in tokens), "mempalace_drawers"]
    for key, value in (("wing", wing), ("room", room), ("hall", hall),
                       ("corridor", slug(corridor) if corridor else None)):
        if value:
            clauses.append("EXISTS (SELECT 1 FROM embedding_metadata m WHERE m.id=e.id AND m.key=? AND m.string_value=?)")
            params.extend((key, value))
    if not include_stale:
        clauses.append("NOT EXISTS (SELECT 1 FROM embedding_metadata m WHERE m.id=e.id AND m.key='lifecycle_status' AND m.string_value NOT IN ('', 'active'))")
    sql = """SELECT e.id, f.string_value FROM embedding_fulltext_search f
        JOIN embeddings e ON e.id=f.rowid JOIN segments s ON s.id=e.segment_id
        JOIN collections c ON c.id=s.collection
        WHERE embedding_fulltext_search MATCH ? AND c.name=?"""
    if clauses:
        sql += " AND " + " AND ".join(clauses)
    sql += " ORDER BY bm25(embedding_fulltext_search) LIMIT ?"
    params.append(want)
    uri = Path(path, "chroma.sqlite3").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        rows = db.execute(sql, params).fetchall()
        results = []
        for rowid, text in rows:
            md = dict(db.execute("SELECT key, string_value FROM embedding_metadata WHERE id=?", (rowid,)).fetchall())
            results.append({"text": text, "wing": md.get("wing", "?"), "room": md.get("room", "?"), "hall": md.get("hall", "?"), "lifecycle": lifecycle_from_meta(md)})
    return results


def _drop_inactive(drawers: list) -> list:
    """Keep only drawers that carry no lifecycle stamp.

    The read and the unverified flagging live in the annotator now; this
    function is just the boundary filter over its annotated page.
    """
    page = _annotate_lifecycle(drawers, _drawers_collection)
    return [d for d in page if not d.get('lifecycle')]


def _recall_hits(drawers: list) -> list:
    """The recall ledger's view of a result page: ids and places, never text.

    Ids arrive as `drawer_id` from search_memories and as `id` from the
    direct-chroma (hall/corridor) path; a hit carrying neither is untraceable
    and is left out. Keys are exactly the five the ledger stores.
    """
    hits = []
    for d in drawers or []:
        if not isinstance(d, dict):
            continue
        did = d.get("id") or d.get("drawer_id")
        if not did:
            continue
        hits.append({
            "id": did,
            "wing": d.get("wing", "?"),
            "room": d.get("room", "?"),
            "hall": d.get("hall", "?"),
            "distance": d.get("distance"),
        })
    return hits


def _unflushed_small_verdict(verdict: dict) -> bool:
    """Small fresh Chroma 1.5.x palace whose HNSW metadata pickle has not
    flushed yet: status='unknown' + hnsw_count None, yet a real segment and a
    small row count — the index still holds every row, so a corridor/hall
    vector search is safe. Everything else stays fail-closed (#1222)."""
    count = verdict.get("sqlite_count")
    return (
        verdict.get("status") == "unknown"
        and verdict.get("diverged") is False
        and verdict.get("hnsw_count") is None
        and bool(verdict.get("segment_id"))
        and isinstance(count, int) and not isinstance(count, bool)
        and 0 <= count <= 2000
    )


def search(
    query: str,
    wing: str | None = None,
    room: str | None = None,
    hall: str | None = None,
    corridor: str | None = None,
    k: int = 5,
    include_stale: bool = False,
    on_hits=None,
    follow_tunnels: bool = False,
) -> str:
    """Semantic search over the palace; returns a markdown tool result.

    Filters:
      - wing: top-level namespace (e.g. 'agent').
      - room: folder-based room name (memory/harness/tower/...).
      - hall: keyword auto-topic (decisions/problems/milestones/...); queries
              chromadb directly with `where={"hall": hall}` (semantic ranking).
      - corridor: COMPASS corridor stamp (see harness/compass.py); uses the
              same direct-chroma path as hall.

    on_hits: optional callback(list) invoked once with hit dicts
             {id, wing, room, hall, distance} when at least one drawer survives
             the lifecycle filter; exceptions are swallowed.
    """
    path = _palace_path()
    if not os.path.isdir(path):
        return f"[palace unavailable] no palace at {path} — run `mempalace init` + `mine` first"

    want = max(1, min(int(k), 20))
    # F1: over-fetch BEFORE lifecycle filtering so retired/superseded drawers
    # cannot shrink the page below k (scoped and stock paths alike).
    fetch_n = want if include_stale else min(max(want * 3, want + 10), 200)
    degraded = False
    if hall or corridor:
        try:
            from mempalace.backends.chroma import hnsw_capacity_status
            # the verdict reads chroma.sqlite3 with plain sqlite3
            with palace_io.hold("searching"):
                verdict = hnsw_capacity_status(path, "mempalace_drawers")
        except Exception as e:
            return f"[palace error] Unable to check vector index health: {e}"
        # Fail closed: only the documented, internally-consistent verdicts are
        # trusted, plus the bounded fresh/small unflushed shape below. Anything
        # else (unknown status, bad keys, non-dict, status/diverged disagreement)
        # means health is unknown — don't touch the vector index, diagnose.
        if not isinstance(verdict, dict):
            return ("[palace error] vector index health verdict is malformed "
                    "(not a mapping); cannot search while health is unknown")
        status = verdict.get("status")
        diverged = verdict.get("diverged")
        if status == "ok" and diverged is False:
            degraded = False
        elif status == "diverged" and diverged is True:
            degraded = True
        elif _unflushed_small_verdict(verdict):
            degraded = False  # fresh small palace, HNSW pickle not flushed yet
        else:
            return ("[palace error] vector index health is unknown or inconsistent "
                    f"(status={status!r}, diverged={diverged!r}); cannot search")
    if degraded:
        try:
            drawers = _scoped_sqlite_search(path, query, fetch_n, wing, room, hall, corridor, include_stale)
        except _LexicalUnavailable as e:
            return ("[palace error] cannot search: the lexical fallback is the only "
                    f"engine available while the vector index is degraded, but {e}")
        except Exception as e:
            return f"[palace error] lexical fallback failed: {type(e).__name__}: {e}"
    elif hall or corridor:
        # Direct chromadb path: native where filter on hall and/or corridor. It
        # lives in harness/palace_scoped.py (code-health ceiling); the three
        # collaborators are passed IN by name so monkeypatching this module —
        # palace._shared_chroma_backend, palace.heal_unindexed_hnsw_orphans —
        # still steers the real query.
        try:
            drawers = scoped_vector_search(
                query, path, fetch_n, hall=hall, room=room, wing=wing,
                corridor=corridor, include_stale=include_stale,
                shared_chroma_backend=_shared_chroma_backend,
                heal_orphans=heal_unindexed_hnsw_orphans,
                query_with_heal=query_collection_with_orphan_heal,
            )
        except ScopedUnavailable as e:
            return f"[palace unavailable] {e}"
        except Exception as e:
            return f"[palace error] {type(e).__name__}: {e}"
    else:
        try:
            from mempalace.searcher import search_memories
        except ImportError as e:
            return f"[palace unavailable] mempalace not installed: {e}"
        # LIVING-MEMORY: the shipped body may bundle a STOCK mempalace whose
        # search_memories has no `include_stale` parameter at all (only the
        # patched copy carries the extension). Probe the signature once and pass
        # the kwarg only when accepted — a blind kwarg would raise TypeError and
        # cost the whole recall. (Same shape as the add_drawer feature-detect.)
        _kwargs = dict(query=query, palace_path=path, wing=wing, room=room,
                       n_results=fetch_n)
        try:
            import inspect as _inspect
            if "include_stale" in _inspect.signature(
                    search_memories).parameters:
                _kwargs["include_stale"] = include_stale
        except (TypeError, ValueError):
            pass
        try:
            with palace_io.hold("searching"):  # the searcher mixes Chroma and plain sqlite3 reads
                result = search_memories(**_kwargs)
        except Exception as e:
            return f"[palace error] {type(e).__name__}: {e}"
        drawers = result.get("results") or result.get("drawers") or []
        # THE BOUNDARY FILTER. The scoped path drops drawers past `active`;
        # this path must too — a retired drawer must not return from "what do
        # I know", or forgetting is advisory. No lifecycle metadata comes back
        # from the searcher, so read it here, in ONE batched lookup.
        if drawers and not include_stale:
            drawers = _drop_inactive(drawers)
        elif drawers:  # stale asked for: label it, so history is readable
            drawers = _annotate_lifecycle(drawers, _drawers_collection)
    # F1: slice only AFTER the lifecycle filter, so over-fetch pays off.
    drawers = drawers[:want]

    if not drawers:
        filters = []
        if wing: filters.append(f"wing=`{wing}`")
        if room: filters.append(f"room=`{room}`")
        if hall: filters.append(f"hall=`{hall}`")
        if corridor: filters.append(f"corridor=`{corridor}`")
        filter_str = f" [{', '.join(filters)}]" if filters else ""
        miss = f"No drawers matched `{query}`{filter_str}"
        if degraded:
            miss += "\n\n**Lexical fallback:** semantic search is unavailable while the vector index is degraded."
        jf = _journal_fallback(query, min_score=1, corridor=corridor)
        return f"{miss}\n\n{jf}" if jf else miss

    # THE RECALL REPORT. Ids and places only, never the text we found: the
    # recall ledger files this page under the turn that asked. Fired once,
    # after the lifecycle filter, so it records exactly what this search was
    # allowed to recall — and never on a miss, which returned above.
    hits = _recall_hits(drawers)
    if on_hits is not None and hits:
        try:
            on_hits(hits)
        except Exception as e:
            log.warning(f"recall callback failed (swallowed): {type(e).__name__}: {e}")

    header_bits = [f"`{query}`"]
    if wing: header_bits.append(f"wing=`{wing}`")
    if room: header_bits.append(f"room=`{room}`")
    if hall: header_bits.append(f"hall=`{hall}`")
    if corridor: header_bits.append(f"corridor=`{corridor}`")
    lines = [f"**Palace search:** " + " ".join(header_bits), ""]
    if degraded:
        lines.extend(["**Lexical fallback:** semantic search is unavailable while the vector index is degraded.", ""])
    for i, d in enumerate(drawers, 1):
        wing_name = d.get("wing", "?")
        room_name = d.get("room", "?")
        hall_name = d.get("hall", "?")
        distance = d.get("distance")
        content = (d.get("content") or d.get("text") or "").strip()
        header = f"### {i}. {wing_name} / {room_name} / hall={hall_name}"
        corridor_name = d.get("corridor") or ""
        if corridor_name:  # provenance: which hallway this drawer was written in
            header += f"  🧭{corridor_name}"
        if distance is not None:
            header += f"  _(d={distance:.3f})_"
        lines.append(header)
        lines.append(content)
        if note := lifecycle_note(d):
            lines.append(note)
        lines.append("")
    if follow_tunnels and corridor and not degraded:  # + the same rooms in other wings (harness/palace_tunnels.py)
        from .palace_tunnels import tunnel_lines
        lines += tunnel_lines(path, drawers, lambda w, r: scoped_vector_search(
            query, path, 10, room=r, wing=w, include_stale=include_stale,
            shared_chroma_backend=_shared_chroma_backend,
            heal_orphans=heal_unindexed_hnsw_orphans, query_with_heal=query_collection_with_orphan_heal))
    # Federation: when the best vector hit is loose, append verbatim
    # journal matches so un-mined recent content is never invisible.
    best = None
    for d in drawers:
        dist = d.get("distance")
        if isinstance(dist, (int, float)):
            best = dist if best is None else min(best, dist)
    if best is None or best > 0.45:
        jf = _journal_fallback(query, min_score=2, corridor=corridor)
        if jf:
            lines.append(jf)
    return "\n".join(lines).rstrip()


# ─── Archival ──────────────────────────────────────────────────────

@palace_io.locked
def _refresh_chroma_view() -> None:
    """Make miner writes visible to THIS long-lived process immediately.

    THE DEFECT ("a latency, not a loss"): when `mempalace mine` runs as a
    subprocess, chromadb caches the entire System (including HNSW vector
    segments) per path in `SharedSystemClient._identifier_to_system`, so
    every "new" in-process PersistentClient receives the same stale System
    and drawers filed mid-session stay invisible until restart.

    Two caches conspire, so purge both:
      1. chromadb's global System cache.
      2. mempalace's `_DEFAULT_BACKEND` client cache (the search path).

    Clearing is cheap; the next query pays one reopen from disk and sees
    everything the miner wrote. Never raises.
    """
    try:
        from chromadb.api.shared_system_client import SharedSystemClient
        SharedSystemClient.clear_system_cache()
    except Exception as e:
        log.warning(f"chroma system-cache refresh failed: {e}")
    try:
        from mempalace import palace as _mp_palace
        _backend = getattr(_mp_palace, "_DEFAULT_BACKEND", None)
        if _backend is not None:
            # NOTE: do NOT call _backend.close() — it sets _closed=True and
            # poisons the backend for all future use. Clear the dicts only.
            getattr(_backend, "_clients", {}).clear()
            getattr(_backend, "_freshness", {}).clear()
    except Exception as e:
        log.warning(f"mempalace backend-cache refresh failed: {e}")


def _prune_stale_chroma_locks(palace_path: str | None = None) -> int:
    from .palace_hnsw_guard import prune_stale_chroma_locks
    return prune_stale_chroma_locks(palace_path or _palace_path())

def _resolve_wing(explicit: str | None = None, batch_dir: Path | None = None) -> str:
    """Which WING this filing lands in (SPEC_compass_wing_binding.md §2).

    Precedence, first non-empty wins:
    1. the explicit argument (stripped);
    2. the `"wing"` recorded in `batch_dir / "_corridor"` — the manifest written
       at archive time, so a deferred retry or a mid-flight compass switch
       cannot rewrite where the content actually belonged;
    3. `compass.active_wing()` — the open corridor's domain wing;
    4. `DEFAULT_WING`.
    """
    from .compass import slug  # one spelling per wing: "Product" == "product"
    w = slug(str(explicit)) if explicit else ""
    if w:
        return w
    if batch_dir is not None:
        try:
            mf = Path(batch_dir) / "_corridor"
            if mf.exists():
                w = slug(str(json.loads(mf.read_text(encoding="utf-8")).get("wing") or ""))
                if w:
                    return w
        except Exception:
            pass  # an unreadable manifest is no manifest — fall through
    try:
        from .compass import active_wing
        w = active_wing()
    except Exception:
        w = None
    return w or DEFAULT_WING


async def mine_batch_dir(
    batch_dir: Path,
    agent: str = DEFAULT_WING,
    mode: str | None = None,
    extract: str | None = None,
    stamp_paths: list[str] | None = None,
    wing: str | None = None,
) -> bool:
    """Run `mempalace mine` on a directory (guarded by palace_mine_guard; retries
    or queues on failure; updates LAST_MINE_DIAGNOSIS) and schedule a
    worker-isolated wake-up cache refresh. Never raises."""
    global LAST_MINE_DIAGNOSIS
    # Pre-flight: a batch no filing could produce is refused, not attempted
    # and not queued — a doomed mine holds the palace lock for its whole
    # timeout, and its retry does it again.
    refused = mine_guard.preflight(Path(batch_dir))
    if refused is not None:
        LAST_MINE_DIAGNOSIS = refused
        # A refusal was forgotten here: never queued (the sweeper only retries
        # queued batches), never mined. Queue QUARANTINED — visible in `doctor`,
        # never auto-retried, because a refused batch stays refused.
        mine_guard.enqueue_failure(_archive_root(), Path(batch_dir), refused,
                                   agent=agent, wing=wing or "",
                                   mode=mode, extract=extract, quarantined=True)
        log.error(f"Palace mine REFUSED for {Path(batch_dir)}: {refused.human()} "
                  f"— queued QUARANTINED so it stays visible (never auto-retried)")
        return False
    resolved_wing = _resolve_wing(wing, batch_dir=Path(batch_dir))
    args = ["mine", str(batch_dir), "--wing", resolved_wing, "--agent", agent]
    if mode:
        args += ["--mode", mode]
    if extract:
        args += ["--extract", extract]

    async def _once() -> tuple[int, str, str]:
        return await _run_mempalace(args, timeout=MINE_TIMEOUT_SEC)

    async def _settle() -> None:
        # Miner wrote embeddings: drop chromadb's System cache (see _refresh_chroma_view).
        _refresh_chroma_view()
        try:
            await palace_io.to_thread(_prune_stale_chroma_locks, _palace_path())
        except Exception as e:
            log.warning(f"stale chroma lock prune failed for {batch_dir}: {e}")
        # COMPASS: stamp drawers mined under an open corridor (in-place metadata).
        try:
            await palace_io.to_thread(_stamp_corridor_for_batch, batch_dir, stamp_paths)
        except Exception as e:
            log.warning(f"corridor stamp failed for {batch_dir}: {e}")
        try:  # PROVENANCE from the drawer header (harness/palace_provenance.py)
            await palace_io.to_thread(palace_provenance.stamp_batch, batch_dir, stamp_paths, _drawers_collection)
        except Exception as e:
            log.warning(f"provenance stamp failed for {batch_dir}: {e}")
        await palace_io.to_thread(flush_palace_hnsw_if_needed, _palace_path())
    _once, _ensure_settled = mine_guard.with_settle(_once, _settle)
    LAST_MINE_DIAGNOSIS = diag = await mine_guard.guarded_mine(_once, label=f"mine {Path(batch_dir).name}")
    if diag.kind == "ok":
        await _ensure_settled()
        # Refresh wake-up cache in a worker subprocess (cross-process HNSW isolation).
        try:
            _wake_refresh = refresh_wake_up_cache(prefer_worker=True)
        except TypeError:
            _wake_refresh = refresh_wake_up_cache()
        asyncio.ensure_future(_wake_refresh)
        return True
    depth = mine_guard.enqueue_failure(_archive_root(), Path(batch_dir), diag,
                                       agent=agent, wing=resolved_wing, mode=mode, extract=extract)
    (log.info if diag.kind == "lock" else log.warning)(
        f"Palace mine deferred ({diag.human()}) — queued for sweep, depth={depth}")
    return False


_HEADER_FIELD_RE = re.compile(r"^- (origin|confidence|session|mind_version): (.+)$", re.M)


def _refile_drawer_batch(batch_dir: Path, wing: str) -> bool:
    """Re-file a deferred `agent_add` batch through the warm fast draw.

    The batch is exactly what `add_drawer` wrote before it deferred: one .md
    (inside a room-named folder when a room was given) whose header carries
    origin/confidence/session/mind_version. Re-filing it the way add_drawer
    would have spares a cold worker mine — process start, model load, the whole
    index opened, upstream's full quick_check — for a single drawer. Returns
    False when the batch is not that shape, so the caller falls back to a mine.
    """
    files = sorted(Path(batch_dir).rglob("*.md"))
    if len(files) != 1:
        return False
    f = files[0]
    text = f.read_text(encoding="utf-8")
    meta = dict(_HEADER_FIELD_RE.findall(text))
    try:
        confidence = float(meta.get("confidence", 1.0))
    except ValueError:
        confidence = 1.0
    room = f.parent.name if f.parent != Path(batch_dir) else "general"
    return _try_fast_draw(_palace_path(), wing, room, text, str(f),
                          origin=meta.get("origin", "observation"), confidence=confidence,
                          session_id=meta.get("session"), mind_version=meta.get("mind_version"))


async def _remine_queued(batch_dir: Path, agent: str, wing: str,
                         mode: str | None, extract: str | None) -> bool:
    """Sweeper callback: re-file a queued batch.

    A single deferred drawer (`agent-add`) goes through the warm fast draw,
    under the mine gate so no mine starts mid-write. Re-mining it cold held the
    gate for minutes on a large palace and deferred the NEXT filings, which the
    next sweep re-mined cold again. Anything else, or a fast draw that fails,
    takes the same guarded mine path as before."""
    if (agent or "agent-add") == "agent-add" and not mode and not extract:
        w = wing or _resolve_wing(None, batch_dir=Path(batch_dir))
        try:
            async with mine_guard._gate():
                ok = await asyncio.wait_for(
                    palace_io.to_thread(palace_io.locked(_refile_drawer_batch), batch_dir, w),
                    timeout=30)
            if ok:
                try:
                    await palace_io.to_thread(_stamp_corridor_for_batch, batch_dir)
                except Exception:
                    pass
                asyncio.ensure_future(refresh_wake_up_cache())
                return True
        except Exception as e:
            log.info(f"sweep: warm re-file of {Path(batch_dir).name} failed "
                     f"({type(e).__name__}: {e}) — falling back to a mine")
    return await mine_batch_dir(batch_dir, agent=agent or "agent-add", mode=mode,
                                extract=extract, wing=wing or None)


def start_unmined_sweeper() -> "asyncio.Task":
    """Start the background loop that re-mines deferred batches (scheduler.start)."""
    return mine_guard.start_sweeper(_archive_root(), _remine_queued)


def _write_corridor_manifest(batch_dir: Path) -> None:
    """THE STAMPED THREAD: record the open corridor INTO the batch at
    archive time. mine_batch_dir may run later (retry, slow queue, a
    re-aimed compass in between) — the manifest preserves the truth of the
    moment the content was archived. Best-effort, never raises."""
    try:
        from .compass import current
        c = current()
        if c and c.get("slug"):
            manifest = {"slug": c["slug"], "name": c.get("name", c["slug"])}
            if c.get("wing"):
                manifest["wing"] = c["wing"]
            (Path(batch_dir) / "_corridor").write_text(
                json.dumps(manifest), encoding="utf-8")
    except Exception:
        pass


def _stamp_corridor_for_batch(batch_dir: Path, paths: list[str] | None = None) -> int:
    """Stamp the drawers mined from batch_dir with the open corridor.

    Exact-match on the drawers' `source_file` metadata (full path, set by the
    miner) — the mutation is aimed, never semantic. THE STAMPED THREAD: the
    batch's own `_corridor` manifest (written at archive time) outranks the
    corridor open right now — write-time truth over mine-time guess.

    I-014, AIM (2026-11-04): `archive/daily_logs/` is a SHARED ACCUMULATOR
    re-mined for ever, so a `rglob` there aims at every log ever written and
    each pass restamped the whole pile. A caller that knows which files this
    pass staged passes them as *paths*; the aim is then exactly those drawers.
    `paths=[]` means "this pass staged nothing": stamp nothing, never widen to
    the directory. `paths=None` keeps the legacy glob (agent_add, compaction).

    FIRST-WRITE-WINS: a drawer that already carries a non-empty corridor is
    never restamped — the corridor a memory was filed under is history. The
    count returned is the number actually written."""
    c = None
    try:
        mf = Path(batch_dir) / "_corridor"
        if mf.exists():
            c = json.loads(mf.read_text(encoding="utf-8"))
    except Exception:
        c = None
    if not c:
        from .compass import current
        c = current()
    if not c or not c.get("slug"):
        return 0
    if paths is None:
        paths = [str(f) for f in Path(batch_dir).rglob("*.md")]
    else:
        paths = [str(f) for f in paths]
        if not paths:
            # An explicit empty aim: this pass staged nothing. Never widen
            # to the directory — that is the whole wound.
            return 0
    if not paths:
        return 0
    col = _drawers_collection()
    if col is None:
        return 0
    got = col.get(where={"source_file": {"$in": paths}}, include=["metadatas"])
    ids = got.get("ids") or []
    if not ids:
        return 0
    metas = []
    keep = []
    for i, m in zip(ids, got.get("metadatas") or []):
        meta = dict(m or {})
        if meta.get("corridor"):
            # FIRST-WRITE-WINS: this drawer already carries the heading it
            # was filed under. Leave it; history is not ours to overwrite.
            continue
        meta["corridor"] = c["slug"]
        meta["corridor_name"] = c.get("name", c["slug"])
        metas.append(meta)
        keep.append(i)
    if not keep:
        return 0
    col.update(ids=keep, metadatas=metas)
    log.info(f"corridor `{c['slug']}`: stamped {len(keep)} drawer(s)")
    return len(keep)


# The conversation serializer and the convo_miner exchange-boundary helpers live
# in harness/palace_convo.py — extracted so this file stays under the code-health
# line ratchet. Every name is bound HERE as well as in the module, so both
# `palace._serialize_message` and `palace.palace_convo._serialize_message` work
# for callers and tests. Nothing there imports back, so the graph stays acyclic:
# `palace` -> `palace_convo`.
from . import palace_convo  # noqa: E402
from .palace_convo import (  # noqa: F401  (re-exported surface)
    CONVO_HASH_LEDGER, EXCLUDED_ARCHIVE_CHANNELS, MAX_CONVO_HASH_LEDGER,
    _B64_RUN, _escape_quote_markers, _exchange_content_hash,
    _format_conversation_transcript, _image_placeholder, _is_human_user_turn,
    _render_result_content, _serialize_message, _serialize_message_body,
    _split_exchanges, contains_binary_run, filter_new_exchanges,
    is_binary_noise, is_excluded_archive_channel,
    read_exchange_hash_ledger, record_exchange_hashes, sanitize_binary_payloads,
)


# Exchange keys claimed by an archive whose mine has not finished yet. The
# ledger is written only after a mine succeeds, so without this a trim that
# lands while the periodic capture is still mining would file the same
# exchanges twice.
_PENDING_EXCHANGES: set[str] = set()


async def archive_conversation(channel_id: str, messages: list[dict],
                               batch_dir: Path | None = None, *,
                               agent: str = "new-clear",
                               keep_readable: bool = False) -> None:
    """Archive a conversation's new exchanges to the palace.

    Writes a single timestamped .md file per conversation in stock MemPalace
    convo_miner exchange format (``> `` user-turn markers). Uses convos-mode +
    exchange extraction so each user question and its answer stay together in
    one verbatim drawer. Fire-and-forget from callers; failure never raises.

    ``keep_readable`` (the trim receipt): the whole slice is always written to
    ``<batch_dir>/<name>.md`` so the receipt's path is readable, and only the
    new exchanges are mined, from ``<batch_dir>/new/``.
    """
    if not messages:
        return

    # Automated channels file their outcomes deliberately (palace_add_drawer,
    # palace_diary_write, memory_log) and their verbatim transcript already
    # lives in the journal. Archiving them again only buries memory under
    # scheduler scaffolding — so no directory, no file, no mine.
    if is_excluded_archive_channel(channel_id):
        log.info(f"Palace conversation archive skipped: automated channel {channel_id!r}")
        return

    ts = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    if batch_dir is None:
        safe_channel = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(channel_id))
        batch_dir = _archive_root() / f"conversation_{safe_channel}_{ts}"

    # Dedup by exchange key: overlapping trims, rollovers, 413 retries and the
    # periodic capture would otherwise re-mine identical exchanges into fresh
    # drawers. A caller-supplied batch_dir lives under its own ledger root, so
    # each archive tree keeps its own seen-set.
    ledger_root = batch_dir.parent
    seen_hashes = set(read_exchange_hash_ledger(ledger_root)) | _PENDING_EXCHANGES
    kept_messages, new_hashes = filter_new_exchanges(messages, seen_hashes)
    mine_dir = batch_dir / "new" if keep_readable else batch_dir
    try:
        if keep_readable:
            batch_dir.mkdir(parents=True, exist_ok=True)
            (batch_dir / f"{batch_dir.name}.md").write_text(
                _format_conversation_transcript(channel_id, list(messages), ts),
                encoding="utf-8")
        if not kept_messages:
            log.info(
                f"Palace conversation archive skipped: no new exchanges "
                f"(channel={channel_id}, messages={len(messages)})"
            )
            return
        mine_dir.mkdir(parents=True, exist_ok=True)
        _write_corridor_manifest(mine_dir)
        transcript = _format_conversation_transcript(channel_id, kept_messages, ts)
        (mine_dir / f"{batch_dir.name}.md").write_text(transcript, encoding="utf-8")
    except Exception as e:
        log.warning(f"Palace conversation archive write failed: {e}")
        return

    _PENDING_EXCHANGES.update(new_hashes)
    try:
        ok = await mine_batch_dir(mine_dir, agent=agent, mode="convos", extract="exchange")
    finally:
        _PENDING_EXCHANGES.difference_update(new_hashes)
    if ok:
        # Recorded only AFTER a successful mine: a failed mine must never
        # suppress the retry that would actually file the exchange.
        record_exchange_hashes(ledger_root, new_hashes)
        log.info(
            f"Palace conversation archive: channel={channel_id} "
            f"messages={len(kept_messages)} new_exchanges={len(new_hashes)} "
            f"dir={mine_dir}"
        )


_GLEANED_LEDGER = "gleaned_logs.json"


def _read_gleaned_ledger(memory_dir: Path) -> dict:
    """Read the content ledger {daily-log filename: sha256 hex}. Missing,
    invalid JSON or non-dict -> empty dict. Never raises."""
    try:
        raw = (Path(memory_dir) / _GLEANED_LEDGER).read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _sha256_file(path: Path) -> str | None:
    import hashlib
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except Exception:
        return None


def record_gleaned(memory_dir: Path, stage_dir: Path) -> None:
    """Record the sha256 of every staged YYYY-MM-DD.md's STAGED bytes (exactly
    what was mined) into <memory_dir>/gleaned_logs.json, merged and written
    atomically. Never raises."""
    try:
        memory_dir = Path(memory_dir)
        stage_dir = Path(stage_dir)
        ledger = _read_gleaned_ledger(memory_dir)
        for staged in stage_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].md"):
            src = memory_dir / staged.name
            if not src.is_file():
                continue
            digest = _sha256_file(staged)
            if digest is not None:
                ledger[staged.name] = digest
        tmp = memory_dir / (_GLEANED_LEDGER + ".tmp")
        tmp.write_text(json.dumps(ledger), encoding="utf-8")
        os.replace(tmp, memory_dir / _GLEANED_LEDGER)
    except Exception as e:
        log.warning(f"Daily-log ledger write failed: {e}")


def _staged_paths(stage_dir: Path, names: list[str]) -> list[str]:
    """Absolute paths of the files THIS pass staged, for an aimed stamp.

    An empty list is meaningful (I-014): it tells the stamp there is nothing to
    aim at, which is why the stamp must not fall back to the directory."""
    return [str(Path(stage_dir) / n) for n in names]


def stage_daily_logs(memory_dir: Path, stage_dir: Path | None = None,
                     *, recent_days: int = 14,
                     staged_out: list[str] | None = None) -> Path | None:
    """Copy ONLY the daily-log summaries (memory/YYYY-MM-DD.md) into a stable
    staging directory and return it — or None if nothing changed.

    Why a stage and not the memory dir itself: memory/ also holds journal turns,
    cascade traces, prompt snapshots and cost rows. Handed that tree, mempalace
    files hundreds of thousands of drawers of plumbing and never finishes inside
    its timeout — so the goodnight archive silently does nothing, night after
    night. Only the .md summaries are memory. The stage path is stable so mtime
    dedup still applies across nights (copy2 preserves mtime), and stale or
    already-gleaned copies are pruned to stay under the mine budget.

    I-014: `staged_out`, when given, is filled with the NAMES this pass actually
    copied — the stage is shared, so the directory alone cannot aim the stamp.
    """
    import shutil
    import time as _time
    memory_dir = Path(memory_dir)
    stage_dir = Path(stage_dir) if stage_dir else _archive_root() / "daily_logs"
    stage_dir.mkdir(parents=True, exist_ok=True)
    cutoff = _time.time() - recent_days * 86400
    ledger = _read_gleaned_ledger(memory_dir)
    copied: list[str] = []
    for src in sorted(memory_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].md")):
        try:
            st = src.stat()
        except OSError:
            continue
        if st.st_mtime < cutoff:
            continue
        if ledger.get(src.name) == _sha256_file(src):
            continue
        dst = stage_dir / src.name
        try:
            if dst.exists() and abs(dst.stat().st_mtime - st.st_mtime) < 1 and dst.stat().st_size == st.st_size:
                continue
            shutil.copy2(src, dst)
            copied.append(src.name)
            if staged_out is not None:
                staged_out.append(src.name)
        except OSError as e:
            log.warning(f"Daily-log stage: could not copy {src.name}: {e}")
    # A3 — bound the accumulator: prune copies older than the cutoff or already
    # in the gleaned ledger, then the oldest survivors until the batch fits
    # preflight (one "kind=oversize" refusal stops every future mine).
    entries: list[tuple[float, Path]] = []
    for p in stage_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].md"):
        try:
            entries.append((p.stat().st_mtime, p))
        except OSError:
            pass
    entries.sort(key=lambda item: item[0])
    doomed = [p for mtime, p in entries if p.name not in copied
              and (mtime < cutoff or ledger.get(p.name) == _sha256_file(p))]
    over = len(entries) - len(doomed) - mine_guard.MAX_BATCH_FILES
    if over > 0:
        doomed += [p for _, p in entries if p not in doomed][:over]
    pruned = 0
    for p in doomed:
        try:
            p.unlink()
            pruned += 1
        except OSError as e:
            log.warning(f"Daily-log stage: prune of {p.name} failed: {e}")
    log.info(f"Daily-log stage: {len(copied)} log(s) updated, {pruned} pruned in {stage_dir}")
    return stage_dir if copied else None


async def archive_daily_logs(memory_dir: str = "memory") -> None:
    """Mine the daily-log summaries so today's entries become palace-searchable
    (typically at the goodnight tick). Mines a staged copy of memory/*.md ONLY
    (see stage_daily_logs) — never the raw memory/ tree; mtime dedup keeps it cheap.
    """
    memory_path = Path(memory_dir)
    if not memory_path.is_dir():
        log.warning(f"Daily-log archive: {memory_dir} does not exist, skipping")
        return
    staged: list[str] = []
    stage = stage_daily_logs(memory_path, staged_out=staged)
    if stage is None:
        log.info("Daily-log archive: nothing new to mine")
        return
    ok = await mine_batch_dir(stage, agent="goodnight",
                              stamp_paths=_staged_paths(stage, staged))
    if ok:
        record_gleaned(memory_path, stage)
        log.info(f"Palace daily-log mine complete: {stage}")


async def glean_unmined_days(memory_dir: str = "memory") -> None:
    """THE GLEANER (v0.21.10, pruned v0.25.7) — catch-up mine for machines that sleep.

    Field wound (2026-07-17): the goodnight mine has a 5-min grace window and a
    sleeping PC misses it silently, night after night. The gleaner fires at
    every boot and every morning tick to catch what was missed.

    v0.25.7 SELECTIVITY FIX: it mines ONLY the daily-log summaries
    (memory/*.md), never memory/journal/*.jsonl — raw turns are ephemeral, and
    mining them on every boot drove the ~400k drawer bloat that hit the "too
    many SQL variables" ceiling. Durable memory enters via palace_add_drawer /
    diary / decisions / the daily logs. Idempotent (mtime dedup); never raises.
    """
    memory_path = Path(memory_dir)
    if not memory_path.is_dir():
        log.info(f"Gleaner: {memory_dir} does not exist yet, nothing to glean")
        return
    staged: list[str] = []
    stage = stage_daily_logs(memory_path, staged_out=staged)
    if stage is None:
        log.info("Gleaner: nothing new to glean")
        return
    ok = await mine_batch_dir(stage, agent="gleaner",
                              stamp_paths=_staged_paths(stage, staged))
    if ok:
        record_gleaned(memory_path, stage)
        log.info(f"Gleaner: daily-log sweep complete: {stage}")
    # Journal mining deliberately removed (v0.25.7): raw .jsonl turns are ephemeral.


# ─── Wake-up injection ─────────────────────────────────────────────

def _wake_up_file() -> Path:
    """Where this body's cached wake-up snapshot lives (scoped, never shared).

    PALACE_WAKE_UP_FILE wins when set; otherwise the snapshot lives inside the
    body's own data root — <MEMPALACE_PATH parent>/wake_up.md — so two bodies on
    one machine never read each other's wake-up; with neither set, the legacy
    ~/.mempalace/wake_up.md default applies.
    """
    explicit = os.environ.get("PALACE_WAKE_UP_FILE")
    if explicit:
        return Path(explicit)
    palace = os.environ.get("MEMPALACE_PATH")
    if palace:
        return Path(palace).expanduser().parent / "wake_up.md"
    return Path(DEFAULT_WAKE_UP_FILE)


def read_wake_up_text() -> str:
    """Return cached wake-up content (empty string if missing/empty/stale).

    Called by MemoryManager.build_dynamic_text() on every API call. Must
    stay cheap — just a file read, no chromadb load.
    """
    path = _wake_up_file()
    if not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except Exception as e:
        log.warning(f"Wake-up read failed: {e}")
        return ""
    # Strip mempalace's interactive header lines if present
    if text.startswith("Wake-up text"):
        text = text.split("\n", 1)[-1].lstrip("=").lstrip()
    return text


# ─── Write tools ───────────────────────────────────────────────────

def _slug(text: str, limit: int = 40) -> str:
    """Short filesystem-safe slug from arbitrary text."""
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in text.lower())
    safe = safe.strip("-")
    while "--" in safe:
        safe = safe.replace("--", "-")
    return safe[:limit] or "drawer"


def _bind_drawer_meta(col, wing: str, room: str, src_path: str, extra: dict) -> None:
    """Bind provenance + mind_version onto the drawer that was just written.

    Neither library generation carries mind_version, and the STOCK one rejects
    the provenance kwargs outright — so aim an update at the drawer we just
    wrote, deriving its id with the SAME recipe the library uses (never
    semantic). Never raises: the DRAWER is written; only metadata can be lost.
    """
    try:
        from mempalace.ids import make_drawer_id_from_chunk
        drawer_id = make_drawer_id_from_chunk(wing, room, src_path, 0)
        got = col.get(ids=[drawer_id], include=["metadatas"])
        ids = got.get("ids") or []
        metas = got.get("metadatas") or []
        if ids and metas:
            meta = dict(metas[0] or {})
            meta.update({k: v for k, v in extra.items() if v not in (None, "")})
            col.update(ids=ids, metadatas=[meta])
        else:
            log.warning("fast-draw: metadata could not be bound for %s (drawer id "
                        "not found) — recorded in the file header only", src_path)
    except Exception as e:
        log.warning("fast-draw: metadata augmentation failed for %s (%s: %s) — "
                    "drawer written, provenance not bound", src_path, type(e).__name__, e)


def _try_fast_draw(palace_path: str, wing: str, room: str, content: str,
                   src_path: str, **kw) -> bool:
    """Embed + store ONE drawer in-process, sharing the warm backend.

    ADAPTS TO THE LIBRARY: the dev copy takes origin/confidence/session_id, the
    frozen body's STOCK copy rejects them. Probe the signature once, then bind
    mind_version (and provenance, when STOCK) in place — no re-embed.
    A failure here is a WARNING and a counter — never a silent downgrade.
    """
    import inspect as _inspect

    from mempalace import miner as _mp_miner
    from mempalace import palace as _mp_palace

    col = _mp_palace.get_collection(palace_path)
    base_kwargs = dict(
        collection=col,
        wing=wing,
        room=room,
        content=content,
        source_file=src_path,
        chunk_index=0,
        agent="agent-add",
    )
    try:
        supports_lm = "origin" in _inspect.signature(_mp_miner.add_drawer).parameters
    except (TypeError, ValueError):
        supports_lm = False

    if supports_lm:
        _mp_miner.add_drawer(**base_kwargs, origin=kw.get("origin", "observation"),
                              confidence=kw.get("confidence", 1.0),
                              session_id=kw.get("session_id"))
    else:
        _mp_miner.add_drawer(**base_kwargs)
    _bind_drawer_meta(col, wing, room, src_path, {
        "origin": kw.get("origin"), "confidence": kw.get("confidence"),
        "session_id": kw.get("session_id"), "mind_version": kw.get("mind_version")})
    return True


async def add_drawer(
    content: str,
    topic: str | None = None,
    wing: str | None = None,
    room: str | None = None,
    origin: str = "observation",
    confidence: float = 1.0,
    session_id: str | None = None,
) -> str:
    """File a verbatim drawer into the palace immediately.

    Used by the `palace_add_drawer` tool when the agent wants a fact filed
    into searchable memory *now*, without waiting for the next mine cycle.
    One-shot: writes a single .md file into the archive tree, then embeds it
    in-process (or mines it). Returns a human-readable status string.

    When `room` is given, the drawer is routed to that room (the relational
    layer). mempalace's `detect_room` reads room from the folder path first
    (Priority 1), so we place the .md inside a subfolder named after the room.
    """
    global LAST_MINE_DIAGNOSIS, LAST_FAST_DRAW_ERROR, FAST_DRAW_FAILURES
    if not content or not content.strip():
        return "[palace add] empty content — nothing filed."

    # WING ROUTING (SPEC_compass_wing_binding.md §2): an omitted wing inherits
    # the active Compass corridor's domain wing, then DEFAULT_WING. Resolved
    # ONCE, here, so the header, the fast draw, the deferral and the fallback
    # mine all agree on where this drawer belongs.
    wing = _resolve_wing(wing)

    from .threat_scan import first_threat_message as _first_threat
    _threat_msg = _first_threat(content, scope="all")
    if _threat_msg:
        return f"[palace add] refused: {_threat_msg}"

    if contains_binary_run(content):
        content = sanitize_binary_payloads(content)
        if not content or content.strip() in ("", "[binary omitted]"):
            return "[palace add] refused: binary payload detected — a payload is not a memory."

    # THE SCAR TISSUE (v0.21.15): on a correction, scan for prior wounds of
    # the same class BEFORE this drawer is mined (so it cannot self-match).
    # A whisper, never a gate — filing proceeds regardless.
    scar_notice = None
    if origin == "correction":
        try:
            from harness import scars as _scars
            scar_notice = await asyncio.to_thread(_scars.scan_wound_class, content)
        except Exception:
            scar_notice = None

    ts = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    slug = _slug(topic) if topic else _slug(content.strip().split("\n", 1)[0])
    room_slug = _slug(room) if room else None
    batch_dir = _archive_root() / f"agent_add_{ts}_{slug}"
    fname = f"{ts}_{slug}.md"

    # Place the .md inside a room-named subfolder so detect_room Priority 1
    # (folder path match) fires deterministically.
    target_dir = batch_dir / room_slug if room_slug else batch_dir

    # P2: which Mind wrote this drawer — stamped in the header and the metadata.
    mind_version = _current_mind_version()
    header = [f"# Agent-filed drawer", ""]
    header.append(f"- filed: {ts}")
    header.append(f"- wing: {wing}")
    if room:
        header.append(f"- room: {room}")
    if topic:
        header.append(f"- topic: {topic}")
    # LIVING-MEMORY (ported to body 2026-07-02): provenance directives the
    # miner reads so drawers carry origin + confidence + session, exactly as
    # the /chat surface files them (memory parity, both surfaces).
    header.append(f"- origin: {origin}")
    header.append(f"- confidence: {confidence}")
    if session_id:
        header.append(f"- session: {session_id}")
    if mind_version:
        header.append(f"- mind_version: {mind_version}")
    header.append("")
    header.append("---")
    header.append("")

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        _write_corridor_manifest(batch_dir)
        (target_dir / fname).write_text(
            "\n".join(header) + content.strip() + "\n",
            encoding="utf-8",
        )
    except Exception as e:
        return f"[palace add] write failed: {e}"

    lock_diag = mine_guard.probe_mine_lock(_palace_path())  # I-066: probe before the HNSW load
    if lock_diag is not None:
        LAST_MINE_DIAGNOSIS = lock_diag
        return mine_guard.defer_drawer_batch(batch_dir, lock_diag, archive_root=_archive_root(), wing=wing)

    # THE FAST DRAW (v0.21.32): call the mempalace Python API directly,
    # reusing the warm _DEFAULT_BACKEND (a mine re-inits MiniLM every time,
    # 53s field time). Falls back to mine_batch_dir on any error.
    fast_ok = False
    try:
        @palace_io.locked
        def _fast_embed() -> bool:
            """One drawer, embedded in-process (see _try_fast_draw)."""
            # Room: the explicit room_slug when given, else "general" — the
            # full miner's detect_room needs rooms+project_path we don't carry.
            return _try_fast_draw(
                _palace_path(), wing, room_slug or "general",
                (target_dir / fname).read_text(encoding="utf-8"),
                str(target_dir / fname), origin=origin, confidence=confidence,
                session_id=session_id, mind_version=mind_version)

        fast_ok = await asyncio.wait_for(
            palace_io.to_thread(_fast_embed),
            timeout=30,  # generous but finite — never hang the cascade
        )
        if fast_ok:
            # Shared in-process client already carries the drawer; keep _clients warm.
            try:
                await palace_io.to_thread(_stamp_corridor_for_batch, batch_dir)
            except Exception:
                pass
            asyncio.ensure_future(refresh_wake_up_cache())
    except Exception as _fe:
        # LOUD, not DEBUG: a silent fall-through here costs a whole palace's worth of filings.
        LAST_FAST_DRAW_ERROR = f"{type(_fe).__name__}: {_fe}"
        FAST_DRAW_FAILURES += 1
        if type(_fe).__name__ == "MineAlreadyRunning" or "is held by PID" in str(_fe):
            LAST_MINE_DIAGNOSIS = diag = mine_guard.classify_failure(1, "", str(_fe))
            return mine_guard.defer_drawer_batch(batch_dir, diag, archive_root=_archive_root(), wing=wing)
        if isinstance(_fe, TimeoutError):
            LAST_MINE_DIAGNOSIS = diag = mine_guard.classify_failure(
                1, "", "fast draw timed out waiting on the palace lock")
            log.warning("Fast-draw timed out (%s) — deferring batch %s", LAST_FAST_DRAW_ERROR, batch_dir.name)
            return mine_guard.defer_drawer_batch(batch_dir, diag, archive_root=_archive_root(), wing=wing)
        log.warning("Fast-draw path failed (%s) — falling back to mine_batch_dir (failures so far: %d)",
                    LAST_FAST_DRAW_ERROR, FAST_DRAW_FAILURES)
        fast_ok = False

    if not fast_ok and not await mine_batch_dir(batch_dir, agent="agent-add", wing=wing):
        depth = len(mine_guard.load_queue(_archive_root()))
        queued = any(str(batch_dir) == e.get("batch_dir")
                     for e in mine_guard.load_queue(_archive_root()))
        if not queued:
            # Nothing queued: "queued for automatic retry" would be a lie here.
            return (f"[palace add] NOT FILED and NOT queued — {batch_dir} is on disk, "
                    f"invisible to search, and no retry will pick it up. Cause: "
                    f"{LAST_MINE_DIAGNOSIS.human() if LAST_MINE_DIAGNOSIS else 'unknown'}. "
                    f"This needs a human decision, not patience.")
        return mine_guard.deferred_drawer_message(LAST_MINE_DIAGNOSIS, batch_dir, depth)
    # Verify by substance: exit codes lie — confirm the drawer is actually
    # visible to THIS process before claiming immediate recall.
    visible = await palace_io.to_thread(_drawer_visible, str(target_dir / fname))
    return (
        f"Filed to palace: wing=`{wing}`"
        + (f", room=`{room}`" if room else "")
        + (f", topic=`{topic}`" if topic else "")
        + f", path={fname}"
        + (" — verified searchable now." if visible else
           " — ⚠ mined but NOT yet visible to in-process search; it will "
           "surface after the next restart. Do not rely on immediate recall.")
        + (f"\n{scar_notice}" if scar_notice else "")
    )


def _drawer_visible(source_file: str) -> bool:
    """Substance check: is a just-mined drawer visible to THIS process's
    chroma view? Exact metadata match on source_file — cheap, no embedding."""
    try:
        col = _drawers_collection()
        if col is None:
            return False
        res = col.get(where={"source_file": source_file}, limit=1)
        return bool(res.get("ids"))
    except Exception as e:
        log.warning(f"drawer visibility check failed: {e}")
        return False


# LIVING-MEMORY EXTENSION


_FALLBACK_CHROMA_BACKEND = None


def _shared_chroma_backend():
    """Return a shared ChromaBackend instance, reusing the palace default if available."""
    global _FALLBACK_CHROMA_BACKEND
    from mempalace.backends.chroma import ChromaBackend
    try:
        from mempalace import palace as _mp_palace
        b = getattr(_mp_palace, "_DEFAULT_BACKEND", None)
        if isinstance(b, ChromaBackend) and not getattr(b, "_closed", False):
            return b
    except Exception:
        pass
    with palace_io.hold("opening palace"):
        if _FALLBACK_CHROMA_BACKEND is None or getattr(
                _FALLBACK_CHROMA_BACKEND, "_closed", False):
            _FALLBACK_CHROMA_BACKEND = ChromaBackend()
        return _FALLBACK_CHROMA_BACKEND


def _drawers_collection():
    """Get the drawers ChromaDB collection, or None if no palace."""
    try:
        return _shared_chroma_backend().get_collection(_palace_path(), "mempalace_drawers")
    except Exception as e:
        log.warning(f"Could not open drawers collection: {e}")
        return None


# Paged metadata read (I-022)
_META_PAGE = 2000


def iter_drawer_meta(col, page: int | None = None):
    """Yield ``(id, metadata)`` for every drawer, PAGED (I-022).

    A paged read is the whole point: `col.get(limit=N, offset=M)` works where
    the unpaged read raises the SQL variable ceiling. Never raises on a page
    bound failure — a shorter palace simply ends the loop.
    """
    size = page or _META_PAGE
    offset = 0
    while True:
        try:
            res = col.get(limit=size, offset=offset, include=["metadatas"])
        except Exception:
            return
        ids = res.get("ids") or []
        metas = res.get("metadatas") or []
        if not ids:
            return
        for i, m in zip(ids, metas):
            yield i, (m or {})
        if len(ids) < size:
            return
        offset += len(ids)


def random_drawer(max_chars: int = 600) -> dict | None:
    """Return one uniformly-random *active* drawer: {topic, room, text}.

    Read-only. Returns None if the palace is empty/unavailable. Used by the
    dreaming reflection as a forced-adjacency stimulus; never writes or prunes.
    """
    col = _drawers_collection()
    if not col:
        return None
    try:
        # PAGED (I-022): a whole-collection read raises the SQL variable
        # ceiling on a grown palace; paging keeps the stimulus working.
        active = [(i, m) for i, m in iter_drawer_meta(col)
                  if m.get("lifecycle_status", "active") == "active"]
        if not active:
            return None
        text = ""
        for _ in range(12):
            did, dmeta = random.choice(active)
            doc = col.get(ids=[did], include=["documents"])
            text = ((doc.get("documents") or [""])[0] or "").strip()
            if not contains_binary_run(text):
                break  # a payload is not a memory; never seed a dream with pixels
        else:
            return None
        return {
            "topic": dmeta.get("topic") or dmeta.get("hall") or "?",
            "room": dmeta.get("room", "?"),
            "text": text[:max_chars],
        }
    except Exception as e:
        log.warning(f"random_drawer failed: {e}")
        return None


def _find_drawer_ids_by_query(query: str, n: int = 3) -> list[dict]:
    """Find candidate drawers by semantic match. Returns [{id, preview, status, corridor}]."""
    col = _drawers_collection()
    if not col:
        return []
    try:
        # OVER-FETCH: lifecycle filtering and compass ranking both run AFTER the
        # query, so the raw vector page must be wider than n or a retired or
        # other-corridor drawer would shrink the list the mind chooses from.
        res = col.query(
            query_texts=[query], n_results=max(int(n) * 4, 12),
            include=["documents", "metadatas", "distances"],
        )
        ids = (res.get("ids") or [[]])[0]
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        out = []
        for idx, (i, d, m) in enumerate(zip(ids, docs, metas)):
            m = m or {}
            out.append({
                "id": i,
                "preview": (d or "")[:160],
                "status": m.get("lifecycle_status", "active"),
                "corridor": (m.get("corridor") or ""),
                "distance": dists[idx] if idx < len(dists) else None,
            })
        return palace_scoped.rank_candidates(out, n)
    except Exception as e:
        log.warning(f"drawer lookup failed: {e}")
        return []


def _set_drawer_status(drawer_id: str, status: str, extra: dict | None = None) -> bool:
    """Update one drawer's lifecycle_status (+optional extra metadata) in place."""
    col = _drawers_collection()
    if not col:
        return False
    try:
        cur = col.get(ids=[drawer_id], include=["metadatas"])
        metas = cur.get("metadatas") or []
        if not metas:
            return False
        meta = dict(metas[0] or {})
        meta["lifecycle_status"] = status
        meta["lifecycle_changed_at"] = datetime.now().isoformat()
        if extra:
            meta.update({k: v for k, v in extra.items() if v is not None})
        col.update(ids=[drawer_id], metadatas=[meta])
        return True
    except Exception as e:
        log.warning(f"set_drawer_status failed: {e}")
        return False


async def supersede_drawer(
    old_query: str,
    new_content: str,
    topic: str | None = None,
    wing: str | None = None,
    room: str | None = None,
    invalidate_kg: tuple | None = None,
    drawer_id: str | None = None,
    reason: str | None = None, effective_date: str | None = None,
) -> str:
    """File a corrected drawer and mark the old one superseded.

    `old_query` semantically identifies the drawer being replaced — the best
    match is marked `superseded`. `invalidate_kg` optionally = (subject,
    predicate, object) to invalidate the matching knowledge-graph triple in the
    same gesture (cross-layer consistency). Mutation is TWO-STEP: without an
    explicit drawer_id this is a DRY-RUN — candidates only, nothing cut.
    """
    if drawer_id is None:
        candidates = _find_drawer_ids_by_query(old_query, n=3)
        if not candidates:
            return f"[supersede DRY-RUN] no drawer matched: {old_query[:80]} — nothing filed, nothing marked."
        lines = [palace_scoped.candidate_line(c) for c in candidates]
        return (
            "[supersede DRY-RUN — nothing mutated] Candidates for your query "
            "([corridor=...] = the hallway the drawer was filed in). "
            "Verify the right one and re-call with drawer_id=<exact id>:\n"
            + "\n".join(lines)
        )
    col = _drawers_collection()
    cur = col.get(ids=[drawer_id], include=["documents"]) if col else {"ids": []}
    if not (cur.get("ids") or []):
        return f"[supersede] drawer_id not found: {drawer_id} — nothing filed, nothing marked."
    filed = await add_drawer(
        content=new_content, topic=topic, wing=wing, room=room,
        origin="correction", confidence=1.0,
    )
    # A2 — verify the FILING before cutting anything: a refused, sanitized-away
    # or deferred add leaves no searchable replacement, so the old drawer stays active.
    if not (isinstance(filed, str) and filed.startswith("Filed to palace:")):
        return (f"{filed}\n  ↳ old drawer {drawer_id[:40]} NOT superseded — left active "
                "until the replacement is actually filed and searchable.")
    old_marked = f"drawer {drawer_id[:40]} could not be updated"
    if _set_drawer_status(drawer_id, "superseded", {"superseded_at": datetime.now().isoformat(),
                                                    "superseded_reason": reason or None,
                                                    "effective_date": effective_date or None}):
        old_marked = f"superseded old drawer {drawer_id[:40]}"
    kg_note = ""
    if invalidate_kg and len(invalidate_kg) == 3:
        try:
            kg_invalidate(*invalidate_kg)
            kg_note = f" | KG triple invalidated: {invalidate_kg[0]} -[{invalidate_kg[1]}]-> {invalidate_kg[2]}"
        except Exception as e:
            kg_note = f" | KG invalidate failed: {e}"
    return f"{filed}\n  ↳ {old_marked}{kg_note}"


async def retire_drawer(old_query: str, reason: str, drawer_id: str | None = None,
                        effective_date: str | None = None) -> str:
    """Retire a drawer to `historical` — forgetting that leaves a trace.

    Removed from active recall but kept for audit. `old_query` semantically
    identifies the drawer to retire.
    """
    # SURGICAL-MUTATION GUARD: two-step, same as supersede_drawer.
    if drawer_id is None:
        candidates = _find_drawer_ids_by_query(old_query, n=3)
        if not candidates:
            return f"[retire DRY-RUN] no drawer matched: {old_query[:80]}"
        lines = [palace_scoped.candidate_line(c) for c in candidates]
        return (
            "[retire DRY-RUN — nothing mutated] Candidates for your query "
            "([corridor=...] = the hallway the drawer was filed in). "
            "Verify the right one and re-call with drawer_id=<exact id>:\n"
            + "\n".join(lines)
        )
    col = _drawers_collection()
    cur = col.get(ids=[drawer_id], include=["documents"]) if col else {"ids": []}
    if not (cur.get("ids") or []):
        return f"[retire] drawer_id not found: {drawer_id} — nothing marked."
    ok = _set_drawer_status(
        drawer_id, "historical",
        {"retired_reason": reason, "retired_at": datetime.now().isoformat(),
         "effective_date": effective_date or None},
    )
    if not ok:
        return f"[retire] failed to update drawer {drawer_id[:40]}"
    return f"Retired to history: {drawer_id[:40]} — reason: {reason}"


# ── END LIVING-MEMORY EXTENSION ──

async def wake_up(wing: str | None = None) -> str:
    """Fetch a fresh wake-up snapshot (on-demand tool).

    Different from the always-on dynamic-block injection: this runs
    `mempalace wake-up` with an optional --wing filter *right now*,
    so the agent can pull a targeted palace overview mid-conversation.
    Read MemoryStack in-process first: a `palace_worker.py` subprocess
    contends on chroma.sqlite3 / the palace lock on Windows.
    """
    args = ["wake-up"]
    if wing:
        args += ["--wing", wing]
    try:
        res = await _run_mempalace_direct(args, timeout=WAKE_UP_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        return f"[palace wake-up] timed out after {WAKE_UP_TIMEOUT_SEC}s"
    except Exception:
        res = None
    try:
        if res is None:
            res = await _run_mempalace(args, timeout=WAKE_UP_TIMEOUT_SEC)
        rc, out, err = res
        if rc != 0:
            return f"[palace wake-up] rc={rc}: {err[:400]}"
        text = out.strip()
        if text.startswith("Wake-up text"):
            text = text.split("\n", 1)[-1].lstrip("=").lstrip()
        return text or "[palace wake-up] empty output"
    except asyncio.TimeoutError:
        return f"[palace wake-up] timed out after {WAKE_UP_TIMEOUT_SEC}s"
    except Exception as e:
        return f"[palace wake-up] {type(e).__name__}: {e}"


# ─── Wake-up cache ─────────────────────────────────────────────────

async def refresh_wake_up_cache(*, prefer_worker: bool = False) -> bool:
    """Regenerate wake-up cache; isolate to palace_worker on win32 or prefer_worker=True."""
    out_path = _wake_up_file()
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        res = None
        if not (prefer_worker or sys.platform == "win32"):
            try:
                res = await _run_mempalace_direct(["wake-up"], timeout=WAKE_UP_TIMEOUT_SEC)
            except asyncio.TimeoutError:
                raise
            except Exception as e:
                log.warning(f"Wake-up direct read failed ({e}) — using worker fallback")
        if res is None:
            res = await _run_mempalace(["wake-up"], timeout=WAKE_UP_TIMEOUT_SEC)
        rc, out, err = res
        if rc != 0:
            log.warning(f"Wake-up refresh rc={rc}: {err[:400]}")
            return False
        # newline="\n" keeps the LF-only bytes: the default translation would
        # turn every LF into os.linesep (CRLF on Windows) and double the CR.
        out_path.write_text(_lf(out), encoding="utf-8", newline="\n")

        log.info(f"Wake-up cache refreshed ({len(out)} bytes at {out_path})")
        return True
    except asyncio.TimeoutError:
        log.warning(f"Wake-up refresh timed out after {WAKE_UP_TIMEOUT_SEC}s")
    except Exception as e:
        log.warning(f"Wake-up refresh failed: {e}")
    return False


# ─── Knowledge graph ───────────────────────────────────────────────

def kg_add(
    subject: str,
    predicate: str,
    object: str,
    valid_from: str | None = None,
) -> str:
    """File a temporal entity-relationship fact into the palace KG.

    Subject/object are entity names (free text). Predicate is the
    relationship (e.g., 'is', 'works_on', 'lives_in', 'prefers').
    valid_from is an ISO date (defaults to today) — facts can later be
    invalidated to mark when they stopped being true.
    """
    if not subject or not predicate or not object:
        return "[kg add] subject, predicate, and object are required."
    try:
        from mempalace.knowledge_graph import KnowledgeGraph
        kg = KnowledgeGraph(db_path=_kg_path())
        kg_single.add_fact(kg, str(subject), str(predicate), str(object), valid_from=valid_from)
        return f"KG: filed `{subject}` --[{predicate}]-> `{object}`" + (
            f" (valid_from={valid_from})" if valid_from else ""
        )
    except Exception as e:
        return f"[kg add] {type(e).__name__}: {e}"


def _fmt_triple(r: dict) -> str:
    """Render one KG row as a markdown line."""
    s = r.get("subject", "?")
    p = r.get("predicate", "?")
    o = r.get("object") or r.get("obj") or "?"
    vf = r.get("valid_from") or ""
    vt = r.get("valid_to") or ""
    status = f"[ended {vt}]" if vt else "[current]"
    when = f" (from {vf})" if vf else ""
    return f"- `{s}` --[{p}]-> `{o}`{when}  {status}"


def kg_query(
    subject: str | None = None,
    predicate: str | None = None,
    object: str | None = None,
) -> str:
    """Query the KG. Any of S/P/O may be given.

    Routing (KnowledgeGraph's actual API):
    - subject → query_entity(subject, direction='outgoing')
    - object only → query_entity(object, direction='incoming')
    - predicate only → query_relationship(predicate)
    - S+P or P+O → filter client-side from the first query
    """
    if not subject and not predicate and not object:
        return "[kg query] give at least one of subject, predicate, object."
    try:
        from mempalace.knowledge_graph import KnowledgeGraph
        kg = KnowledgeGraph(db_path=_kg_path())
        if subject:
            rows = kg.query_entity(name=subject, direction="outgoing") or []
        elif object:
            rows = kg.query_entity(name=object, direction="incoming") or []
        else:  # predicate only
            rows = kg.query_relationship(predicate=predicate) or []

        # Client-side filter for narrowing
        def matches(r):
            if subject and r.get("subject") != subject: return False
            if predicate and r.get("predicate") != predicate: return False
            o = r.get("object") or r.get("obj")
            if object and o != object: return False
            return True
        rows = [r for r in rows if matches(r)]
    except Exception as e:
        return f"[kg query] {type(e).__name__}: {e}"

    if not rows:
        parts = []
        if subject: parts.append(f"subject=`{subject}`")
        if predicate: parts.append(f"predicate=`{predicate}`")
        if object: parts.append(f"object=`{object}`")
        return "No KG facts match " + ", ".join(parts) + "."

    lines = [f"**KG query** ({len(rows)} fact(s)):", ""]
    for r in rows:
        lines.append(_fmt_triple(r))
    return "\n".join(lines)


def kg_invalidate(subject: str, predicate: str, object: str, ended: str | None = None) -> str:
    """Mark a KG fact as no longer valid (sets valid_to date)."""
    try:
        from mempalace.knowledge_graph import KnowledgeGraph
        kg = KnowledgeGraph(db_path=_kg_path())
        kg.invalidate(subject=str(subject), predicate=str(predicate), obj=str(object), ended=ended)
        return f"KG: invalidated `{subject}` --[{predicate}]-> `{object}`"
    except Exception as e:
        return f"[kg invalidate] {type(e).__name__}: {e}"


def kg_timeline(entity: str) -> str:
    """Return chronological history of all facts touching an entity."""
    try:
        from mempalace.knowledge_graph import KnowledgeGraph
        kg = KnowledgeGraph(db_path=_kg_path())
        facts = kg.timeline(entity_name=entity) or []
    except Exception as e:
        return f"[kg timeline] {type(e).__name__}: {e}"

    if not facts:
        return f"No KG history for `{entity}`."
    lines = [f"**KG timeline for `{entity}`** ({len(facts)} fact(s)):", ""]
    for f in facts:
        s = f.get("subject", "?")
        p = f.get("predicate", "?")
        o = f.get("object") or f.get("obj") or "?"
        vf = f.get("valid_from") or "?"
        vt = f.get("valid_to") or "current"
        lines.append(f"- {vf} → {vt}: `{s}` --[{p}]-> `{o}`")
    return "\n".join(lines)


# ─── Diary ─────────────────────────────────────────────────────────

DEFAULT_DIARY_AGENT = DEFAULT_WING


def diary_write(entry: str, topic: str = "general", agent_name: str = DEFAULT_DIARY_AGENT) -> str:
    """Write a diary entry. Each agent gets its own wing with a diary room.

    Use this to record end-of-session reflections: what happened, what was
    learned, what matters. Persistent across restarts.

    Boundary-aware chunking and the batched oversized write live in
    `harness/palace_diary.py`; the palace path and the archive root are
    resolved HERE so MEMPALACE_PATH / PALACE_ARCHIVE_ROOT — and any caller
    that patches them — keep steering the write.
    """
    return palace_diary.diary_write(
        entry, topic, agent_name,
        palace_path=_palace_path(), archive_root=_archive_root(),
        default_agent=DEFAULT_DIARY_AGENT,
    )


def diary_read(last_n: int = 10, agent_name: str = DEFAULT_DIARY_AGENT) -> str:
    """Read the most recent N diary entries for an agent (see palace_diary)."""
    return palace_diary.diary_read(last_n, agent_name)


# ─── Taxonomy ──────────────────────────────────────────────────────

@palace_io.locked
def drawer_count() -> int:
    """Quick count of drawers — fast, no Chroma needed. Used by first-run demo detection."""
    try:
        import sqlite3
        db = Path(_palace_path()) / "chroma.sqlite3"
        if not db.is_file():
            return 0
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2.0)
        try:
            row = con.execute("SELECT COUNT(*) FROM embeddings").fetchone()
            return int(row[0]) if row else 0
        finally:
            con.close()
    except Exception:
        return 0


def _taxonomy_text(total: int, wing_room_counts: dict, hall_counts) -> str:
    """The taxonomy as the agent reads it. Counts, sorted wings, rooms by count."""
    lines = [f"**Palace taxonomy** — {total} drawers total", ""]
    for wing in sorted(wing_room_counts):
        wtotal = sum(wing_room_counts[wing].values())
        lines.append(f"- **Wing `{wing}`** ({wtotal} drawer(s)):")
        for room, n in sorted(wing_room_counts[wing].items(), key=lambda x: -x[1]):
            lines.append(f"    - room `{room}`: {n}")
    lines.append("")
    lines.append("**Halls** (topic auto-classification):")
    for hall, n in hall_counts.most_common():
        lines.append(f"  - `{hall}`: {n}")
    return "\n".join(lines)


def taxonomy() -> str:
    """Return wing → room breakdown with drawer counts.

    ONE read-only GROUP BY over chroma.sqlite3 when there is one
    (palace_map.taxonomy_counts: 1-2s on a 190k palace, bookkeeping rows
    excluded); the paged Chroma walk only when the database is not on disk.
    Used by the agent to discover how memory is organized before narrowing
    a search.
    """
    path = _palace_path()
    if not os.path.isdir(path):
        return f"[taxonomy] no palace at {path}"

    from collections import Counter
    fast = palace_map.taxonomy_counts(path)
    if fast is not None:
        total, wing_rooms, halls = fast
        if total == 0:
            return "Palace is empty."
        return _taxonomy_text(total, {w: Counter(r) for w, r in wing_rooms.items()},
                              Counter(halls))

    # ONE seam: the same opener random_drawer uses (testable, single source).
    coll = _drawers_collection()
    if coll is None:
        return f"[taxonomy] could not open the drawers collection at {path}"

    wing_room_counts: dict[str, Counter] = {}
    hall_counts: Counter = Counter()
    # PAGED (I-022): read the collection a page at a time. A whole-collection
    # read raises "too many SQL variables" once the palace outgrows SQLite's
    # bound-variable ceiling — and a taxonomy that dies on a BIG palace fails
    # exactly when the mind most needs a map of itself.
    total = 0
    try:
        for _id, m in iter_drawer_meta(coll):
            total += 1
            w = m.get("wing", "?")
            r = m.get("room", "?")
            h = m.get("hall", "?")
            wing_room_counts.setdefault(w, Counter())[r] += 1
            hall_counts[h] += 1
    except Exception as e:
        return f"[taxonomy] {type(e).__name__}: {e}"
    if total == 0:
        return "Palace is empty."
    return _taxonomy_text(total, wing_room_counts, hall_counts)


### RETIRED 2026-11-05 (I-025): boot_prune removed; noise purge migrated below.

_NOISE_RUN = re.compile(r"[A-Za-z0-9+/=]{1000,}")
_NOISE_RECEIPT = "noise_purge.done"


def _noise_receipt_path() -> Path:
    return Path(_palace_path()).parent / _NOISE_RECEIPT


def scrub_archive_noise(root: Path, stamp: str) -> dict:
    """Rewrite every archive .md in place, replacing base64 runs (>=1000 chars)
    with a placeholder. Backs up the whole archive root to a sibling tarball
    FIRST. Returns {files, runs, backup}. Raises on backup failure (no backup,
    no cut)."""
    import tarfile
    root = Path(root)
    files = [f for f in root.rglob("*.md")] if root.is_dir() else []
    if not files:
        return {"files": 0, "runs": 0, "backup": None}
    backup = root.parent / f"{root.name}.pre-scrub-{stamp}.tgz"
    with tarfile.open(backup, "w:gz") as tf:
        tf.add(root, arcname=root.name)
    touched = runs = 0
    marker = f"[binary omitted — scrubbed {stamp}]"
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        new, n = _NOISE_RUN.subn(marker, text)
        if n:
            f.write_text(new, encoding="utf-8")
            touched += 1
            runs += n
    return {"files": touched, "runs": runs, "backup": str(backup)}


def purge_collection_noise(coll, page: int = 2000) -> dict:
    """Delete every drawer whose document is binary noise. Reads in PAGES
    (limit/offset) — never the all-IDs get() that hits the SQLite variable
    ceiling. Returns {before, after, deleted}."""
    before = coll.count()
    doomed = []
    offset = 0
    while True:
        got = coll.get(limit=page, offset=offset, include=["documents"])
        ids = got.get("ids") or []
        if not ids:
            break
        for did, doc in zip(ids, got.get("documents") or []):
            if is_binary_noise(doc or ""):
                doomed.append(did)
        offset += len(ids)
    for i in range(0, len(doomed), page):
        coll.delete(ids=doomed[i:i + page])
    return {"before": before, "after": coll.count(), "deleted": len(doomed)}


def boot_noise_purge():
    """One-time in-process migration at boot: scrub archive + purge palace of
    binary-noise drawers. Receipt-gated (runs once per data root), backed up,
    daemon thread, never raises."""
    import shutil
    import threading

    def _run() -> None:
        receipt = _noise_receipt_path()
        palace = Path(_palace_path())
        if receipt.exists() or not palace.is_dir():
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        out = {"at": datetime.now().isoformat(timespec="seconds")}
        try:
            out["archive"] = scrub_archive_noise(_archive_root(), stamp)
        except Exception as e:
            log.warning(f"noise_purge: archive scrub skipped ({e})")
            return  # no backup → no cut; retry next boot
        try:
            import sqlite3
            db = palace / "chroma.sqlite3"
            if db.exists():
                with palace_io.LOCK:
                    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2.0)
                    try:
                        total = con.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
                        rows = con.execute("SELECT string_value FROM embedding_metadata WHERE key='chroma:document' AND length(string_value)>=1000").fetchall()
                    finally:
                        con.close()
                if not any(is_binary_noise(r[0]) for r in rows):
                    out["palace"] = {"before": int(total), "after": int(total), "deleted": 0}
                    receipt.parent.mkdir(parents=True, exist_ok=True)
                    receipt.write_text(json.dumps(out, indent=2), encoding="utf-8")
                    return
        except Exception:
            pass
        try:
            coll = _shared_chroma_backend().get_collection(str(palace), "mempalace_drawers")
            size = sum(p.stat().st_size for p in palace.rglob("*") if p.is_file())
            if shutil.disk_usage(palace.parent).free > 2 * size:
                snap = palace.parent / f"{palace.name}.pre-noise-purge-{stamp}"
                shutil.copytree(palace, snap)
                out["snapshot"] = str(snap)
            else:
                out["snapshot"] = None  # reversible via the archive tarball (re-mine)
            out["palace"] = purge_collection_noise(coll._collection)
        except Exception as e:
            log.warning(f"noise_purge: palace purge failed ({e})")
            out["palace"] = {"error": str(e)}
        try:
            receipt.parent.mkdir(parents=True, exist_ok=True)
            receipt.write_text(json.dumps(out, indent=2), encoding="utf-8")
        except Exception as e:
            log.warning(f"noise_purge: receipt not written ({e})")
        p = out.get("palace", {})
        log.info(f"noise_purge: archive {out.get('archive')} · palace "
                 f"{p.get('before')} → {p.get('after')} ({p.get('deleted')} noise drawers removed)")

    t = threading.Thread(target=_run, name="noise-purge", daemon=True)
    t.start()
    return t
