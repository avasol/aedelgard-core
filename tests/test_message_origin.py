"""THE CLEAR WINDOW, bug 1 — who spoke comes from the record, never guessed.

Finding (OpenAI's annotated mock of a live body window, 2026-10-24, roadmap
"THE CLEAR WINDOW"): a scheduler/system prompt (`[SYSTEM:...]`) renders under
the "you" badge. Cause, read in source: the journal stores only `role`, and a
scheduled turn enters through the same `Agent.respond()` as the human, so both
are journalled role="user" with no origin, and chat.html's addMsg() labels
every role==='user' bubble "you".

The cut (SPEC_activity_notifications N5, made visible):
  * Agent.respond() takes `origin: str = "user"` and stamps it into the user
    item's journal meta (`meta["origin"]`). Every call site that is NOT a
    human — the scheduler — passes origin="system".
  * /api/history emits `origin` on every user item: the stamped meta value
    when present; for LEGACY items with no stamp, "system" iff the text starts
    with "[SYSTEM:", else "user". Assistant items carry origin "mind".
  * chat.html paints a user item whose origin is "system" with a distinct
    "system" badge and class — never "you".
"""
from __future__ import annotations

import inspect
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.journal import ConversationJournal  # noqa: E402
from tower.app import create_tower  # noqa: E402

CHAT = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


def _agent_with_journal():
    a = MagicMock()
    a._running_turns = set()
    root = Path(tempfile.mkdtemp(prefix="ae-origin-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    a.memory.config_dir = str(root / "config")
    a.memory.memory_dir = str(root / "memory")
    a.journal = ConversationJournal(root / "memory")
    return a


def _history(a):
    r = create_tower(agent=a, scheduler=None).test_client().get(
        "/api/history?channel=tower")
    assert r.status_code == 200
    return r.get_json()["history"]


# ── the entry stamps the origin ────────────────────────────────────────────

def test_respond_accepts_origin_defaulting_to_user():
    from harness.agent import GaladrielAgent
    p = inspect.signature(GaladrielAgent.respond).parameters
    assert "origin" in p, "respond() must accept origin"
    assert p["origin"].default == "user"


def test_respond_stamps_origin_into_user_journal_meta():
    from harness.agent import GaladrielAgent
    src = inspect.getsource(GaladrielAgent)
    # the user item's meta carries the origin the caller declared
    assert re.search(r"_user_meta\s*=\s*\{[^}]*[\"']origin[\"']", src) or \
        re.search(r"_user_meta\[[\"']origin[\"']\]\s*=", src), \
        "the user journal meta must carry origin"


def test_scheduler_declares_its_turns_as_system():
    src = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")
    calls = re.findall(r"agent\.respond\((.*?)\)", src, flags=re.S)
    assert calls, "scheduler must call agent.respond"
    for c in calls:
        assert re.search(r"origin\s*=\s*[\"']system[\"']", c), \
            f"scheduler respond() call lacks origin='system': {c[:80]!r}"


# ── the history endpoint reports it ────────────────────────────────────────

def test_history_reports_stamped_origin():
    a = _agent_with_journal()
    a.journal.append("user", "Good morning, mind", channel="tower",
                     meta={"turn": "t1", "origin": "system"})
    a.journal.append("assistant", "Good morning", channel="tower",
                     meta={"turn": "t1"})
    a.journal.append("user", "hello", channel="tower",
                     meta={"turn": "t2", "origin": "user"})
    h = _history(a)
    users = [i for i in h if i["role"] == "user"]
    assert [u["origin"] for u in users] == ["system", "user"]
    asst = [i for i in h if i["role"] == "assistant"]
    assert asst and all(i["origin"] == "mind" for i in asst)


def test_history_infers_legacy_unstamped_items():
    a = _agent_with_journal()
    a.journal.append("user", "[SYSTEM:MORNING_ROUTINE] Good morning!",
                     channel="tower", meta={"turn": "t1"})
    a.journal.append("user", "what is [SYSTEM: anyway?", channel="tower",
                     meta={"turn": "t2"})
    a.journal.append("user", "plain words", channel="tower")
    users = [i for i in _history(a) if i["role"] == "user"]
    assert [u["origin"] for u in users] == ["system", "user", "user"]


def test_stamp_beats_inference():
    """A human who literally types "[SYSTEM:" is still the human."""
    a = _agent_with_journal()
    a.journal.append("user", "[SYSTEM:FAKE] typed by me", channel="tower",
                     meta={"turn": "t1", "origin": "user"})
    users = [i for i in _history(a) if i["role"] == "user"]
    assert users[0]["origin"] == "user"


# ── the window paints it ───────────────────────────────────────────────────

def _fn(name):
    m = re.search(r"function\s+" + name + r"\s*\(", CHAT)
    assert m, f"chat.html lacks function {name}"
    i = CHAT.index("{", m.end())
    depth = 0
    for j in range(i, len(CHAT)):
        depth += CHAT[j] == "{"
        depth -= CHAT[j] == "}"
        if depth == 0:
            return CHAT[i:j + 1]
    raise AssertionError("unbalanced")


def test_paint_item_uses_origin():
    body = _fn("paintItem")
    assert "origin" in body, "paintItem must read h.origin"
    assert re.search(r"[\"']system[\"']", body)


def test_add_msg_never_labels_system_as_you():
    body = _fn("addMsg")
    assert re.search(r"[\"']system[\"']", body), \
        "addMsg must have a distinct system badge"
    # the 'you' label must be gated on the user role, and system is not user
    assert re.search(r"role\s*===\s*[\"']user[\"']", body)


def test_system_bubble_has_its_own_style():
    assert re.search(r"\.msg\.system", CHAT), "a .msg.system style must exist"
