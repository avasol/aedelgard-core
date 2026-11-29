"""THE WAKINGS — one line per boot, so the body can say how often it restarted.

``harness/boot.py`` calls ``record()`` each time the mind is assembled. It appends
``{"at": <local ISO time>, "version": <running version>}`` to
``<data dir>/wakings.jsonl``, beside ``crier_state.json``: per machine, never in
``config/``, so it does not travel with the mind. The Status page reads the count
through ``GET /api/vitals`` (tower/status_routes.py).

Never raises: a body that cannot write this file still boots.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("aedelgard.wakings")

NAME = "wakings.jsonl"


def record(data_root, version: str = "") -> None:
    """Append this boot. Never raises."""
    try:
        row = {"at": datetime.now().isoformat(timespec="seconds"), "version": str(version or "")}
        with open(Path(data_root) / NAME, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except Exception:
        log.warning("wakings: could not record this boot", exc_info=True)


def since(data_root, days: int = 7, now: datetime | None = None) -> int:
    """How many boots were recorded in the last ``days`` days. A line that cannot
    be read is skipped. Never raises; 0 when there is no record."""
    try:
        text = (Path(data_root) / NAME).read_text(encoding="utf-8")
    except Exception:
        return 0
    cutoff = (now or datetime.now()) - timedelta(days=days)
    count = 0
    for line in text.splitlines():
        try:
            if datetime.fromisoformat(json.loads(line)["at"]) >= cutoff:
                count += 1
        except Exception:
            continue
    return count
