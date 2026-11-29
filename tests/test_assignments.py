"""N3c: drone assignments — conversation at dispatch, lifecycle persisted, projection served.
docs/SPEC_activity_notifications.md §N3c."""
import asyncio
import json
import threading

import pytest

from harness import assignments
from harness import task_lifecycle


ZERO = dict.fromkeys(("running", "queued", "result_ready", "reviewing",
                      "waiting_user", "interrupted", "completed"), 0)


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / "assignments"
    assignments.configure(r)
    yield r
    assignments.configure(None)


# ── the module ──────────────────────────────────────────────────────────────

def test_unconfigured_is_unavailable_and_fails_closed():
    assignments.configure(None)
    assert assignments.available() is False
    assert assignments.projection() == []
    na = assignments.next_action()
    assert na["state"] == "interrupted" and na["owner"] == "unknown"
    assert na["counts"] == ZERO
    assert assignments.open("j1", "c1") is False      # no store: never raises


def test_open_and_advance_persist_and_project(root):
    assert assignments.available() is True
    assert assignments.next_action()["state"] == "ready"
    assert assignments.open("j1", "chan-a") is True
    assert assignments.projection() == [{"id": "j1", "phase": "running"}]
    na = assignments.next_action()
    assert na["state"] == "working" and na["owner"] == "body"
    assert na["counts"]["running"] == 1
    # persisted, bound to the conversation
    assert task_lifecycle.TaskStore(root).snapshot("chan-a") == [{"id": "j1", "phase": "running"}]
    for phase in ("result_ready", "reviewing"):
        assert assignments.advance("j1", phase) is True
        assert assignments.next_action()["state"] == "working"
    assert assignments.advance("j1", "completed") is True
    assert assignments.next_action()["state"] == "completed"
    assert task_lifecycle.TaskStore(root).snapshot("chan-a") == [{"id": "j1", "phase": "completed"}]


def test_projection_exposes_only_id_and_phase(root):
    assignments.open("j1", "secret-channel-123")
    for item in assignments.projection():
        assert set(item) == {"id", "phase"}
    assert "secret-channel-123" not in json.dumps(assignments.next_action())


def test_projection_returns_copies(root):
    assignments.open("j1", "c")
    p = assignments.projection()
    p[0]["phase"] = "completed"
    p.append({"id": "x", "phase": "running"})
    assert assignments.projection() == [{"id": "j1", "phase": "running"}]


@pytest.mark.parametrize("conv", [None, "", 7])
def test_missing_conversation_is_stored_as_unknown(root, conv):
    assert assignments.open("j1", conv) is True
    assert task_lifecycle.TaskStore(root).snapshot("unknown") == [{"id": "j1", "phase": "running"}]


def test_advance_of_unopened_task_uses_unknown_conversation(root):
    assert assignments.advance("lost1", "result_ready") is True
    assert task_lifecycle.TaskStore(root).snapshot("unknown") == [{"id": "lost1", "phase": "result_ready"}]
    assert assignments.projection() == [{"id": "lost1", "phase": "result_ready"}]


def test_advance_keeps_the_original_conversation(root):
    assignments.open("j1", "chan-a")
    assignments.advance("j1", "reviewing")
    assert task_lifecycle.TaskStore(root).snapshot("chan-a") == [{"id": "j1", "phase": "reviewing"}]
    assert task_lifecycle.TaskStore(root).snapshot("unknown") == []


def test_invalid_phase_returns_false_and_never_raises(root):
    assignments.open("j1", "c")
    assert assignments.advance("j1", "verified") is False


def test_persistence_failure_fails_closed(root, monkeypatch):
    assignments.open("j1", "c")
    def boom(*a, **k):
        raise OSError("disk gone")
    monkeypatch.setattr(task_lifecycle.TaskStore, "put", boom)
    assert assignments.advance("j1", "reviewing") is False
    assert assignments.available() is False
    na = assignments.next_action()
    assert na["state"] == "interrupted" and na["owner"] == "unknown" and na["counts"] == ZERO


def test_reads_never_touch_disk_after_configure(root, monkeypatch):
    assignments.open("j1", "c")
    def boom(*a, **k):
        raise AssertionError("poll path touched disk")
    for name in ("snapshot", "recover", "_read", "put"):
        monkeypatch.setattr(task_lifecycle.TaskStore, name, boom, raising=False)
    monkeypatch.setattr(task_lifecycle.TaskStore, "records", boom, raising=False)
    assert assignments.projection() == [{"id": "j1", "phase": "running"}]
    assert assignments.next_action()["state"] == "working"


