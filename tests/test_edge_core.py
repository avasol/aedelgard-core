"""EDGE core (SPEC_edge.md §3, E1). Planner-written, protected.

The pure parts of the desk widget's server side: the Edge token, signed file
links, turn tracking, the push outbox, the widget trace, and approval outcomes
that every surface can read (an approval settled anywhere closes everywhere).
No Flask here; tower/edge.py wires these into routes.
"""
import asyncio
import base64
import json

import pytest

from harness import edge, ui_approval


# ── token ────────────────────────────────────────────────────────────

def test_new_token_is_long_random_urlsafe():
    a, b = edge.new_token(), edge.new_token()
    assert a != b
    assert len(a) >= 40
    assert all(c.isalnum() or c in "-_" for c in a)


@pytest.mark.parametrize("expected,supplied,ok", [
    ("abc" * 15, "abc" * 15, True),
    ("abc" * 15, "abd" * 15, False),
    ("abc" * 15, "", False),
    ("", "", False),            # no token configured: nothing matches
    ("", "anything", False),
    (None, None, False),
])
def test_token_ok(expected, supplied, ok):
    assert edge.token_ok(expected, supplied) is ok


# ── signed file links ────────────────────────────────────────────────

TOK = "t" * 43


def test_signed_link_round_trip():
    s = edge.sign_file(TOK, "sunrise.png", now=1000)
    assert "/" not in s and "?" not in s and TOK not in s
    assert edge.verify_file(TOK, s, now=1000 + 3600) == "sunrise.png"


def test_signed_link_expires_after_a_day():
    s = edge.sign_file(TOK, "a.png", now=1000)
    assert edge.verify_file(TOK, s, now=1000 + 86400 - 1) == "a.png"
    assert edge.verify_file(TOK, s, now=1000 + 86400 + 1) is None


def test_signed_link_tampered_or_other_token_refused():
    s = edge.sign_file(TOK, "a.png", now=1000)
    payload, mac = s.rsplit(".", 1)
    forged = base64.urlsafe_b64encode(json.dumps({"name": "b.png", "exp": 999999}).encode()).decode().rstrip("=")
    assert edge.verify_file(TOK, forged + "." + mac, now=1000) is None
    assert edge.verify_file(TOK, payload + "." + mac[:-2] + "AA", now=1000) is None
    assert edge.verify_file("u" * 43, s, now=1000) is None      # token replaced -> links void
    assert edge.verify_file("", s, now=1000) is None


@pytest.mark.parametrize("junk", ["", ".", "abc", "a.b.c.d", "%%%.%%%", "x" * 5000])
def test_signed_link_junk_refused(junk):
    assert edge.verify_file(TOK, junk, now=1000) is None


@pytest.mark.parametrize("bad", ["../x.png", "a/b.png", "a\\b.png", "", ".hidden", "..", "x" * 300])
def test_sign_refuses_path_parts(bad):
    with pytest.raises(ValueError):
        edge.sign_file(TOK, bad, now=1000)


# ── turn tracking (PROTOCOL v1.1 §3.9) ───────────────────────────────

def test_turns_view_none_before_first_turn():
    assert edge.TurnTracker().view() is None


def test_turns_begin_end_ack():
    t = edge.TurnTracker()
    a = t.begin()
    b = t.begin()
    assert b == a + 1
    v = t.view()
    assert v["latest"] == b and v["done"] == [] and v["unacked"] == []
    assert isinstance(v["epoch"], str) and len(v["epoch"]) >= 8
    assert t.ack(a) is False                     # still running
    t.end(a)
    assert t.view()["done"] == [a] and t.view()["unacked"] == [a]
    assert t.ack(a) is True
    assert t.view()["unacked"] == []
    assert t.ack(999) is False                   # unknown


def test_turns_keep_last_twenty_and_epochs_differ():
    t = edge.TurnTracker()
    for _ in range(30):
        t.end(t.begin())
    v = t.view()
    assert len(v["done"]) == 20 and v["done"][-1] == 30
    assert set(v["unacked"]) <= set(v["done"])
    assert edge.TurnTracker().epoch != t.epoch


# ── outbox ───────────────────────────────────────────────────────────

def test_outbox_fifo_with_titles_and_bound():
    o = edge.Outbox(limit=3)
    assert o.pop() is None
    o.push("one", title="Morning")
    o.push("two")
    assert o.pop() == {"type": "message", "message": "one", "title": "Morning"}
    assert o.pop() == {"type": "message", "message": "two", "title": ""}
    for i in range(5):
        o.push(str(i))
    assert [o.pop()["message"] for _ in range(3)] == ["2", "3", "4"]   # oldest dropped
    assert o.pop() is None


# ── trace (PROTOCOL v1.1 §3.10) ──────────────────────────────────────

