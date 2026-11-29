"""THE RECALL LEDGER — which drawers the mind recalled, and for which turn.

Every palace search the mind makes becomes one compact, append-only record:
for which turn and channel it searched, what it asked, and the ids and places
of the drawers it was shown. Storage is JSONL, one file per UTC day, under
memory/recall/ — so the recalls ride the mind vault exactly like the cascade
ledger, the days and the journal do (the house-key decision, 2026-07-10: what
is mind, travels).

Deliberate boundaries:
  - IDS AND PLACES, NEVER BODIES: a hit keeps only id, wing, room, hall and
    distance. No drawer text, no preview, no source path. The ledger answers
    "which memory was recalled", never "what did it say" — the palace keeps
    the bodies, and it keeps them behind its own door.
  - The query is a head, never the whole prompt (_QUERY_CAP chars).
  - A hit without an id is dropped: an untraceable hit is no record at all.
  - Never raises: this is an audit surface. A full disk or a torn line must
    never cost the mind its recall.
  - One writer (palace.search, through the tool loop), readers lazily.
"""

import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("aedelgard.recall")

_QUERY_CAP = 200  # chars kept of the query — the head, never the whole prompt
_HITS_CAP = 20    # hits kept per record — the page the search actually saw
_HIT_KEYS = ("id", "wing", "room", "hall", "distance")


class RecallLedger:
    """Append-only, crash-tolerant store of what each turn recalled."""

    def __init__(self, memory_dir):
        self.dir = Path(memory_dir) / "recall"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.warning("recall: cannot create %s (%s)", self.dir, e)
        self._lock = threading.Lock()
        self._seq: dict = {}  # turn -> last seq issued (process-local)

    # ── writing ────────────────────────────────────────────────────────

    @staticmethod
    def _hit(hit) -> dict | None:
        """One stored hit: the keys above, nothing else. No id, no record."""
        if not isinstance(hit, dict):
            return None
        hid = hit.get("id")
        if not hid:
            return None
        return {key: hit.get(key) for key in _HIT_KEYS}

    @classmethod
    def _hits(cls, hits) -> list:
        """The first _HITS_CAP usable hits of a result page."""
        out: list = []
        try:
            for hit in hits or []:
                clean = cls._hit(hit)
                if clean is not None:
                    out.append(clean)
                if len(out) >= _HITS_CAP:
                    break
        except Exception as e:  # not iterable, a lying container, anything
            log.warning("recall: cannot read hits (%s)", e)
        return out

    def _last_seq(self, turn: str) -> int:
        """Highest seq already on disk for this turn, so a restart mid-turn
        keeps counting instead of issuing a second `1`."""
        try:
            return max((int(it.get("seq") or 0) for it in self.read_turn(turn)),
                       default=0)
        except Exception:
            return 0

    def record(self, *, turn: str, channel: str, query, hits) -> dict:
        """File one recall. Never raises into the tool loop's face — callers
        wrap us in try/except and the turn must survive regardless."""
        ts = datetime.now(timezone.utc).isoformat()
        item = {
            "ts": ts, "turn": str(turn), "channel": str(channel),
            "seq": 0, "query": str(query or "")[:_QUERY_CAP],
            "hits": self._hits(hits),
        }
        try:
            with self._lock:
                seq = self._seq.get(item["turn"])
                if seq is None:
                    seq = self._last_seq(item["turn"])
                seq += 1
                self._seq[item["turn"]] = seq
                item["seq"] = seq
                path = self.dir / f"{ts[:10]}.jsonl"
                with open(path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(item, ensure_ascii=False) + "\n")
                    f.flush()
        except Exception as e:
            log.warning("recall: cannot file record for turn %s (%s)",
                        item["turn"], e)
        return item

    # ── reading ────────────────────────────────────────────────────────

    def _read_file(self, path: Path) -> list:
        if not path.exists():
            return []
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            log.warning("recall: cannot read %s (%s)", path.name, e)
            return []
        items = []
        for ln in text.splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError:
                log.warning("recall: skipping torn line in %s", path.name)
                continue
            if isinstance(obj, dict):
                items.append(obj)
        return items

    def read_turn(self, turn: str) -> list:
        """All records for one turn, ordered by seq. A turn's records live in
        at most a couple of adjacent day files, so we scan newest-first and
        stop once a file after a hit yields nothing — bounded, not O(history).
        """
        want = str(turn)
        hits: list = []
        seen_any = False
        try:
            day_files = sorted(self.dir.glob("*.jsonl"), reverse=True)
        except OSError as e:  # a missing directory reads as empty
            log.warning("recall: cannot list %s (%s)", self.dir, e)
            return []
        for path in day_files:
            day_hits = [it for it in self._read_file(path)
                        if str(it.get("turn")) == want]
            if day_hits:
                hits.extend(day_hits)
                seen_any = True
            elif seen_any:
                break
        hits.sort(key=lambda i: i.get("seq", 0))
        return hits

    def recent(self, channel: str, days: int = 7, limit: int = 40) -> list:
        """One channel's records over the last N day files, newest first."""
        try:
            cap = int(limit)
        except (TypeError, ValueError):
            cap = 40
        if cap <= 0:
            return []
        out: list = []
        today = datetime.now(timezone.utc).date()
        for d in range(max(1, days)):
            path = self.dir / f"{(today - timedelta(days=d)).isoformat()}.jsonl"
            for it in reversed(self._read_file(path)):
                if str(it.get("channel")) != str(channel):
                    continue
                out.append(it)
                if len(out) >= cap:
                    return out
        return out
