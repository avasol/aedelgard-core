"""Acceptance tests for the split parallel + serial Route A release gate
and Edge SSE liveness-to-done drain race (docs/SPEC_edit_file_and_fast_gate.md §2).
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "test_gate_fast_mod", ROOT / "packaging" / "test_gate.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── Split Partitioning ───────────────────────────────────────────────────────

def test_split_test_files_disjoint_complete_partition():
    mod = _load_gate()
    tests_dir = ROOT / "tests"
    all_tests = sorted(tests_dir.glob("test_*.py"))
    unit_files, browser_files = mod.split_test_files(tests_dir)

    unit_set = set(unit_files)
    browser_set = set(browser_files)
    assert unit_set.isdisjoint(browser_set)
    assert unit_set | browser_set == set(all_tests)

    browser_names = {p.name for p in browser_files}
    unit_names = {p.name for p in unit_files}

    # Known Chromium/Playwright suites must land in the serial browser pass.
    for expected_browser in (
        "test_whose_move_hover_browser.py",
        "test_doors_tell_the_truth.py",
        "test_livery_render.py",
        "test_palace_browser.py",
        "test_fidelity_header_browser.py",
        "test_notarize_mission_browser.py",
    ):
        assert expected_browser in browser_names, f"{expected_browser} missing from browser_files"

    # Pure unit tests must land in the parallel unit pass.
    for expected_unit in (
        "test_test_gate.py",
        "test_constitution_accuracy.py",
        "test_code_health_ratchet.py",
        "test_edit_file.py",
    ):
        assert expected_unit in unit_names, f"{expected_unit} missing from unit_files"


# ── Two-Pass Parallel + Serial Execution & Fail-Closed Summary ──────────────

def test_run_suite_splits_xdist_unit_pass_and_serial_browser_pass(tmp_path, monkeypatch):
    mod = _load_gate()
    tdir = tmp_path / "tests"
    tdir.mkdir()
    (tdir / "test_alpha.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    (tdir / "test_beta_browser.py").write_text("sync_playwright = None\n", encoding="utf-8")

    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "_has_xdist", lambda exe: True)
    monkeypatch.delenv("AEDELGARD_TEST_WORKERS", raising=False)

    seen_cmds = []

    def fake_run(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        if "-n" in cmd:
            return SimpleNamespace(
                returncode=1,
                stdout="FAILED tests/test_alpha.py::test_a - boom\n1 failed, 10 passed, 2 skipped in 12.50s\n",
                stderr="",
            )
        return SimpleNamespace(
            returncode=1,
            stdout="FAILED tests/test_beta_browser.py::test_b - jitter\n1 failed, 5 passed, 1 skipped in 8.25s\n",
            stderr="",
        )

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    failures, summary = mod.run_suite()

    assert len(seen_cmds) == 2
    unit_cmd, browser_cmd = seen_cmds
    assert "-n" in unit_cmd and "--dist" in unit_cmd and "worksteal" in unit_cmd
    assert "-n" not in browser_cmd
    assert failures == {
        "tests/test_alpha.py::test_a",
        "tests/test_beta_browser.py::test_b",
    }
    assert "2 failed" in summary
    assert "15 passed" in summary
    assert "3 skipped" in summary
    assert " in " in summary


def test_run_suite_fail_closed_if_either_pass_has_no_summary(tmp_path, monkeypatch):
    mod = _load_gate()
    tdir = tmp_path / "tests"
    tdir.mkdir()
    (tdir / "test_alpha.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    (tdir / "test_beta_browser.py").write_text("sync_playwright = None\n", encoding="utf-8")

    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "_has_xdist", lambda exe: False)

    calls = {"n": 0}

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return SimpleNamespace(returncode=0, stdout="10 passed in 1.00s\n", stderr="")
        return SimpleNamespace(returncode=2, stdout="", stderr="fatal crash without summary")

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    _, summary = mod.run_suite()
    assert summary == "(no summary)"


# ── Edge SSE Liveness-to-Done Queue Drain Race ───────────────────────────────

def test_edge_stream_drains_done_after_liveness_reports_ended(tmp_path, monkeypatch):
    """When agent.respond() discards turn_id right before q.put(done) lands,
    _gen() must drain the queued done event instead of emitting stream_ended."""
    from harness import ui_approval
    from harness.channels import ChannelHub
    from tower import edge as tower_edge

    assert hasattr(tower_edge, "_drain_after_ended")

    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    try:
        monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
        monkeypatch.setattr(ui_approval, "_closed", {})

        agent = MagicMock(conversations={})
        agent.channels = ChannelHub()
        agent.last_usage = {}
        agent.last_media = {}
        agent.journal.read_day = lambda day: []

        liveness_hit = asyncio.Event()

        async def respond(content, channel_id=None, progress=None, turn_id=None, **kw):
            # Synchronize on the 2.0s liveness tick instead of a blind 2.05s
            # wall-clock sleep, which can drift past _drain_after_ended()'s
            # 0.25s grace window under heavy parallel pytest load.
            await asyncio.wait_for(liveness_hit.wait(), timeout=5.0)
            return "recovered reply"

        # Simulate liveness flipping to 'ended' right before done is queued.
        def turn_liveness(tid, quiet_s=None, tool_in_progress=False):
            lp.call_soon_threadsafe(liveness_hit.set)
            return {
                "running": False, "verdict": "ended", "tool_in_progress": False,
            }

        agent.respond = respond
        agent.turn_liveness = turn_liveness

        from tower.app import create_tower
        sched = MagicMock()
        sched._loop = lp
        app = create_tower(agent=agent, scheduler=sched)
        tok = "k" * 43
        app.edge.saver = lambda _t: None
        app.edge.set_token(tok)
        app.edge.media_dirs = []
        app.edge.trace_dir = str(tmp_path / "edge-trace")

        resp = app.test_client().post(
            "/api/edge/stream",
            headers={"X-Edge-Token": tok},
            json={"message": "race check"},
        )
        evs = [
            json.loads(line[6:])
            for line in resp.get_data(as_text=True).splitlines()
            if line.startswith("data: ")
        ]
        assert liveness_hit.is_set(), "expected 2.0s liveness tick to fire before done"
        assert not any(e.get("t") == "stream_ended" for e in evs), evs
        assert evs[-1].get("t") == "done" and evs[-1].get("v") == "recovered reply", evs
    finally:
        lp.call_soon_threadsafe(lp.stop)


def test_whose_move_hover_browser_uses_condition_wait_not_blind_sleep():
    src = (ROOT / "tests" / "test_whose_move_hover_browser.py").read_text(encoding="utf-8")
    assert "wait_for_timeout(900)" not in src
    assert "wait_for_function" in src
