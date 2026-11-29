"""THE HONEST ASKING — acceptance tests (written before the change).

Two wounds from the field, both on the approval card:
  1. Silence was reported to the mind as a refusal. A card nobody saw (page
     reloaded, second window, user away) timed out and the mind was told
     "denied", so it believed the human had said no.
  2. The card lived only in the turn's event stream. Reload the page mid-turn
     and the card was gone, though the gate was still waiting.
Fixes: the gate reports WHICH outcome happened; the pending gates are
listable, and the chat page re-renders any it has not shown.
Fail-closed is unchanged: only an explicit allow runs the command.
"""
import asyncio
from pathlib import Path

from harness import ui_approval

ROOT = Path(__file__).resolve().parent.parent


def _answer(verdict):
    async def emit(**ev):
        if ev["type"] == "approval_request":
            assert ui_approval.resolve(ev["approval_id"], verdict)
    return emit


async def _silent(**ev):
    return None


def test_outcome_allowed():
    assert asyncio.run(ui_approval.request_approval_outcome("rm x", "red", _answer(True))) == "allowed"


def test_outcome_denied():
    assert asyncio.run(ui_approval.request_approval_outcome("rm x", "red", _answer(False))) == "denied"


def test_outcome_timed_out_is_not_denied(monkeypatch):
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "0.002")
    assert asyncio.run(ui_approval.request_approval_outcome("rm x", "red", _silent)) == "timed_out"


def test_outcome_failed_on_broken_pipe():
    async def emit(**ev):
        raise RuntimeError("pipe gone")
    assert asyncio.run(ui_approval.request_approval_outcome("rm x", "red", emit)) == "failed"
    assert ui_approval.pending_count() == 0


def test_bool_wrapper_still_fail_closed(monkeypatch):
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "0.002")
    assert asyncio.run(ui_approval.request_approval("rm x", "red", _silent)) is False
    assert asyncio.run(ui_approval.request_approval("rm x", "red", _answer(True))) is True


def test_pending_lists_waiting_gates_and_clears():
    seen = {}

    async def emit(**ev):
        if ev["type"] == "approval_request":
            rows = ui_approval.pending()
            assert len(rows) == 1
            row = rows[0]
            assert row["approval_id"] == ev["approval_id"]
            assert row["command"] == "git push --force"
            assert row["tier"] == "red"
            assert isinstance(row["remaining_seconds"], int) and row["remaining_seconds"] > 0
            assert "timeout_minutes" in row
            seen["ok"] = True
            ui_approval.resolve(ev["approval_id"], False)

    asyncio.run(ui_approval.request_approval_outcome("git push --force", "red", emit))
    assert seen.get("ok")
    assert ui_approval.pending() == []


def test_pending_carries_no_future_or_loop():
    async def emit(**ev):
        if ev["type"] == "approval_request":
            import json
            json.dumps(ui_approval.pending())  # must be JSON-safe
            ui_approval.resolve(ev["approval_id"], False)
    asyncio.run(ui_approval.request_approval_outcome("rm x", "red", emit))


def test_tower_lists_pending_approvals():
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    r = app.test_client().get("/api/approvals")
    assert r.status_code == 200
    assert r.get_json() == {"pending": []}


def test_agent_tells_the_mind_silence_is_not_refusal():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "request_approval_outcome" in src
    assert "NOT a refusal" in src
    assert "the user declined" in src


def test_chat_page_recovers_pending_cards():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "/api/approvals" in html
    assert "recoverApprovalCards" in html


def test_recovery_runs_at_page_scope_not_per_message():
    # Review finding 2026-10-06: defined inside sendMsg(), recovery only ran
    # after the first message and stacked one more 5 s poller per send.
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    send_at = html.index("function sendMsg(")
    assert html.index("function recoverApprovalCards") < send_at
    assert html.index("var approvalCards") < send_at
    assert html.count("setInterval(recoverApprovalCards") == 1


def test_a_card_is_never_rendered_twice():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "if(approvalCards[ev.approval_id])return" in html.replace(" ", "")
