"""THE TIDE, T1 — the record (docs/SPEC_tide.md)."""
import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from harness import drone_room as dr
from harness import drone_service as ds
from tests.test_drone_bell import _good, _wait_for
from tests.test_drone_room import _call, _job, _pytest_runner, _script
from tests.test_drone_service import _proj, setup  # noqa: F401

NOW = datetime(2026, 10, 26, 17, 0, 0, tzinfo=timezone.utc)


def _iso(sec_ago):
    return (NOW - timedelta(seconds=sec_ago)).isoformat()


def _run(jid, convoy=None, started=600, activity=None, steps=0, max_steps=40):
    e = {"id": jid, "model": "m1", "task": "t " + jid, "started_at": _iso(started),
         "convoy": convoy, "steps": steps, "max_steps": max_steps, "max_usd": 0.5}
    if activity is not None:
        e["last_activity_at"] = _iso(activity)
    return e


def _mk(jid, convoy=None, ended=60, started=600, verdict="pass", steps=18, max_steps=40):
    return {"id": jid, "model": "m1", "verdict": verdict, "steps": steps, "usd": 0.012,
            "convoy": convoy, "ended_at": _iso(ended), "started_at": _iso(started),
            "max_steps": max_steps, "text": "x", "summary": "secret"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("AEDELGARD_DRONE_STALL_S", raising=False)
    monkeypatch.delenv("AEDELGARD_CONVOY_DEADLINE_S", raising=False)
    yield
    with ds._running_lock:
        ds._running.clear()


LANE_KEYS = {"id", "convoy", "task", "state", "verdict", "steps", "max_steps", "usd",
             "started_at", "ended_at", "last_activity_at", "elapsed_s", "silent_s", "last_tool"}
GROUP_KEYS = {"convoy", "lanes", "counts", "total", "started_at", "elapsed_s",
              "first_ended_at", "hold_ends_at", "summary"}


def _tide():
    from harness import drone_tide
    return drone_tide


# ── T1.1 on_step ────────────────────────────────────────────────────────────

def test_on_step_reports_baseline_then_each_step(tmp_path):
    seen = []
    chat = _script([_call("replace_in_file", {"path": "pkg/calc.py", "old": "a - b", "new": "a + b"})],
                   [_call("run_tests", {})], [_call("finish", {"summary": "ok"})])
    r = dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone",
                   price=lambda u: 0.001, on_step=seen.append)
    assert r["verdict"] == "pass"
    assert [s["steps"] for s in seen] == [0, 1, 2, 3]
    assert [s["last_tool"] for s in seen] == ["run_tests", "replace_in_file", "run_tests", "finish"]
    assert all(s["max_steps"] == 10 for s in seen)
    assert seen[0]["usd"] == 0.0 and abs(seen[-1]["usd"] - 0.003) < 1e-9


def test_on_step_step_without_tool_call_reports_none(tmp_path):
    seen = []
    chat = _script([], [_call("finish", {"summary": "x"})])
    dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone", on_step=seen.append)
    assert [s["last_tool"] for s in seen] == ["run_tests", None, "finish"]


def test_on_step_exception_never_changes_the_verdict(tmp_path):
    def boom(info):
        raise RuntimeError("ui down")
    chat = _script([_call("replace_in_file", {"path": "pkg/calc.py", "old": "a - b", "new": "a + b"})],
                   [_call("finish", {"summary": "ok"})])
    r = dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone", on_step=boom)
    assert r["verdict"] == "pass" and r["steps"] == 2 and r["stop_reason"] == "finished"


# ── T1.2 ledger progress ────────────────────────────────────────────────────

def test_running_ledger_carries_limits_and_starts_at_zero(setup):
    data, _ = setup()
    ds._write_running_ledger("j1", "m1", "task", "c6", max_steps=40, max_usd=0.5)
    e = json.loads((data / "drone" / "running" / "j1.json").read_text())
    assert e["max_steps"] == 40 and e["max_usd"] == 0.5 and e["steps"] == 0
    assert e["last_activity_at"] == e["started_at"] and e["convoy"] == "c6"


def test_record_progress_updates_and_keeps_fields(setup):
    data, _ = setup()
    ds._write_running_ledger("j1", "m1", "task", "c6", max_steps=40, max_usd=0.5)
    before = json.loads((data / "drone" / "running" / "j1.json").read_text())
    ds.record_progress("j1", {"steps": 7, "usd": 0.02, "last_tool": "grep", "max_steps": 40})
    e = json.loads((data / "drone" / "running" / "j1.json").read_text())
    assert e["steps"] == 7 and e["usd"] == 0.02 and e["last_tool"] == "grep"
    assert e["started_at"] == before["started_at"] and e["convoy"] == "c6" and e["task"] == "task"
    assert e["last_activity_at"] >= before["last_activity_at"]
    assert not list((data / "drone" / "running").glob("*.tmp"))