def test_configure_recovers_unfinished_and_drops_old_completed(tmp_path):
    r = tmp_path / "assignments"
    store = task_lifecycle.TaskStore(r)
    store.put("run1", "c", "running")
    store.put("rev1", "c", "reviewing")
    store.put("done1", "c", "completed")
    store.put("ask1", "c", "waiting_user")
    try:
        assignments.configure(r)
        proj = sorted(assignments.projection(), key=lambda t: t["id"])
        assert proj == [{"id": "ask1", "phase": "waiting_user"},
                        {"id": "rev1", "phase": "interrupted"},
                        {"id": "run1", "phase": "interrupted"}]
        assert assignments.next_action()["state"] == "interrupted"
        # recovery is persisted and conversation kept
        assert {"id": "run1", "phase": "interrupted"} in task_lifecycle.TaskStore(r).snapshot("c")
        # a recovered task resumes through the normal lifecycle
        assert assignments.advance("run1", "result_ready") is True
        assert assignments.advance("rev1", "completed") is True
    finally:
        assignments.configure(None)


def test_corrupt_store_at_configure_is_unavailable_and_preserved(tmp_path):
    r = tmp_path / "assignments"
    r.mkdir()
    bad = r / ("0" * 64 + ".json")
    bad.write_text("{not json")
    try:
        assignments.configure(r)            # must not raise
        assert assignments.available() is False
        assert assignments.next_action()["owner"] == "unknown"
        assert bad.read_text() == "{not json"
    finally:
        assignments.configure(None)


def test_concurrent_transitions_are_all_recorded(root):
    def work(i):
        assignments.open(f"j{i}", "c")
        assignments.advance(f"j{i}", "result_ready")
    threads = [threading.Thread(target=work, args=(i,)) for i in range(12)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert assignments.next_action()["counts"]["result_ready"] == 12
    assert len(task_lifecycle.TaskStore(root).snapshot("c")) == 12


# ── conversation capture at the trusted call site ───────────────────────────

def test_execute_tool_forwards_conversation_to_drone_dispatch(monkeypatch):
    from harness import tools, drone_service
    seen = {}
    def fake(inputs, conversation=None):
        seen["inputs"], seen["conversation"] = inputs, conversation
        return "ok"
    monkeypatch.setattr(drone_service, "dispatch", fake)
    monkeypatch.setattr(tools, "_shoulder_guard", lambda *a, **k: None)
    out = asyncio.run(tools.execute_tool("drone_dispatch", {"task": "t"}, conversation="chan-a"))
    assert out == "ok" and seen["conversation"] == "chan-a"
    asyncio.run(tools.execute_tool("drone_dispatch", {"task": "t"}))
    assert seen["conversation"] is None


def test_dispatch_forwards_conversation_to_inner(monkeypatch):
    from harness import drone_service
    seen = {}
    monkeypatch.setattr(drone_service, "_dispatch",
                        lambda inputs, conversation=None: seen.setdefault("c", conversation) or "x")
    drone_service.dispatch({"a": 1}, "chan-b")
    assert seen["c"] == "chan-b"
    seen.clear()
    drone_service.dispatch({"a": 1})                 # legacy call shape still works
    assert seen["c"] is None


def test_agent_passes_the_turns_channel_as_conversation(monkeypatch):
    from harness import agent as agent_mod
    seen = {}
    async def fake_execute(name, inputs, memory_manager=None, working_dir=None, conversation=None):
        seen["conversation"] = conversation
        return "done"
    monkeypatch.setattr(agent_mod, "execute_tool", fake_execute)
    a = object.__new__(agent_mod.GaladrielAgent)
    a.memory = None
    a.working_dir = None
    a._running_turns = {"t1"}
    a._running_channels = {"t1": "1476"}
    a._halted_turns = set()
    out = asyncio.run(a._execute_tool_haltable("t1", "drone_dispatch", {}))
    assert out == "done" and seen["conversation"] == "1476"


# ── lifecycle wiring: dispatch, marker, bell ────────────────────────────────

from tests.test_drone_service import _proj, setup  # noqa: E402,F401
from tests.test_drone_bell import _good, _blocking_run_job, _wait_for, _markers  # noqa: E402


def _phase(jid):
    return {t["id"]: t["phase"] for t in assignments.projection()}.get(jid)


def test_drone_configure_configures_assignments(setup):
    data, _ = setup()
    assert assignments.available() is True
    assert (data / "assignments").is_dir()


def test_background_dispatch_opens_then_marker_makes_result_ready(setup, tmp_path, monkeypatch):
    from harness import drone_room, drone_service as ds
    data, _ = setup()
    ds.qualify(trial=False)
    gate = threading.Event()
    monkeypatch.setattr(drone_room, "run_job", _blocking_run_job(gate))
    out = ds.dispatch(_good(_proj(tmp_path), background=True), "chan-z")
    jid = out.split("Drone job ")[1].split(" ")[0]
    assert _phase(jid) == "running"
    assert task_lifecycle.TaskStore(data / "assignments").snapshot("chan-z") == [{"id": jid, "phase": "running"}]
    gate.set()
    assert _wait_for(lambda: _phase(jid) == "result_ready")


def test_foreground_dispatch_records_nothing(setup, tmp_path):
    from harness import drone_service as ds
    setup()
    ds.qualify(trial=False)
    ds.dispatch(_good(_proj(tmp_path)), "chan-z")
    assert assignments.projection() == []


def test_watchdog_lost_job_becomes_result_ready(setup):
    from harness import drone_service as ds
    data, _ = setup()
    rd = data / "drone" / "running"; rd.mkdir(parents=True)
    (rd / "deadbeef00.json").write_text(json.dumps(
        {"id": "deadbeef00", "model": "m1", "task": "lost", "started_at": "2026-10-23T09:00:00+00:00"}))
    assert ds.sweep_lost_jobs() == ["deadbeef00"]
    assert _phase("deadbeef00") == "result_ready"


def _marker(data, jid):
    d = data / "drone" / "done"; d.mkdir(parents=True, exist_ok=True)
    (d / f"{jid}.json").write_text(json.dumps({"id": jid, "model": "m1", "verdict": "pass",
                                               "text": f"Drone verdict: pass for {jid}"}))


def test_bell_review_moves_reviewing_then_completed(setup):
    from harness.scheduler import Scheduler
    data, _ = setup()
    assignments.open("aaa111", "chan-a")
    assignments.advance("aaa111", "result_ready")
    _marker(data, "aaa111")
    phases = []

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            phases.append(_phase("aaa111"))
            return True

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=1))
    assert phases == ["reviewing"]
    assert _phase("aaa111") == "completed"
    assert task_lifecycle.TaskStore(data / "assignments").snapshot("chan-a") == [{"id": "aaa111", "phase": "completed"}]


