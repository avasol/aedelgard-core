"""Parity test for harness/boot.py::build_agent.

Guards the first-run refactor: build_agent must assemble the mind with the SAME
wiring the old inline boot in main.py used — agent constructed with the given
config/memory/working dirs, scheduler + job_watcher cross-attached, and the
body-mode approval callback installed iff body_mode=True.

We stub MindAgent/Scheduler/JobWatcher so the test needs no API key and no
network — it verifies the wiring contract, not the model.
"""

import sys
import types
import importlib


def _install_stubs(monkeypatch, record):
    """Replace the three heavy classes with lightweight recorders."""
    agent_mod = types.ModuleType("harness.agent")

    class FakeAgent:
        def __init__(self, config_dir, memory_dir, working_dir, approval_callback=None):
            record["config_dir"] = config_dir
            record["memory_dir"] = memory_dir
            record["working_dir"] = working_dir
            record["approval_callback"] = approval_callback
            self.model = "stub-model"
    agent_mod.MindAgent = FakeAgent
    agent_mod.GaladrielAgent = FakeAgent

    sched_mod = types.ModuleType("harness.scheduler")

    class FakeScheduler:
        def __init__(self, agent, config_dir, memory_dir="memory", hub=None):
            record["sched_agent"] = agent
            record["sched_hub"] = hub
            record["sched_config_dir"] = config_dir
    sched_mod.Scheduler = FakeScheduler

    jw_mod = types.ModuleType("harness.job_watcher")

    class FakeJobWatcher:
        def __init__(self, agent, hub=None):
            record["jw_agent"] = agent
            record["jw_hub"] = hub
    jw_mod.JobWatcher = FakeJobWatcher

    approval_mod = types.ModuleType("harness.local_approval")
    sentinel = object()
    approval_mod.console_approval = sentinel
    record["console_approval_sentinel"] = sentinel

    monkeypatch.setitem(sys.modules, "harness.agent", agent_mod)
    monkeypatch.setitem(sys.modules, "harness.scheduler", sched_mod)
    monkeypatch.setitem(sys.modules, "harness.job_watcher", jw_mod)
    monkeypatch.setitem(sys.modules, "harness.local_approval", approval_mod)


def test_build_agent_wiring(monkeypatch):
    record = {}
    _install_stubs(monkeypatch, record)
    boot = importlib.import_module("harness.boot")

    agent, scheduler, job_watcher = boot.build_agent(
        "/cfg", "/mem", "/base", body_mode=False,
    )

    # Agent built with the exact dirs.
    assert record["config_dir"] == "/cfg"
    assert record["memory_dir"] == "/mem"
    assert record["working_dir"] == "/base"
    # Non-body: no approval callback (fail-closed on destructive).
    assert record["approval_callback"] is None
    # Cross-wiring: scheduler + job_watcher both bound to the same agent,
    # and back-attached onto the agent (what main.py relied on for REST).
    assert record["sched_agent"] is agent
    assert record["jw_agent"] is agent
    assert record["sched_config_dir"] == "/cfg"
    assert agent.scheduler is scheduler
    assert agent.job_watcher is job_watcher


def test_build_agent_body_mode_installs_approval(monkeypatch):
    record = {}
    _install_stubs(monkeypatch, record)
    boot = importlib.import_module("harness.boot")

    agent, _, _ = boot.build_agent("/cfg", "/mem", "/base", body_mode=True)

    # Body mode: the console approval callback is installed (human-at-keyboard
    # confirms red-tier instead of fail-closing).
    assert record["approval_callback"] is record["console_approval_sentinel"]
