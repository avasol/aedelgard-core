"""THE FRESH NARRATIVE — Phase 0 (SHADOW) + the local cascade archive.

Ported from the galadriel harness (2026-07-30:
"Rebuild and adoption"). Two duties, both at zero prompt expense
(cascades leave the CONTEXT, never EXISTENCE — disk is free, prompt
tokens are not):

1. archive_cascade() — every completed turn's full cascade (user message,
   tool_use, tool_result, assistant blocks) is saved VERBATIM to local
   disk: memory/cascades/YYYY-MM-DD.jsonl. It never enters a prompt
   unless deliberately summoned. Distinct from CascadeLedger (heads-only
   audit surface): this is the full body, the summonable archive.

2. shadow_observe() — Phase 0 measurement for the stateless architecture
   (SPEC_fresh_narrative.md in the galadriel repo). For each incoming
   message it builds the retrieval query the fresh narrative WOULD use,
   runs the palace search, and logs a comparison record: what stateless
   retrieval would have provided vs what the growing buffer actually
   provided. Fired on a daemon thread — zero latency, zero behavior
   change. Opt-in via AEDELGARD_FRESH_NARRATIVE_SHADOW=1, single-flight,
   and skipped whenever a palace mine/gleaner is busy.
"""

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from .pathguard import is_mockish_dir

log = logging.getLogger("aedelgard.fresh_narrative")

# One shadow observation in flight at a time (single-flight, never blocking).
_SHADOW_LOCK = threading.Lock()

_SHADOW_ENV = "AEDELGARD_FRESH_NARRATIVE_SHADOW"
_SHADOW_TRUTHY = ("1", "true", "yes", "on")


def _est_tokens(obj) -> int:
    """Cheap token estimate: rendered chars / 4."""
    if isinstance(obj, str):
        return len(obj) // 4
    try:
        return len(json.dumps(obj, ensure_ascii=False, default=str)) // 4
    except Exception:
        return len(str(obj)) // 4


def _append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        f.flush()


# ── 1. The cascade archive ─────────────────────────────────────────────


def archive_cascade(memory_dir, channel: str, turn_messages: list) -> None:
    """Persist one turn's full cascade verbatim. Non-fatal by design."""
    if is_mockish_dir(memory_dir):
        return  # never mkdir an object repr into the cwd (see pathguard.py)
    try:
        if not turn_messages:
            return
        ts = datetime.now(timezone.utc).isoformat()
        record = {
            "ts": ts,
            "channel": str(channel),
            "n_messages": len(turn_messages),
            "est_tokens": _est_tokens(turn_messages),
            "messages": turn_messages,
        }
        path = Path(memory_dir) / "cascades" / f"{ts[:10]}.jsonl"
        _append_jsonl(path, record)
    except Exception as e:  # never let archival break a live turn
        log.warning("cascade archive failed (non-fatal): %s", e)


# ── 2. Phase 0 shadow observation ──────────────────────────────────────


def _thread_hint(buffer_messages: list) -> str:
    """Naive Phase-0 stand-in for the session state token: the previous
    user message, truncated. Phase 1 replaces this with a model-authored
    thread state."""
    for m in reversed(buffer_messages[:-1] if buffer_messages else []):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            return m["content"][:300]
    return ""


def _shadow_enabled() -> bool:
    """Opt-in only: shadow observation is OFF unless explicitly asked for."""
    return os.environ.get(_SHADOW_ENV, "").strip().lower() in _SHADOW_TRUTHY


def _is_mine_busy() -> bool:
    """Non-blocking probe: is a palace mine/gleaner holding the mine lock?

    Peeks at palace._MINE_LOCK with acquire(blocking=False) plus an
    immediate release, so we never wait on (or disturb) a long-running
    miner. Anything unexpected — no lock, a non-lock, an import error —
    reads as 'not busy': observation is best-effort and must never stall
    the live path.
    """
    try:
        from . import palace

        lock = getattr(palace, "_MINE_LOCK", None)
        if lock is None or not callable(getattr(lock, "acquire", None)):
            return False
        if lock.acquire(blocking=False):
            lock.release()
            return False
        return True
    except Exception:
        return False


def shadow_observe(memory_dir, channel: str, user_text: str,
                   buffer_messages: list) -> None:
    """Fire-and-forget Phase 0 measurement. Spawns a daemon thread so the
    live respond path pays nothing.

    Three non-blocking guards, all failing closed: the opt-in env flag, a
    mine/gleaner in flight, and a shadow observation already running.
    """
    if is_mockish_dir(memory_dir):
        return  # never mkdir an object repr into the cwd (see pathguard.py)
    if not _shadow_enabled() or _is_mine_busy():
        return
    if not _SHADOW_LOCK.acquire(blocking=False):
        return  # one observation in flight is plenty: drop cleanly
    # Snapshot cheap stats NOW (the buffer mutates during the cascade).
    buffer_tokens = sum(_est_tokens(m.get("content", "")) for m in buffer_messages)
    buffer_count = len(buffer_messages)
    hint = _thread_hint(buffer_messages)

    def _run():
        try:
            from . import palace
            query = f"{user_text[:500]}\n{hint}".strip()
            if not query:
                return
            if _is_mine_busy():
                return  # a miner started since dispatch: skip quietly
            hits_md = palace.search(query, k=3)
            ts = datetime.now(timezone.utc).isoformat()
            record = {
                "ts": ts,
                "channel": str(channel),
                "query": query[:600],
                "est_fresh_tokens": _est_tokens(hits_md),
                "est_buffer_tokens": buffer_tokens,
                "buffer_messages": buffer_count,
                "hits_preview": (hits_md or "")[:1500],
            }
            path = (Path(memory_dir) / "fresh_narrative_shadow"
                    / f"{ts[:10]}.jsonl")
            _append_jsonl(path, record)
        except Exception as e:
            log.warning("shadow observe failed (non-fatal): %s", e)
        finally:
            _SHADOW_LOCK.release()

    try:
        threading.Thread(target=_run, daemon=True,
                         name="fresh-narrative-shadow").start()
    except Exception as e:  # thread never started: hand the slot back
        log.warning("shadow observe dispatch failed (non-fatal): %s", e)
        _SHADOW_LOCK.release()