def test_record_progress_never_creates_and_never_raises(setup):
    data, _ = setup()
    ds.record_progress("ghost", {"steps": 1})
    assert not (data / "drone" / "running" / "ghost.json").exists()
    ds.record_progress("ghost", None)  # garbage info: still no raise


def test_record_progress_unconfigured_is_a_noop():
    ds.configure(None, lambda s: None)
    ds.record_progress("j1", {"steps": 1})


def test_background_job_reports_progress_and_marker_keeps_limits(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    gate, seen_ledger = threading.Event(), {}

    def fake(job, *a, on_step=None, **k):
        on_step({"steps": 3, "max_steps": job["max_steps"], "usd": 0.01, "last_tool": "read_file"})
        p = data / "drone" / "running" / f"{job['id']}.json"
        seen_ledger.update(json.loads(p.read_text()))
        assert job.get("started_at")
        gate.wait(10)
        return {"verdict": "pass", "stop_reason": "finished", "steps": 3, "usd": 0.01, "id": job["id"]}

    monkeypatch.setattr(dr, "run_job", fake)
    ds.dispatch(_good(_proj(tmp_path), background=True, max_steps=25))
    assert _wait_for(lambda: seen_ledger)
    assert seen_ledger["steps"] == 3 and seen_ledger["last_tool"] == "read_file"
    assert seen_ledger["max_steps"] == 25
    gate.set()
    assert _wait_for(lambda: list((data / "drone" / "done").glob("*.json")))
    m = json.loads(next((data / "drone" / "done").glob("*.json")).read_text())
    assert m["max_steps"] == 25 and m["started_at"]


# ── T1.3 snapshot ───────────────────────────────────────────────────────────

def test_empty_snapshot_shape():
    s = _tide().snapshot([], [], now=NOW)
    assert set(s) == {"now", "at_work", "stalled", "stall_s", "deadline_s", "groups"}
    assert s["at_work"] == 0 and s["stalled"] == 0 and s["groups"] == []
    assert s["stall_s"] == 900 and s["deadline_s"] == 2700


def test_running_vs_stalled_by_last_activity():
    s = _tide().snapshot([_run("a", activity=9), _run("b", activity=901)], [], now=NOW)
    lanes = {l["id"]: l for g in s["groups"] for l in g["lanes"]}
    assert lanes["a"]["state"] == "running" and lanes["a"]["silent_s"] == 9
    assert lanes["b"]["state"] == "stalled" and lanes["b"]["silent_s"] == 901
    assert lanes["a"]["elapsed_s"] == 600
    assert s["at_work"] == 2 and s["stalled"] == 1
    for l in lanes.values():
        assert set(l) == LANE_KEYS


def test_missing_activity_falls_back_to_started_at_and_env_threshold(monkeypatch):
    monkeypatch.setenv("AEDELGARD_DRONE_STALL_S", "300")
    s = _tide().snapshot([_run("a", started=301)], [], now=NOW)
    lane = s["groups"][0]["lanes"][0]
    assert lane["state"] == "stalled" and lane["silent_s"] == 301 and s["stall_s"] == 300


def test_marker_states_from_where_and_phase():
    ms = [(_mk("f"), "done"), (_mk("i"), "inflight"), (_mk("r"), "inflight"),
          (_mk("d"), "delivered"), (_mk("w"), "done")]
    s = _tide().snapshot([], ms, now=NOW, phases={"r": "reviewing", "w": "waiting_user"})
    st = {l["id"]: l["state"] for g in s["groups"] for l in g["lanes"]}
    assert st == {"f": "finished", "i": "finished", "r": "reviewing", "d": "done", "w": "done"}
    lane = s["groups"][0]["lanes"][0]
    assert lane["verdict"] == "pass" and lane["elapsed_s"] == 540 and lane["silent_s"] is None
    assert "secret" not in json.dumps(s)


def test_marker_wins_over_a_stale_running_entry():
    s = _tide().snapshot([_run("a")], [(_mk("a"), "done")], now=NOW)
    lanes = [l for g in s["groups"] for l in g["lanes"]]
    assert len(lanes) == 1 and lanes[0]["state"] == "finished" and s["at_work"] == 0


def test_delivered_lingers_then_leaves_unless_convoy_active():
    old = (_mk("old", ended=901), "delivered")
    s = _tide().snapshot([], [old, (_mk("new", ended=60), "delivered")], now=NOW)
    assert [l["id"] for g in s["groups"] for l in g["lanes"]] == ["new"]
    s = _tide().snapshot([_run("x", convoy="c6", activity=5)],
                         [(_mk("old", convoy="c6", ended=1200), "delivered")], now=NOW)
    assert {l["id"] for g in s["groups"] for l in g["lanes"]} == {"x", "old"}


def test_convoy_group_counts_hold_and_summary():
    s = _tide().snapshot(
        [_run("a", "c6", started=1682, activity=9, steps=22), _run("b", "c6", started=1600, activity=840 + 61)],
        [(_mk("c", "c6", ended=300, started=1500), "done")], now=NOW)
    g = s["groups"][0]
    assert set(g) == GROUP_KEYS
    assert g["convoy"] == "c6" and g["total"] == 3
    assert g["counts"] == {"running": 1, "stalled": 1, "finished": 1, "reviewing": 0, "done": 0}
    assert g["started_at"] == _iso(1682) and g["elapsed_s"] == 1682
    assert g["first_ended_at"] == _iso(300)
    assert g["hold_ends_at"] == (NOW - timedelta(seconds=300) + timedelta(seconds=2700)).isoformat()
    assert g["summary"] == "Convoy c6 · 1 of 3 finished · 1 stalled"
    assert [l["id"] for l in g["lanes"]] == ["a", "b", "c"]


def test_hold_only_while_convoy_has_work_and_review_in_summary():
    s = _tide().snapshot([], [(_mk("a", "c6"), "inflight"), (_mk("b", "c6"), "done")],
                         now=NOW, phases={"a": "reviewing"})
    g = s["groups"][0]
    assert g["hold_ends_at"] is None
    assert g["summary"] == "Convoy c6 · 2 of 2 finished · 1 under review"


def test_solo_groups_and_order_active_first():
    s = _tide().snapshot([_run("solo", activity=3, steps=4, max_steps=40)],
                         [(_mk("x"), "done")], now=NOW)
    assert [g["lanes"][0]["id"] for g in s["groups"]] == ["solo", "x"]
    g = s["groups"][0]
    assert g["convoy"] is None and g["hold_ends_at"] is None
    assert g["summary"] == "solo · running · step 4/40"
    s = _tide().snapshot([dict(_run("old"), max_steps=None)], [], now=NOW)
    assert s["groups"][0]["summary"] == "old · running · step 0"


def test_garbage_times_are_missing_not_crashes():
    e = dict(_run("a"), started_at="nonsense", last_activity_at=None)
    s = _tide().snapshot([e], [({"id": "m", "verdict": "pass", "ended_at": "?"}, "done")], now=NOW)
    lanes = {l["id"]: l for g in s["groups"] for l in g["lanes"]}
    assert lanes["a"]["elapsed_s"] is None and lanes["m"]["elapsed_s"] is None
    assert lanes["m"]["steps"] == 0 and lanes["m"]["max_steps"] is None


def test_read_from_disk_skips_junk(tmp_path):
    root = tmp_path
    (root / "drone" / "running").mkdir(parents=True)
    (root / "drone" / "done" / "delivered").mkdir(parents=True)
    (root / "drone" / "done" / "inflight").mkdir(parents=True)
    (root / "drone" / "running" / "a.json").write_text(json.dumps(_run("a", "c6", activity=5)))
    (root / "drone" / "running" / "bad.json").write_text("{nope")
    (root / "drone" / "done" / "b.json").write_text(json.dumps(_mk("b", "c6")))
    (root / "drone" / "done" / "inflight" / "c.json").write_text(json.dumps(_mk("c", "c6")))
    s = _tide().read(str(root), now=NOW, phases={"c": "reviewing"})
    st = {l["id"]: l["state"] for g in s["groups"] for l in g["lanes"]}
    assert st == {"a": "running", "b": "finished", "c": "reviewing"}


def test_read_missing_dirs_is_empty(tmp_path):
    s = _tide().read(str(tmp_path / "none"), now=NOW)
    assert s["groups"] == [] and s["at_work"] == 0


# ── T1.4 surface ────────────────────────────────────────────────────────────

def test_service_tide_unconfigured_is_empty():
    ds.configure(None, lambda s: None)
    s = ds.tide()
    assert s["groups"] == [] and s["at_work"] == 0


def test_service_tide_reads_the_data_root(setup):
    data, _ = setup()
    ds._write_running_ledger("j1", "m1", "task", "c6", max_steps=40, max_usd=0.5)
    s = ds.tide()
    assert s["at_work"] == 1 and s["groups"][0]["lanes"][0]["id"] == "j1"


def test_api_tide_200_and_never_500(monkeypatch):
    from tower.app import create_tower
    client = create_tower(agent=None, scheduler=None).test_client()
    r = client.get("/api/drone/tide")
    assert r.status_code == 200 and "groups" in r.get_json()

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(ds, "tide", boom)
    r = client.get("/api/drone/tide")
    assert r.status_code == 200
    assert r.get_json() == {"at_work": 0, "stalled": 0, "groups": []}
