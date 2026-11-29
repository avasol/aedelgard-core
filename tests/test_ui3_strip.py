"""U3.1–U3.3 (docs/SPEC_convoy5.md): the strip's data — present_body, history, done event."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import response_status as rs  # noqa: E402
from harness.journal import ConversationJournal  # noqa: E402
from tower.app import create_tower  # noqa: E402

STATUS = {"heading": "aedelgard", "model": "claude-x", "model_source": "measured",
          "context_tokens": 63525, "context_window": 1000000,
          "measured_at": None, "measurement": "usage"}


def _agent():
    a = MagicMock()
    a._running_turns = set()
    root = Path(tempfile.mkdtemp(prefix="ae-ui3-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    a.memory.config_dir = str(root / "config")
    a.memory.memory_dir = str(root / "memory")
    a.journal = ConversationJournal(root / "memory")
    a._response_receipts = {}
    return a


def test_present_body_drops_only_the_strip_line():
    reply = rs.Reply("the answer", dict(STATUS))
    full = rs.present(reply)
    body = rs.present_body(reply)
    assert full.startswith("🧭")
    assert body == "the answer"
    assert full.endswith(body)


def test_present_body_keeps_note_and_chip_in_order():
    st = dict(STATUS, heading_shift={"from": "a", "to": "b"})
    reply = rs.Reply("the answer", st)
    body = rs.present_body(reply, move="⏳ Your move")
    assert body.startswith("the answer")
    assert body.endswith("⏳ Your move")
    assert rs.shift_note(st) in body
    assert "🧭" not in body.split("\n")[0]


def test_present_body_unknown_status_equals_present():
    assert rs.present_body("plain text") == rs.present("plain text") == "plain text"
    assert rs.status_known("plain text") is False
    assert rs.status_known(rs.Reply("x", dict(STATUS))) is True


def _history(a):
    r = create_tower(agent=a, scheduler=None).test_client().get("/api/history?channel=tower")
    assert r.status_code == 200
    return r.get_json()["history"]


def test_history_item_with_receipt_carries_status_and_body():
    a = _agent()
    rs.remember(a, "known reply", dict(STATUS))
    a.journal.append("assistant", "known reply", channel="tower", meta={"turn": "t-1"})
    h = _history(a)[0]
    assert h["display_body"] == "known reply"
    assert h["status"]["context_tokens"] == 63525
    assert h["display_text"].startswith("🧭")  # unchanged for every other reader


def test_history_item_without_receipt_has_no_status():
    a = _agent()
    a.journal.append("assistant", "old reply", channel="tower", meta={"turn": "t-2"})
    h = _history(a)[0]
    assert h["display_body"] == "old reply"
    assert "status" not in h


def test_done_event_carries_body_status_and_actions():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    i = src.index('q.put({"type": "done"')
    block = src[i:i + 600]
    assert '"display_body"' in block
    assert '"status_known"' in block
    assert '"actions"' in block
