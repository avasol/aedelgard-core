"""THE ROLLOVER — a fresh context when the prompt cache has gone cold.

Why: a long thread costs little while the prompt cache is warm (cache reads are
a fraction of input price), but the first message after the cache TTL lapses
re-writes the whole thread at a premium. When a message arrives after the cache
has gone cold AND the thread is large, re-caching the whole thread is the most
expensive call there is.

So: the thread is archived (palace) and replaced IN PLACE by a small CARRY:
  - a header naming where the rest lives (journal verbatim, palace archive),
  - an extractive, zero-API bridge of the older turns,
  - the last KEEP exchanges VERBATIM as text (user words + the final answer),
    so a one-word reply like "Proceed" still points at the offer it accepts.

The bridge is MemPalace 3.12's AAAK dialect (zero-LLM, pipe-delimited), with the
extractive `harness.bridge` summarizer as the fallback when the dialect is
missing or fails. `build_corridor_recall()` can add a compact, read-only palace
L1/corridor block to the header so the fresh context knows where the earlier
work lives.

Tool calls, tool results and image payloads are not carried; the journal keeps
them.

A warm cache is no excuse for an unbounded thread: above MAX_TOKENS
(AEDELGARD_ROLLOVER_MAX_TOKENS, default 150000, 0 disables) the thread rolls
over regardless of idleness, so the carry keeps every call small.

The carry is journaled as a `[rollover]` event (meta.carry), so a journal
replay can rebuild the same thread. Kill switch: AEDELGARD_ROLLOVER=0.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import os
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("aedelgard.rollover")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


IDLE_S = _env_float("AEDELGARD_ROLLOVER_IDLE_S", 300.0)      # ephemeral cache TTL
MIN_TOKENS = _env_int("AEDELGARD_ROLLOVER_MIN_TOKENS", 60000)
MAX_TOKENS = _env_int("AEDELGARD_ROLLOVER_MAX_TOKENS", 150000)  # warm-cache hard cap; 0 disables
KEEP = _env_int("AEDELGARD_ROLLOVER_KEEP", 2)
CARRY_MAX_CHARS = 8000
AAAK_MAX_CHARS = 1000          # MemPalace 3.12 AAAK dialect bridge cap (zero-LLM)
CORRIDOR_RECALL_MAX_CHARS = 800
HEADER_TAG = "[SYSTEM:ROLLOVER]"
_SKIP_PREFIXES = (HEADER_TAG, "[Context bridge")


def enabled() -> bool:
    return os.environ.get("AEDELGARD_ROLLOVER", "1").strip().lower() not in ("0", "false", "off", "no")


def should_roll(tokens: int, idle_s: Optional[float], min_tokens: int = None, idle_threshold: float = None,
                max_tokens: int = None) -> bool:
    """Roll over when the thread is too large (warm or not) or when a cold cache meets a large thread."""
    min_tokens = MIN_TOKENS if min_tokens is None else min_tokens
    idle_threshold = IDLE_S if idle_threshold is None else idle_threshold
    max_tokens = MAX_TOKENS if max_tokens is None else max_tokens
    if max_tokens > 0 and tokens >= max_tokens:
        return True
    return idle_s is not None and idle_s >= idle_threshold and tokens >= min_tokens


def _is_tool_result_turn(msg: dict) -> bool:
    c = msg.get("content")
    return isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)


def _text_of(content) -> str:
    if isinstance(content, str):
        return "" if content.startswith(_SKIP_PREFIXES) else content
    if not isinstance(content, list):
        return str(content or "")
    parts = []
    for b in content:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text":
            s = b.get("text") or ""
            if not s.startswith(_SKIP_PREFIXES):
                parts.append(s)
        elif t in ("image", "image_url", "input_image"):
            parts.append("[image]")
    return "\n".join(p for p in parts if p)


def exchanges(messages: list) -> list[tuple[str, Optional[str]]]:
    """(user text, final answer text | None) per REAL user turn, in order."""
    out: list[list] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        if m.get("role") == "user" and not _is_tool_result_turn(m):
            u = _text_of(m.get("content"))
            if u.strip():
                out.append([u, None])
        elif m.get("role") == "assistant" and out:
            t = _text_of(m.get("content"))
            if t.strip():
                out[-1][1] = t   # the LAST text of the exchange is the answer the user saw
    return [(u, a) for u, a in out]


def _cap(s: str) -> str:
    if len(s) <= CARRY_MAX_CHARS:
        return s
    head, tail = CARRY_MAX_CHARS * 5 // 8, CARRY_MAX_CHARS * 3 // 8
    return s[:head] + "\n…[trimmed for the carry; the full text is in the journal]…\n" + s[-tail:]


def _veil(s: str) -> str:
    try:
        from .redact import redact_secrets
        r = redact_secrets(s)
        return r[0] if isinstance(r, tuple) else r
    except Exception:  # noqa: BLE001 — never break a turn; redact is best-effort here, inbound veil already ran
        return s


def _cap_text(s: str, limit: int) -> str:
    """Cap *s* at *limit* chars on a clean boundary (whole segments, never mid-word)."""
    if limit <= 0 or len(s) <= limit:
        return s
    cut = s[:limit]
    bar = cut.rfind("|")
    if bar > limit // 4:
        return cut[:bar] + "|"          # AAAK: keep whole pipe-delimited segments
    space = cut.rfind(" ")
    if space > limit // 4:
        return cut[:space].rstrip() + "…"
    return cut.rstrip() + "…"


def _messages_text(messages: list) -> str:
    """Conversation-only text (speakers, no tool payloads) for the AAAK dialect."""
    lines = []
    for m in messages or []:
        if not isinstance(m, dict) or _is_tool_result_turn(m):
            continue
        body = _text_of(m.get("content")).strip()
        if len(body) < 10:
            continue
        lines.append(f"{'User' if m.get('role') == 'user' else 'Assistant'}: {body}")
    return "\n".join(lines)


def _aaak_bridge(older: list) -> Optional[str]:
    """Zero-LLM MemPalace 3.12 AAAK compression, or None when it cannot serve.

    A MISSING or broken ``mempalace.dialect`` (older body, stripped bundle, a
    dialect that raises, an empty result) returns None so the caller falls back
    to the extractive bridge: a rollover must never break a live turn.
    """
    text = _messages_text(older)
    if not text:
        return None
    from mempalace.dialect import Dialect  # ImportError propagates to the caller
    out = Dialect().compress(text)
    if not isinstance(out, str):
        out = str(out or "")
    out = " ".join(out.split())                  # AAAK is one pipe-delimited line
    if not out:
        return None
    return _cap_text(out, AAAK_MAX_CHARS)


def _default_bridge(older: list) -> Optional[str]:
    """AAAK bridge first (zero-LLM), extractive bridge as the always-there fallback."""
    try:
        summary = _aaak_bridge(older)
        if summary and summary.strip():
            return summary
    except Exception as e:  # noqa: BLE001 — ImportError or any dialect failure
        log.debug('rollover: AAAK dialect unavailable (%s), using extractive bridge', e)
    try:
        from .bridge import build_bridge
        return build_bridge(older, max_sentences=6)
    except Exception:  # noqa: BLE001
        return None


def build_corridor_recall(palace_path, *, wing: str = None, corridor: str = None,
                          max_chars: int = CORRIDOR_RECALL_MAX_CHARS) -> str:
    """Compact read-only palace recall for the rollover header; ``''`` if unavailable.

    Reads the newest drawers straight out of ``<palace>/chroma.sqlite3`` (no
    chromadb, no embedding model, no network). With *corridor* the lines are
    narrowed to that COMPASS corridor stamp and fall back to the plain L1 block
    when nothing from it is in view. A missing palace, a missing database or any
    error yields ``''`` — recall must never break a rollover.
    """
    try:
        limit = max(80, int(max_chars))
    except (TypeError, ValueError):
        limit = CORRIDOR_RECALL_MAX_CHARS
    try:
        root = Path(palace_path) if palace_path else None
        if root is None or not root.exists():
            return ""
        db = root / "chroma.sqlite3"
        if not db.is_file():
            return ""
        from .palace_wakeup import _curated_line, _newest_drawers, build_curated_l1
        if corridor:
            try:
                from .compass import slug as _cslug
                stamp = _cslug(corridor) or str(corridor)
            except Exception:  # noqa: BLE001 — compass is optional here
                stamp = str(corridor)
            lines, used = [], 0
            seen_sources, seen_texts = set(), set()
            for drawer in _newest_drawers(db, 400):
                meta = drawer.get("meta") or {}
                if stamp and str(meta.get("corridor") or "") != stamp:
                    continue
                line = _curated_line(drawer, wing, seen_sources, seen_texts)
                if line is None:
                    continue
                if used + len(line) + 1 > limit:
                    break
                lines.append(line)
                used += len(line) + 1
            if lines:
                return _cap_text("\n".join(lines), limit)
        return _cap_text(build_curated_l1(root, wing=wing, max_chars=limit, max_items=8) or "", limit)
    except Exception as e:  # noqa: BLE001 — recall is best-effort, never fatal
        log.debug('rollover: corridor recall unavailable for %s: %s', palace_path, e)
        return ""


def build_carry(messages: list, keep: int = None, bridge: Callable[[list], Optional[str]] = None,
                now: _dt.datetime = None, corridor_recall: str = None) -> list:
    """The replacement thread: strictly alternating user/assistant text blocks, user first, assistant last."""
    keep = KEEP if keep is None else keep
    done = [(u, a) for u, a in exchanges(messages) if a is not None]
    if not done or keep < 1:
        return []
    kept = done[-keep:]
    # older = everything before the first kept user turn (for the bridge)
    first_u = kept[0][0]
    cut = 0
    for i, m in enumerate(messages):
        if m.get("role") == "user" and not _is_tool_result_turn(m) and _text_of(m.get("content")) == first_u:
            cut = i
    # the bridge sees CONVERSATION only (user words + answers), never tool payloads
    older = []
    for u, a in exchanges(messages[:cut]):
        older.append({"role": "user", "content": u})
        if a:
            older.append({"role": "assistant", "content": a})
    summary = (bridge or _default_bridge)(older) if older else None
    now = now or _dt.datetime.now()
    day = now.strftime("%Y-%m-%d")
    header = (
        f"{HEADER_TAG} {now.strftime('%Y-%m-%d %H:%M')}: the prompt cache had gone cold on a long thread, so "
        f"this conversation was rolled over to a fresh context to save cost. Nothing is lost: every word is in "
        f"the journal (memory/journal/{day}.jsonl and earlier days) and the thread was archived to the palace. "
        f"Before assuming anything about earlier work, palace_search or read the journal; the daily log in the "
        f"system prompt holds the milestones. Carried below: the last {len(kept)} exchange(s) verbatim "
        f"(tool calls and results are not carried)."
    )
    if summary:
        header += f"\n\nEarlier in the thread (extractive summary):\n{summary}"
    recall = corridor_recall.strip() if isinstance(corridor_recall, str) else ""
    if recall:
        header += ("\n\nPalace corridor recall (where the earlier work lives; "
                   f"verify before relying on it):\n{_cap_text(recall, CORRIDOR_RECALL_MAX_CHARS)}")
    carry = []
    for idx, (u, a) in enumerate(kept):
        blocks = [{"type": "text", "text": header}] if idx == 0 else []
        blocks.append({"type": "text", "text": _veil(_cap(u))})
        carry.append({"role": "user", "content": blocks})
        carry.append({"role": "assistant", "content": [{"type": "text", "text": _veil(_cap(a))}]})
    return carry


def archive_async(channel_id: str, messages: list) -> None:
    """Archive the rolled-off thread to the palace without blocking the turn."""
    try:
        from . import palace
        loop = asyncio.get_running_loop()
    except RuntimeError:
        log.warning('rollover archive skipped (channel=%s): no running event loop', channel_id)
        return
    except Exception as e:  # noqa: BLE001
        log.warning('rollover archive unavailable: %s', e)
        return

    async def _go():
        try:
            await palace.archive_conversation(channel_id, messages)
        except Exception as e:  # noqa: BLE001
            log.warning('rollover archive failed: %s', e)
    log.info('rollover archive scheduled (channel=%s, messages=%d)', channel_id, len(messages))
    loop.create_task(_go())


def daily_note(memory_dir, text: str) -> None:
    """Append a one-line note to the day's memory log. A mockish dir is refused."""
    try:
        from .pathguard import is_mockish_dir
        if is_mockish_dir(memory_dir):
            return
    except Exception:  # noqa: BLE001
        return
    try:
        p = Path(memory_dir) / f"{_dt.date.today().isoformat()}.md"
        with p.open("a", encoding="utf-8") as f:
            f.write(f"\n- **{_dt.datetime.now().strftime('%H:%M')}:** {text}\n")
    except Exception as e:  # noqa: BLE001
        log.warning('rollover daily_note failed: %s', e)