def test_bell_failed_review_returns_to_result_ready(setup):
    from harness.scheduler import Scheduler
    data, _ = setup()
    assignments.open("bbb222", "chan-a")
    _marker(data, "bbb222")

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            return False

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=1))
    assert _phase("bbb222") == "result_ready"


def test_bell_raised_review_returns_to_result_ready(setup):
    from harness.scheduler import Scheduler
    data, _ = setup()
    assignments.open("ccc333", "chan-a")
    _marker(data, "ccc333")

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            raise RuntimeError("quota")

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=1))
    assert _phase("ccc333") == "result_ready"


def test_bell_unreadable_marker_settles_completed(setup):
    """F13: a corrupt marker quarantined to bad/ settles to completed so
    global assignments.next_action() is not permanently pinned to interrupted."""
    from harness.scheduler import Scheduler
    data, _ = setup()
    d = data / "drone" / "done"; d.mkdir(parents=True)
    (d / "broken99.json").write_text("{not json")

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            return True

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=1))
    assert _phase("broken99") == "completed"


def test_a_failing_assignment_store_never_breaks_the_bell(setup, monkeypatch):
    from harness.scheduler import Scheduler
    data, _ = setup()
    _marker(data, "ddd444")
    monkeypatch.setattr(task_lifecycle.TaskStore, "put",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    calls = []

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            calls.append(prompt)
            return True

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=1))
    assert len(calls) == 1
    assert (data / "drone" / "done" / "delivered" / "ddd444.json").exists()


# ── /api/activity ───────────────────────────────────────────────────────────

def _client():
    from tower.app import create_tower
    return create_tower(agent=None, scheduler=None).test_client()


def test_api_activity_serves_next_action(root):
    assignments.open("j1", "very-private-conv")
    body = _client().get("/api/activity").get_json()
    assert body["next_action"]["state"] == "working"
    assert body["next_action"]["owner"] == "body"
    assert body["next_action"]["counts"]["running"] == 1
    assert {"brain_busy", "drone_running", "drone_waiting"} <= set(body)
    assert "very-private-conv" not in json.dumps(body) and "j1" not in json.dumps(body)


def test_api_activity_next_action_fails_closed(root, monkeypatch):
    monkeypatch.setattr(assignments, "next_action", lambda: 1 / 0)
    resp = _client().get("/api/activity")
    assert resp.status_code == 200
    assert resp.get_json()["next_action"] == {"state": "interrupted", "owner": "unknown",
                                              "counts": ZERO}
