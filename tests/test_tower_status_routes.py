"""THE STATUS PAGE'S OWN ROUTES (tower/status_routes.py), read-only.

    GET /api/usage/recent   the newest calls from the lifetime ledger, one row each
    GET /api/vitals         how long this Tower has been up, what it runs, what it holds
"""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _tower(agent):
    from tower.app import create_tower
    app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture
def body(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    agent = MagicMock()
    agent.memory.config_dir = str(tmp_path / "config")
    agent.memory.memory_dir = str(tmp_path / "memory")
    agent.conversations = {"tower": [1, 2, 3], "steward": [1]}
    return agent, tmp_path / "memory"


def _ledger(mem, n):
    rows = [{"ts": f"2026-11-27T10:{i // 60:02d}:{i % 60:02d}", "model": "m", "provider": "p",
             "input": i, "cache_read": 0, "cache_write": 0, "output": 1} for i in range(n)]
    (mem / "cost_ledger.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_recent_serves_the_last_fifty_calls_newest_first(body):
    agent, mem = body
    _ledger(mem, 60)
    resp = _tower(agent).get("/api/usage/recent")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    calls = resp.get_json()["calls"]
    assert len(calls) == 50
    assert calls[0]["input"] == 59 and calls[-1]["input"] == 10


def test_recent_takes_n_caps_it_and_forgives_a_bad_one(body):
    agent, mem = body
    _ledger(mem, 250)
    tower = _tower(agent)
    assert len(tower.get("/api/usage/recent?n=5").get_json()["calls"]) == 5
    assert len(tower.get("/api/usage/recent?n=9999").get_json()["calls"]) == 200
    assert len(tower.get("/api/usage/recent?n=many").get_json()["calls"]) == 50
    assert len(tower.get("/api/usage/recent?n=-3").get_json()["calls"]) == 50


def test_recent_with_no_ledger_and_with_no_agent_is_an_empty_list(body):
    agent, _ = body
    assert _tower(agent).get("/api/usage/recent").get_json() == {"calls": []}
    resp = _tower(None).get("/api/usage/recent")
    assert resp.status_code == 200 and resp.get_json() == {"calls": []}


def test_vitals_say_how_long_what_version_and_what_is_held(body, monkeypatch):
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "9.9.1")
    agent, _ = body
    tower = _tower(agent)
    v = tower.get("/api/vitals").get_json()
    health = tower.get("/healthz").get_json()
    assert v["shell"] == "9.9.1" == health["shell"]
    assert v["mind"] == health["mind"]
    assert v["install"] == "source"
    assert v["threads"] == 2 and v["messages"] == 4
    assert isinstance(v["started_at"], float) and 0 <= v["uptime_s"] < 60


def test_vitals_uptime_counts_from_when_the_tower_was_made(body, monkeypatch):
    agent, _ = body
    tower = _tower(agent)
    first = tower.get("/api/vitals").get_json()
    import tower.status_routes as sr
    real = sr.time.time
    monkeypatch.setattr(sr.time, "time", lambda: real() + 3725)
    later = tower.get("/api/vitals").get_json()
    assert later["started_at"] == first["started_at"]
    assert 3725 <= later["uptime_s"] < 3785


def test_vitals_without_an_agent_hold_nothing_and_do_not_fail():
    resp = _tower(None).get("/api/vitals")
    assert resp.status_code == 200
    v = resp.get_json()
    assert v["threads"] == 0 and v["messages"] == 0 and v["uptime_s"] >= 0


def test_both_routes_only_read(body):
    agent, mem = body
    _ledger(mem, 3)
    tower = _tower(agent)                       # making a Tower lays down its own state files
    before = sorted(p.name for p in mem.parent.rglob("*"))
    tower.get("/api/usage/recent")
    tower.get("/api/vitals")
    assert sorted(p.name for p in mem.parent.rglob("*")) == before
    assert tower.post("/api/usage/recent").status_code == 405
    assert tower.post("/api/vitals").status_code == 405


# ── GET /api/whatsnew/log: the updates this Body has applied ─────────────────

def test_the_update_log_route_serves_applied_updates_newest_first(body):
    agent, mem = body
    rows = [{"version": "1.0.%d" % i, "applied_at": "2026-11-%02dT08:00:00" % (i + 1), "name": "release %d" % i,
             "lines": ["line %d" % i]} for i in range(3)]
    (mem.parent / "update_log.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    resp = _tower(agent).get("/api/whatsnew/log")
    assert resp.status_code == 200 and resp.headers["Cache-Control"] == "no-store"
    assert resp.get_json() == {"updates": rows[::-1]}


def test_the_update_log_route_is_empty_before_the_first_update_and_without_an_agent(body):
    agent, _ = body
    assert _tower(agent).get("/api/whatsnew/log").get_json() == {"updates": []}
    assert _tower(None).get("/api/whatsnew/log").get_json() == {"updates": []}
    assert _tower(agent).post("/api/whatsnew/log").status_code == 405


# ── GET /: the old home page is retired; the address lands on Status ─────────

def test_the_home_address_opens_the_shell_on_status(body):
    agent, _ = body
    resp = _tower(agent).get("/")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/chat#status")


def test_the_home_address_still_sends_a_keyless_body_to_setup():
    resp = _tower(None).get("/")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/setup")


def test_the_old_home_page_is_gone_and_nothing_renders_it():
    root = Path(__file__).resolve().parent.parent / "tower"
    assert not (root / "templates" / "index.html").exists()
    assert '"index.html"' not in (root / "app.py").read_text(encoding="utf-8")
    for page in sorted((root / "templates").glob("*.html")):
        html = page.read_text(encoding="utf-8")
        assert ">Tower</a>" not in html and ">Mind settings</a>" not in html, page.name


# ── restarts, and GET /api/status/problems: warnings and errors from the body log ──

def test_vitals_counts_the_restarts_of_the_last_seven_days(body):
    from datetime import datetime, timedelta
    agent, mem = body
    assert _tower(agent).get("/api/vitals").get_json()["restarts_7d"] is None      # no record kept yet
    now = datetime.now()
    rows = [{"at": (now - timedelta(days=d)).isoformat(timespec="seconds")} for d in (20, 5, 1, 0)]
    (mem.parent / "wakings.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert _tower(agent).get("/api/vitals").get_json()["restarts_7d"] == 2          # three boots: this one and two before
    assert _tower(None).get("/api/vitals").get_json()["restarts_7d"] is None


LOG = [
    "2026-11-27 09:00:01 [aedelgard.boot] INFO: starting",
    "2026-11-27 09:44:01 [aedelgard.palace] WARNING: the write queue is long",
    "  a continuation line that is not a record",
    "2026-11-27 10:00:00 [werkzeug] INFO: GET /api/usage 200",
    "2026-11-27 13:02:17 [aedelgard.agent] ERROR: provider refused api_key=sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
    "2026-11-27 13:05:00 [aedelgard.tower] CRITICAL: disk is full",
]


def test_problems_serves_warnings_and_errors_newest_first_and_redacted(body):
    agent, mem = body
    (mem.parent / "logs").mkdir()
    (mem.parent / "logs" / "body.log").write_text("\n".join(LOG) + "\n", encoding="utf-8")
    resp = _tower(agent).get("/api/status/problems")
    assert resp.status_code == 200 and resp.headers["Cache-Control"] == "no-store"
    got = resp.get_json()["problems"]
    assert [(p["when"], p["level"]) for p in got] == [
        ("2026-11-27 13:05:00", "CRITICAL"), ("2026-11-27 13:02:17", "ERROR"), ("2026-11-27 09:44:01", "WARNING")]
    assert got[0]["text"] == "aedelgard.tower: disk is full"
    assert "sk-ant-api03" not in json.dumps(got) and "provider refused" in got[1]["text"]


def test_problems_reads_the_plain_body_log_too_and_keeps_only_the_newest_twenty(body):
    agent, mem = body
    (mem.parent / "body.log").write_text(
        "".join("10:%02d:00 [a] WARNING: number %d\n" % (i, i) for i in range(30)), encoding="utf-8")
    got = _tower(agent).get("/api/status/problems").get_json()["problems"]
    assert len(got) == 20 and got[0] == {"when": "10:29:00", "level": "WARNING", "text": "a: number 29"}


def test_problems_is_empty_without_a_log_or_an_agent_and_only_reads(body):
    agent, _ = body
    assert _tower(agent).get("/api/status/problems").get_json() == {"problems": []}
    assert _tower(None).get("/api/status/problems").get_json() == {"problems": []}
    assert _tower(agent).post("/api/status/problems").status_code == 405
