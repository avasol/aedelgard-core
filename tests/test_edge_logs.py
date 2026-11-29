"""EDGE Logs panel on the body (Edge Protocol §3.5). Planner-written, protected.

The widget's Inspect → Logs panel polls GET /api/edge/logs?cursor=<c> every 2 s
and expects {lines: [{time, text}], cursor, limit, possibly_skipped}. `time` is
epoch MICROseconds as a string (the widget divides by 1000), or "" when a line
carries no clock. A body has no systemd journal on Windows or Mac, so the source
is the body's own <data_root>/body.log and the cursor is a byte offset.
"""
import time
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from harness import edge as edge_core

TOK = "k" * 43
H = {"X-Edge-Token": TOK}


def _write(path, lines):
    path.write_text("".join(l + "\n" for l in lines), encoding="utf-8")


# ── the pure reader ──────────────────────────────────────────────────

def test_first_read_returns_the_tail_and_a_cursor(tmp_path):
    log = tmp_path / "body.log"
    _write(log, [f"10:00:{i % 60:02d} [aedelgard] INFO: line {i}" for i in range(150)])
    out = edge_core.log_tail(log, "")
    assert out["limit"] == 100
    assert len(out["lines"]) == 100
    assert out["lines"][-1]["text"].endswith("line 149")
    assert out["cursor"] == str(log.stat().st_size)
    assert out["possibly_skipped"] is False


def test_cursor_returns_only_new_lines(tmp_path):
    log = tmp_path / "body.log"
    _write(log, ["10:00:00 [a] INFO: old"])
    c = edge_core.log_tail(log, "")["cursor"]
    with log.open("a", encoding="utf-8") as f:
        f.write("10:00:01 [a] INFO: new one\n10:00:02 [a] INFO: new two\n")
    out = edge_core.log_tail(log, c)
    assert [l["text"] for l in out["lines"]] == ["10:00:01 [a] INFO: new one",
                                                 "10:00:02 [a] INFO: new two"]
    assert edge_core.log_tail(log, out["cursor"])["lines"] == []


def test_time_is_today_in_epoch_microseconds(tmp_path):
    log = tmp_path / "body.log"
    _write(log, ["12:34:56 [a] INFO: hi", "  Traceback continuation"])
    lines = edge_core.log_tail(log, "")["lines"]
    want = datetime.now().replace(hour=12, minute=34, second=56, microsecond=0)
    assert lines[0]["time"] == str(int(want.timestamp() * 1_000_000))
    assert lines[1]["time"] == ""


@pytest.mark.parametrize("bad", ["abc", "-1", "1" * 25, "12;rm"])
def test_bad_cursor_is_refused(tmp_path, bad):
    log = tmp_path / "body.log"
    _write(log, ["10:00:00 [a] INFO: x"])
    with pytest.raises(ValueError):
        edge_core.log_tail(log, bad)


def test_cursor_past_the_end_restarts_at_the_tail(tmp_path):
    """The log rotated or was truncated: show the tail again, never an error."""
    log = tmp_path / "body.log"
    _write(log, ["10:00:00 [a] INFO: after rotation"])
    out = edge_core.log_tail(log, "999999")
    assert [l["text"] for l in out["lines"]] == ["10:00:00 [a] INFO: after rotation"]


def test_a_flood_skips_ahead_and_says_so(tmp_path):
    log = tmp_path / "body.log"
    _write(log, ["10:00:00 [a] INFO: start"])
    c = edge_core.log_tail(log, "")["cursor"]
    with log.open("a", encoding="utf-8") as f:
        for i in range(5000):
            f.write(f"10:00:01 [a] INFO: flood {i} " + "x" * 80 + "\n")
    out = edge_core.log_tail(log, c)
    assert out["possibly_skipped"] is True
    assert len(out["lines"]) <= 100
    assert out["lines"][-1]["text"].startswith("10:00:01 [a] INFO: flood 4999")
    assert out["cursor"] == str(log.stat().st_size)


def test_secrets_ansi_and_own_polling_never_shown(tmp_path):
    log = tmp_path / "body.log"
    key = "sk-ant-api03-" + "A" * 90
    _write(log, [
        f"10:00:00 [a] INFO: using {key}",
        "10:00:01 [a] INFO: \x1b[31mred\x1b[0m",
        '10:00:02 [werkzeug] INFO: 10.0.3.219 - - "GET /api/edge/logs?cursor=5 HTTP/1.1" 200 -',
        "",
    ])
    texts = [l["text"] for l in edge_core.log_tail(log, "")["lines"]]
    assert all(key not in t for t in texts)
    assert any("REDACTED" in t for t in texts)
    assert "10:00:01 [a] INFO: red" in texts
    assert not any("/api/edge/" in t for t in texts)
    assert "" not in texts


def test_long_lines_are_cut(tmp_path):
    log = tmp_path / "body.log"
    _write(log, ["10:00:00 [a] INFO: " + "y" * 20000])
    assert len(edge_core.log_tail(log, "")["lines"][0]["text"]) <= 6000


def test_missing_log_is_empty_not_an_error(tmp_path):
    out = edge_core.log_tail(tmp_path / "nope.log", "")
    assert out["lines"] == [] and out["cursor"] == "0"


# ── the route ────────────────────────────────────────────────────────

@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    from tower.app import create_tower
    agent = MagicMock(conversations={})
    agent.memory.memory_dir = str(tmp_path / "memory")
    a = create_tower(agent=agent, scheduler=MagicMock(_loop=None))
    a.edge.saver = lambda tok: None
    a.edge.set_token(TOK)
    a.edge.data_root = tmp_path
    return a


def test_route_needs_the_token_and_stays_cors_readable(app):
    c = app.test_client()
    for headers in ({}, {"X-Edge-Token": "wrong"}):
        r = c.get("/api/edge/logs?cursor=", headers=headers)
        assert r.status_code == 403
        assert r.headers.get("Access-Control-Allow-Origin")


def test_route_preflight_is_open(app):
    r = app.test_client().open("/api/edge/logs", method="OPTIONS")
    assert r.status_code == 204
    assert "X-Edge-Token" in r.headers.get("Access-Control-Allow-Headers", "")


def test_route_serves_the_body_log(app, tmp_path):
    _write(tmp_path / "body.log", ["10:00:00 [aedelgard] INFO: hello from the body"])
    r = app.test_client().get("/api/edge/logs?cursor=", headers=H)
    assert r.status_code == 200
    assert r.headers.get("Cache-Control") == "no-store"
    j = r.get_json()
    assert j["lines"][-1]["text"] == "10:00:00 [aedelgard] INFO: hello from the body"
    assert j["cursor"] == str((tmp_path / "body.log").stat().st_size)


def test_route_bad_cursor_is_400_naming_the_cursor(app, tmp_path):
    _write(tmp_path / "body.log", ["x"])
    r = app.test_client().get("/api/edge/logs?cursor=abc", headers=H)
    assert r.status_code == 400
    assert "cursor" in r.get_json()["error"]
    assert r.headers.get("Access-Control-Allow-Origin")
