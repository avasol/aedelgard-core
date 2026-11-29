"""THE REMEMBERED HANDS — the cascade ledger.

Every tool call the mind makes becomes one compact, append-only record:
what was attempted, on which turn, how long it took, whether it worked.
Storage is JSONL, one file per UTC day, under memory/cascade/ — so the
deeds ride the mind vault exactly like the days and the journal do (the
house-key decision, 2026-07-10: what is mind, travels).

Deliberate boundaries:
  - HEADS, never bodies: input/result are hard-capped (_CAP chars). The
    audit answers "what was attempted and did it succeed" — full outputs,
    if they mattered, were filed to the palace by the mind itself.
  - Never enters the prompt: this is a human audit surface, not agent
    memory. Zero tokens, ever.
  - One writer (the agent's tool loop), one reader (the Tower, lazily).
"""

import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("aedelgard.cascade")

_CAP = 512  # chars kept of input/result — the head, never the body


class CascadeLedger:
    """Append-only, crash-tolerant tool-action store."""

    def __init__(self, memory_dir):
        self.dir = Path(memory_dir) / "cascade"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seq: dict = {}  # turn -> last seq issued (process-local)

    # ── writing ────────────────────────────────────────────────────────

    @staticmethod
    def _head(s, cap: int = _CAP) -> str:
        s = "" if s is None else str(s)
        return s if len(s) <= cap else s[:cap] + "…"

    def record(self, *, turn: str, channel: str, tool: str,
               tool_input, result, ms: float, ok: bool = True) -> dict:
        """File one tool action. Never raises into the tool loop's face —
        callers wrap us in try/except and the loop must survive regardless."""
        ts = datetime.now(timezone.utc).isoformat()
        with self._lock:
            seq = self._seq.get(turn, 0) + 1
            self._seq[turn] = seq
            item = {
                "ts": ts, "turn": str(turn), "channel": str(channel),
                "seq": seq, "tool": str(tool),
                "in": self._head(tool_input), "out": self._head(result),
                "ms": int(ms), "ok": bool(ok),
            }
            path = self.dir / f"{ts[:10]}.jsonl"
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
                f.flush()
        return item

    # ── reading ────────────────────────────────────────────────────────

    def _read_file(self, path: Path) -> list:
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
                log.warning("cascade: skipping corrupt line in %s", path.name)
        return items

    def read_turn(self, turn: str) -> list:
        """All records for one turn, ordered by seq. A turn's records live in
        at most a couple of adjacent day files, so we scan newest-first and
        stop once a file after a hit yields nothing — bounded, not O(history).
        """
        hits: list = []
        seen_any = False
        for path in sorted(self.dir.glob("*.jsonl"), reverse=True):
            day_hits = [it for it in self._read_file(path)
                        if it.get("turn") == turn]
            if day_hits:
                hits.extend(day_hits)
                seen_any = True
            elif seen_any:
                break
        hits.sort(key=lambda i: i.get("seq", 0))
        return hits

    def counts(self, days: int = 7, channel: str | None = None) -> dict:
        """{turn_id: action_count} over the last N day files — the cheap
        summary the UI fetches once to know which bubbles have hands."""
        out: dict = {}
        today = datetime.now(timezone.utc).date()
        for d in range(max(1, days)):
            path = self.dir / f"{(today - timedelta(days=d)).isoformat()}.jsonl"
            for it in self._read_file(path):
                if channel and it.get("channel") != channel:
                    continue
                t = it.get("turn")
                if t:
                    out[t] = out.get(t, 0) + 1
        return out