def test_clean_trace_bounds_and_strips():
    data = {"boot": "b" * 100, "version": "1.3.44" * 10, "events": [
        {"ev": "turn", "id": 9, "ts": 1, "ok": True, "x": None},
        {"ev": "s", "msg": "m" * 1000, "nested": {"a": 1}, "list": [1], "recv": "spoof"},
        "not a dict",
        {("k" * 50): 1, "ev": "long key dropped"},
    ] + [{"ev": str(i)} for i in range(200)]}
    lines = edge.clean_trace(data, recv="2026-10-08T12:00:00")
    assert len(lines) <= 100
    rows = [json.loads(l) for l in lines]
    assert rows[0]["ev"] == "turn" and rows[0]["id"] == 9 and rows[0]["ok"] is True
    assert rows[0]["recv"] == "2026-10-08T12:00:00"
    assert len(rows[0]["boot"]) <= 40 and len(rows[0]["version"]) <= 20
    assert len(rows[1]["msg"]) <= 300
    assert "nested" not in rows[1] and "list" not in rows[1]
    assert rows[1]["recv"] == "2026-10-08T12:00:00"        # the widget cannot spoof it
    assert all(len(k) <= 40 for r in rows for k in r)
    assert all(len(r) <= 15 for r in rows)


def test_clean_trace_rejects_non_list():
    with pytest.raises(ValueError):
        edge.clean_trace({"events": "nope"}, recv="x")


def test_write_trace_caps_the_day(tmp_path):
    assert edge.write_trace(tmp_path, ['{"a":1}'], day="2026-10-08") == 1
    f = tmp_path / "2026-10-08.jsonl"
    assert f.read_text(encoding="utf-8") == '{"a":1}\n'
    f.write_bytes(b"x" * (5 * 1024 * 1024))
    assert edge.write_trace(tmp_path, ['{"a":2}'], day="2026-10-08") == 0


# ── approval outcomes every surface can read ─────────────────────────

def _answer(verdict):
    async def emit(**ev):
        if ev["type"] == "approval_request":
            assert ui_approval.resolve(ev["approval_id"], verdict)
    return emit


async def _silent(**ev):
    return None


def _closed_ids():
    return {c["id"]: c["outcome"] for c in ui_approval.closed()}


def test_closed_records_each_outcome(monkeypatch):
    seen = {}

    async def grab(**ev):
        if ev["type"] == "approval_request":
            seen["id"] = ev["approval_id"]
            ui_approval.resolve(ev["approval_id"], True)
    asyncio.run(ui_approval.request_approval_outcome("ls", "red", grab))
    assert _closed_ids()[seen["id"]] == "approved"

    async def deny(**ev):
        if ev["type"] == "approval_request":
            seen["id2"] = ev["approval_id"]
            ui_approval.resolve(ev["approval_id"], False)
    asyncio.run(ui_approval.request_approval_outcome("ls", "red", deny))
    assert _closed_ids()[seen["id2"]] == "denied"

    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "0.002")

    async def quiet(**ev):
        if ev["type"] == "approval_request":
            seen["id3"] = ev["approval_id"]
    asyncio.run(ui_approval.request_approval_outcome("ls", "red", quiet))
    assert _closed_ids()[seen["id3"]] == "timed_out"


def test_cancelled_gate_closes_as_answered_elsewhere():
    seen = {}

    async def emit(**ev):
        if ev["type"] == "approval_request":
            seen["id"] = ev["approval_id"]

    async def main():
        task = asyncio.ensure_future(ui_approval.request_approval_outcome("ls", "red", emit))
        await asyncio.sleep(0.05)
        assert any(p["approval_id"] == seen["id"] for p in ui_approval.pending())
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(main())
    assert ui_approval.pending_count() == 0
    assert _closed_ids()[seen["id"]] == "answered_elsewhere"


def test_closed_forgets_after_ten_minutes(monkeypatch):
    seen = {}

    async def grab(**ev):
        if ev["type"] == "approval_request":
            seen["id"] = ev["approval_id"]
            ui_approval.resolve(ev["approval_id"], True)
    asyncio.run(ui_approval.request_approval_outcome("ls", "red", grab))
    real = ui_approval.time.time
    monkeypatch.setattr(ui_approval.time, "time", lambda: real() + 601)
    assert seen["id"] not in _closed_ids()


def test_seen_marks_only_pending():
    seen = {}

    async def emit(**ev):
        if ev["type"] == "approval_request":
            seen["id"] = ev["approval_id"]
            assert ui_approval.mark_seen(ev["approval_id"]) is True
            assert ui_approval.mark_seen(ev["approval_id"]) is True   # idempotent
            ui_approval.resolve(ev["approval_id"], False)
    asyncio.run(ui_approval.request_approval_outcome("ls", "red", emit))
    assert ui_approval.mark_seen(seen["id"]) is False
    assert ui_approval.mark_seen("nope") is False


def test_widget_view_shapes():
    """pending as the widget reads it: [{id, command}] ; closed: [{id, outcome}]."""
    out = {}

    async def emit(**ev):
        if ev["type"] == "approval_request":
            out["pending"] = edge.approval_view()[0]
            ui_approval.resolve(ev["approval_id"], True)
    asyncio.run(ui_approval.request_approval_outcome("git push", "red", emit))
    p = out["pending"]
    assert p and p[-1]["command"] == "git push" and isinstance(p[-1]["id"], str)
    pending, closed = edge.approval_view()
    assert any(c["id"] == p[-1]["id"] and c["outcome"] == "approved" for c in closed)
