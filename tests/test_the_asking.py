"""THE ASKING (v0.24.0) — in-chat red-tier approval.

The windowed body's console gate spoke to a TTY that never exists in the
packaged app: red-tier commands silently auto-denied into a log nobody
reads ("present, careful, and speaking into a void" — 2026-07-31). These
tests pin the chat-UI surface: broker semantics (explicit allow only,
fail-closed timeout, thread-safe resolve, event emission, cleanup) and
the structural seams in agent.py and chat.html.
"""
import asyncio
from pathlib import Path

from harness import ui_approval

ROOT = Path(__file__).resolve().parent.parent


def _collector(events):
    async def emit(**ev):
        events.append(ev)
    return emit


# ── broker semantics ───────────────────────────────────────────────

def test_explicit_allow_runs():
    events = []

    async def emit(**ev):
        events.append(ev)
        if ev["type"] == "approval_request":
            assert ui_approval.resolve(ev["approval_id"], True)

    ok = asyncio.run(ui_approval.request_approval("rm -rf /tmp/x", "red", emit))
    assert ok is True
    resolved = [e for e in events if e["type"] == "approval_resolved"]
    assert resolved and resolved[0]["allowed"] is True
    assert resolved[0]["timed_out"] is False
    assert ui_approval.pending_count() == 0


def test_explicit_deny_blocks():
    events = []

    async def emit(**ev):
        events.append(ev)
        if ev["type"] == "approval_request":
            assert ui_approval.resolve(ev["approval_id"], False)

    ok = asyncio.run(ui_approval.request_approval("sudo rm -rf /", "red", emit))
    assert ok is False
    resolved = [e for e in events if e["type"] == "approval_resolved"]
    assert resolved and resolved[0]["allowed"] is False
    assert ui_approval.pending_count() == 0


def test_unanswered_times_out_to_deny(monkeypatch):
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "0.002")  # ~0.12s
    events = []
    ok = asyncio.run(ui_approval.request_approval(
        "git push --force", "red", _collector(events)))
    assert ok is False  # fail-closed: silence is a no
    resolved = [e for e in events if e["type"] == "approval_resolved"]
    assert resolved and resolved[0]["timed_out"] is True
    assert ui_approval.pending_count() == 0


def test_resolve_unknown_id_is_refused():
    assert ui_approval.resolve("no-such-approval", True) is False


def test_broken_pipe_fails_closed_without_raising():
    async def emit(**ev):
        raise RuntimeError("pipe gone")

    ok = asyncio.run(ui_approval.request_approval("rm x", "red", emit))
    assert ok is False
    assert ui_approval.pending_count() == 0


def test_timeout_knob_rejects_nonsense(monkeypatch):
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "banana")
    assert ui_approval.timeout_minutes() == ui_approval.DEFAULT_TIMEOUT_MINUTES
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "-5")
    assert ui_approval.timeout_minutes() == ui_approval.DEFAULT_TIMEOUT_MINUTES


# ── structural seams: the routing and the card must stay wired ────

def test_agent_asks_where_the_human_is():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    # UI surface consulted when a progress pipe exists…
    assert ("ui_approval.request_approval" in src
            or "ui_approval.ask_everywhere" in src)  # SPEC_convoy5 A1.7
    # …and the console gate remains the fallback, blocked-by-default last.
    assert "no approval callback" in src or "approval_callback" in src


def test_chat_template_carries_the_asking():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(
        encoding="utf-8")
    for seam in ("approval_request", "approval_resolved",
                 "renderApprovalCard", "settleApprovalCard",
                 "/api/approval/", "approval-card"):
        assert seam in html, f"chat.html lost THE ASKING seam: {seam}"


def test_tower_exposes_approval_endpoint():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert '/api/approval/<approval_id>' in src
    assert "ui_approval.resolve" in src
