"""U2.1 (docs/SPEC_convoy4.md): /api/history carries each item's journal ts and id."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.journal import ConversationJournal  # noqa: E402
from tower.app import create_tower  # noqa: E402


def _agent():
    a = MagicMock()
    a._running_turns = set()
    root = Path(tempfile.mkdtemp(prefix="ae-ui2-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    a.memory.config_dir = str(root / "config")
    a.memory.memory_dir = str(root / "memory")
    a.journal = ConversationJournal(root / "memory")
    return a


def _history(a):
    r = create_tower(agent=a, scheduler=None).test_client().get("/api/history?channel=tower")
    assert r.status_code == 200
    return r.get_json()["history"]


def test_user_and_assistant_items_carry_journal_ts_and_id():
    a = _agent()
    u = a.journal.append("user", "hello", channel="tower", meta={"origin": "user"})
    m = a.journal.append("assistant", "hi there", channel="tower", meta={"turn": "t-1"})
    h = _history(a)
    assert [x["role"] for x in h] == ["user", "assistant"]
    assert h[0]["ts"] == u["ts"] and h[0]["id"] == u["id"]
    assert h[1]["ts"] == m["ts"] and h[1]["id"] == m["id"]


def test_markers_stay_unchanged():
    a = _agent()
    a.journal.append("user", "x", channel="tower")
    a.journal.append("event", "[context trimmed]", channel="tower", meta={"trim_count": 3})
    h = _history(a)
    marker = [x for x in h if x["role"] == "trim"][0]
    assert marker == {"role": "trim", "text": "3"}
