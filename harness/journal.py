"""THE JOURNAL — append-only conversation history.

Every conversation item, on every face (Tower chat, Discord, scheduler wake),
becomes an immutable, content-hashed artifact the instant it passes through
the harness. Storage is append-only JSONL, one file per UTC day, living under
memory/journal/ — so it rides the existing mind-vault export policy unchanged
and is human-readable forever.

The sync rationale (the design turn of 2026-07-07): an append-only set of
immutable items is a grow-only set. Union by id, order by timestamp — two
bodies on one key cannot conflict, their histories interleave. The entire
"perfect sync" science exists to handle mutation; the journal simply has none.
"""

import hashlib
import json
import logging
from .redact import redact_text as _veil_text  # THE VEIL (inbound)
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("aedelgard.journal")


_ts_lock = threading.Lock()
_last_ts = ""

# Roles an item may carry — used to disambiguate the two append() call idioms.
_ROLES = frozenset({"user", "assistant", "system", "tool", "event"})
_MISSING = object()


def _monotonic_ts() -> str:
    """UTC ISO timestamp, STRICTLY increasing within this process (2026-09-30).
    Two appends inside one clock tick used to share a ts, and items_since()'s
    strict 'newer than cursor' then skipped the second - the latent seam of the
    per-item sync this cursor exists for. On a tie, bump by one microsecond.
    Fixed microsecond precision keeps string order == time order."""
    global _last_ts
    with _ts_lock:
        ts = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        if ts <= _last_ts:
            ts = (datetime.fromisoformat(_last_ts) + timedelta(microseconds=1)).isoformat(
                timespec="microseconds")
        _last_ts = ts
        return ts


class ConversationJournal:
    """Append-only, crash-tolerant conversation item store."""

    def __init__(self, memory_dir):
        d = Path(memory_dir)
        # Callers hand us either the memory root or the journal dir itself.
        self.dir = d if d.name == "journal" else d / "journal"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # ── writing ────────────────────────────────────────────────────────

    @staticmethod
    def _item_id(ts: str, channel: str, role: str, content: str) -> str:
        raw = f"{ts}|{channel}|{role}|{content}".encode("utf-8", "replace")
        return hashlib.sha256(raw).hexdigest()[:16]

    def append(self, role: str, content=None, channel=_MISSING,
               meta: dict | None = None) -> dict:
        """File one conversation item. Non-string content (multimodal lists)
        is stored as its JSON rendering — verbatim enough to be history.

        Two positional idioms are honoured: the repo's (role, content,
        channel="…") and a channel-first (channel, role, content) triple. The
        shift happens only when the third argument arrives positionally AND the
        middle one names a role, so no ordinary call can be misread.
        """
        if (channel is not _MISSING and isinstance(content, str)
                and content in _ROLES and role not in _ROLES):
            role, content, channel = content, channel, role
        if channel is _MISSING:
            channel = "default"
        if not isinstance(content, str):
            try:
                content = json.dumps(content, ensure_ascii=False, default=str)
            except Exception:
                content = str(content)
        # THE VEIL (inbound): the journal is a disk sink — a secret in the
        # user's own text (or a provider reply) must never be filed verbatim.
        try:
            content, _vh = _veil_text(content)
            if _vh:
                log.warning("veil(journal): redacted %d secret(s)", len(_vh))
        except Exception:
            pass
        ts = _monotonic_ts()
        item = {
            "id": self._item_id(ts, channel, role, content),
            "ts": ts,
            "channel": str(channel),
            "role": role,
            "content": content,
        }
        if meta:
            item["meta"] = meta
        # THE STAMPED THREAD (v0.21.2): write-time truth over mine-time
        # guess. The open corridor is stamped on the item as it is written;
        # a drifting mind writes unstamped entries. Best-effort — the
        # journal must never fail on a compass hiccup.
        try:
            from .compass import current as _corridor_now
            _c = _corridor_now()
            if _c and _c.get("slug"):
                item["corridor"] = _c["slug"]
        except Exception:
            pass
        # THE MIND STAMP (P2): the same write-time truth for the Mind version
        # that produced this item. Best-effort — a missing .version must never
        # break the append, and legacy lines simply carry no stamp.
        try:
            from .crier import current_mind_version as _mv_now
            _mv = _mv_now()
            if _mv:
                item["mind_version"] = _mv
        except Exception:
            pass
        path = self.dir / f"{ts[:10]}.jsonl"
        line = json.dumps(item, ensure_ascii=False)
        with self._lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()
        return item

    # ── reading ────────────────────────────────────────────────────────

    def read_day(self, day: str) -> list:
        """Items for one 'YYYY-MM-DD' day. A torn tail line from a crash is
        skipped with a warning — the artifact before it is intact."""
        path = self.dir / f"{day}.jsonl"
        if not path.exists():
            return []
        items = []
        for ln in path.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                items.append(json.loads(ln))
            except json.JSONDecodeError:
                log.warning("journal: skipping corrupt line in %s", path.name)
        return items

    def search(self, query: str, limit: int | None = None) -> list:
        """Lexical scan for `query` across every day-file, newest day first.

        The verbatim fallback behind palace recall: a case-insensitive substring
        match on `content` only, so legacy lines (written before any stamp
        existed) match exactly as they always did. Never raises."""
        needle = (query or "").strip().lower()
        if not needle:
            return []
        out = []
        for path in sorted(self.dir.glob("*.jsonl"), reverse=True):
            for it in self.read_day(path.stem):
                if needle in str(it.get("content") or "").lower():
                    out.append(it)
                    if limit and len(out) >= limit:
                        return out
        return out

    def items_since(self, cursor_ts: str | None = None,
                    limit: int | None = None) -> list:
        """All items strictly newer than cursor_ts, oldest first. This is the
        push half of a future per-item sync: 'everything after my cursor'."""
        out = []
        for path in sorted(self.dir.glob("*.jsonl")):
            for it in self.read_day(path.stem):
                if cursor_ts is None or it.get("ts", "") > cursor_ts:
                    out.append(it)
        out.sort(key=lambda i: i.get("ts", ""))
        return out[:limit] if limit else out

    # ── the sync algebra ───────────────────────────────────────────────

    @staticmethod
    def merge(a: list, b: list) -> list:
        """Union two item lists by id, ordered by ts. This four-liner is the
        entire conflict story of an append-only mind: there isn't one."""
        seen, out = set(), []
        for it in sorted(list(a) + list(b), key=lambda i: i.get("ts", "")):
            if it.get("id") in seen:
                continue
            seen.add(it.get("id"))
            out.append(it)
        return out
