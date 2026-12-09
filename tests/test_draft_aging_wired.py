"""The boot trigger is WIRED, not merely written (I-016, 2026-11-04).

`harness/graft.boot_draft_audit` is worthless if nothing calls it — that is
exactly the wound class I-012 named (a verb the descent dropped). This test
pins the wire: a body BOOTING with an aged draft must speak, in the mind's own
daily log; a clean boot must not.

The three heavy classes are stubbed (same pattern as test_build_agent_parity)
— this verifies the boot ORDER, not the model, and needs no API key.
"""
from __future__ import annotations

import importlib
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import graft  # noqa: E402


def _install_stubs(monkeypatch):
    agent_mod = types.ModuleType("harness.agent")

    class FakeAgent:
        def __init__(self, config_dir, memory_dir, working_dir, approval_callback=None):
            self.model = "stub-model"

    agent_mod.MindAgent = FakeAgent
    agent_mod.GaladrielAgent = FakeAgent

    sched_mod = types.ModuleType("harness.scheduler")

    class FakeScheduler:
        def __init__(self, agent, config_dir, memory_dir="memory", hub=None):
            pass

    sched_mod.Scheduler = FakeScheduler

    jw_mod = types.ModuleType("harness.job_watcher")

    class FakeJobWatcher:
        def __init__(self, agent, hub=None):
            pass

    jw_mod.JobWatcher = FakeJobWatcher

    monkeypatch.setitem(sys.modules, "harness.agent", agent_mod)
    monkeypatch.setitem(sys.modules, "harness.scheduler", sched_mod)
    monkeypatch.setitem(sys.modules, "harness.job_watcher", jw_mod)


def _shed(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    base = tmp_path / "base"
    skills = tmp_path / "skills"
    for d in (cfg, mem, base, skills):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(mem))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(skills))
    return cfg, mem, base, skills


def _plant(skills: Path, slug: str, days_old: int):
    when = (datetime.now() - timedelta(days=days_old)).strftime("%Y-%m-%d %H:%M")
    (skills / f"DRAFT_{slug}.md").write_text(
        "<!-- GRAFT provenance: scar S099 (2026-01-01) | drafted "
        f"{when} by naked prompt | evidence: 3 correction record(s) -->\n\n"
        "# Skill: thin — v0.1 (GRAFT DRAFT)\n", encoding="utf-8")


def test_boot_calls_the_aging_audit(tmp_path, monkeypatch):
    cfg, mem, base, skills = _shed(tmp_path, monkeypatch)
    _install_stubs(monkeypatch)
    boot = importlib.import_module("harness.boot")

    calls = []
    real = graft.boot_draft_audit

    def _spy(max_age_days=None):
        calls.append(True)
        return real(max_age_days)

    with patch("harness.graft.boot_draft_audit", _spy):
        boot.build_agent(str(cfg), str(mem), str(base))
    assert calls, "build_agent never called the aging audit — the trigger is nominal"


def test_an_aged_draft_is_audible_in_the_daily_log_on_boot(tmp_path, monkeypatch):
    cfg, mem, base, skills = _shed(tmp_path, monkeypatch)
    _install_stubs(monkeypatch)
    _plant(skills, "rotting", days_old=40)
    boot = importlib.import_module("harness.boot")

    boot.build_agent(str(cfg), str(mem), str(base))

    today = datetime.now().strftime("%Y-%m-%d")
    log = (mem / f"{today}.md").read_text(encoding="utf-8")
    assert "DRAFT_rotting" in log, "the boot saw an aged draft and said nothing"


def test_a_clean_boot_writes_no_aging_line(tmp_path, monkeypatch):
    cfg, mem, base, skills = _shed(tmp_path, monkeypatch)
    _install_stubs(monkeypatch)
    _plant(skills, "fresh", days_old=2)
    boot = importlib.import_module("harness.boot")

    boot.build_agent(str(cfg), str(mem), str(base))

    today = datetime.now().strftime("%Y-%m-%d")
    f = mem / f"{today}.md"
    assert "DRAFT AGING" not in (f.read_text(encoding="utf-8") if f.is_file() else "")


def test_a_boot_with_a_missing_skills_dir_does_not_raise(tmp_path, monkeypatch):
    cfg, mem, base, _ = _shed(tmp_path, monkeypatch)
    _install_stubs(monkeypatch)
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", "/definitely/not/here")
    boot = importlib.import_module("harness.boot")

    boot.build_agent(str(cfg), str(mem), str(base))  # must not raise
