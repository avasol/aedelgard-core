"""Acceptance tests — THE READER'S DIGEST CARD (docs/SPEC_drone_brief_card.md)."""
import glob
import json
import os
import sys
from pathlib import Path

import pytest

from harness import drone_brief as db
from harness import drone_room as dr
from harness import drone_service as ds

from tests.test_drone_room import _job, _script, _call, _pytest_runner
from tests.test_drone_service import setup, _proj  # noqa: F401  (fixture)

A, B, C = "aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc"


def _rec(home, jid, text, at):
    return db.record(home, jid, user_text=text, system_text="s", tools=[],
                     sources=["brief"], composed_at=at)


# ── sources tell the truth ─────────────────────────────────────────────────

def test_run_job_uses_task_sources(tmp_path):
    chat = _script([_call("finish", {"summary": "x"})])
    job = _job(tmp_path, id=A)
    job["task_sources"] = ["brief"]
    dr.run_job(job, chat, _pytest_runner, tmp_path / "drone")
    assert db.load(tmp_path / "drone", A)["sources"] == [
        "brief", "protected", "test_cmd", "run_tests baseline"]


def _sources_after(setup, tmp_path, extra):
    data, _ = setup()
    ds.qualify(trial=False)
    proj = _proj(tmp_path)
    ds.dispatch(dict({"path": str(proj), "test_cmd": [sys.executable, "check_calc.py"],
                      "protected": ["check_calc.py"]}, **extra))
    files = glob.glob(str(data / "drone" / "jobs" / "*" / "brief.json"))
    assert len(files) == 1
    return json.loads(Path(files[0]).read_text(encoding="utf-8"))["sources"][:-3]


def test_dispatch_brief_only_says_brief(setup, tmp_path):
    assert _sources_after(setup, tmp_path, {"brief": {"goal": "g"}}) == ["brief"]


def test_dispatch_task_only_says_task(setup, tmp_path):
    assert _sources_after(setup, tmp_path, {"task": "Fix it."}) == ["task"]


def test_dispatch_both_says_both(setup, tmp_path):
    assert _sources_after(setup, tmp_path, {"task": "Fix it.", "brief": {"goal": "g"}}) == ["task", "brief"]


# ── recent() ───────────────────────────────────────────────────────────────

def test_recent_newest_first_with_goal(tmp_path):
    _rec(tmp_path, A, "goal=first thing\nfiles=a.py", "2026-10-25T10:00:00+00:00")
    _rec(tmp_path, B, "Fix it.\n\ngoal=second", "2026-10-25T12:00:00+00:00")
    _rec(tmp_path, C, "\n\nplain prose task\nmore", "2026-10-25T11:00:00+00:00")
    out = db.recent(tmp_path)
    assert [r["job_id"] for r in out] == [B, C, A]
    assert [r["goal"] for r in out] == ["second", "plain prose task", "first thing"]
    assert out[0]["sha256_short"] == db.load(tmp_path, B)["sha256_short"]
    assert out[0]["composed_at"] == "2026-10-25T12:00:00+00:00"
    assert set(out[0]) == {"job_id", "composed_at", "sha256_short", "goal"}


def test_recent_caps_goal(tmp_path):
    _rec(tmp_path, A, "goal=" + "x" * 300, "2026-10-25T10:00:00+00:00")
    g = db.recent(tmp_path)[0]["goal"]
    assert len(g) == 120 and g.endswith("…")


def test_recent_ignores_junk_and_limits(tmp_path):
    _rec(tmp_path, A, "goal=a", "2026-10-25T10:00:00+00:00")
    _rec(tmp_path, B, "goal=b", "2026-10-25T11:00:00+00:00")
    trial = tmp_path / "jobs" / "trial-123456789abc"
    trial.mkdir(parents=True)
    (trial / "brief.json").write_text(json.dumps({"text": "goal=t", "composed_at": "9"}))
    bad = tmp_path / "jobs" / "dddddddddddd"
    bad.mkdir(parents=True)
    (bad / "brief.json").write_text("{nope")
    assert [r["job_id"] for r in db.recent(tmp_path)] == [B, A]
    assert [r["job_id"] for r in db.recent(tmp_path, limit=1)] == [B]
    assert len(db.recent(tmp_path, limit=0)) == 1
    assert db.recent(tmp_path / "nowhere") == []


def test_service_recent_briefs(setup, tmp_path):
    data, _ = setup()
    assert ds.recent_briefs() == []
    _rec(data / "drone", A, "goal=a", "2026-10-25T10:00:00+00:00")
    assert ds.recent_briefs()[0]["job_id"] == A


# ── Tower ──────────────────────────────────────────────────────────────────

@pytest.fixture
def tower(setup):
    from tower.app import create_tower
    client = create_tower(agent=None, scheduler=None).test_client()
    data, _ = setup()
    return client, data / "drone"


def test_api_briefs(tower):
    client, home = tower
    assert client.get("/api/drone/briefs").get_json() == {"briefs": []}
    _rec(home, A, "goal=a", "2026-10-25T10:00:00+00:00")
    _rec(home, B, "goal=b", "2026-10-25T11:00:00+00:00")
    r = client.get("/api/drone/briefs?limit=1")
    assert r.status_code == 200 and [b["job_id"] for b in r.get_json()["briefs"]] == [B]
    assert client.get("/api/drone/briefs?limit=zzz").status_code == 200


def test_briefs_page(tower):
    client, home = tower
    r = client.get("/drone/briefs")
    assert r.status_code == 200 and b"No drone briefs yet." in r.data
    _rec(home, A, "goal=make <b>add</b> add", "2026-10-25T10:00:00+00:00")
    html = client.get("/drone/briefs").get_data(as_text=True)
    assert f'href="/drone/brief/{A}"' in html
    assert "&lt;b&gt;add&lt;/b&gt;" in html and "<b>add</b>" not in html


def test_card_page(tower):
    client, home = tower
    text = "goal=fix <script>alert(1)</script> & co\nfiles=a.py:1-9"
    rec = _rec(home, A, text, "2026-10-25T10:00:00+00:00")
    r = client.get(f"/drone/brief/{A}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "What the drone was told" in html
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in html
    assert 'id="briefText"' in html
    assert f'title="{rec["sha256"]}"' in html and rec["sha256_short"] in html
    assert 'datetime="2026-10-25T10:00:00+00:00"' in html
    assert rec["fixed"]["system_sha256"] in html and rec["fixed"]["tools_sha256"] in html
    assert "Never included: " + "; ".join(db.NEVER_INCLUDED) in html
    assert "Built from: brief" in html
    assert 'href="/drone/briefs"' in html
    # collapsed, not hidden
    assert '<details id="briefFixed"' in html and '<details id="briefFixed" open' not in html


def test_card_not_found_never_500(tower):
    client, _ = tower
    assert client.get("/drone/brief/ffffffffffff").status_code == 404
    assert client.get("/drone/brief/..%2F..%2Fetc").status_code == 404
    assert client.get("/drone/brief/NOTHEX123456").status_code == 404


def test_status_report_no_longer_links_briefs():
    # The link moved from the top bar to the Status report (THE QUIET WINDOW), and
    # left it on 2026-11-20 with the old shell: /drone/briefs is reachable by URL.
    app = (Path(__file__).resolve().parents[1] / "tower/app.py").read_text()
    assert "[briefs](/drone/briefs)" not in app
