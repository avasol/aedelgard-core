"""Acceptance tests for Steward & Dreamer restart double-wake deduplication."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _steward_dreamer_switched_on(monkeypatch):
    """These tests exercise Steward & Dreamer, which are off unless switched on."""
    monkeypatch.setenv("AEDELGARD_STEWARD_DREAMER", "1")


def _make_agent(tmp_path: Path):
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir(exist_ok=True)
    mem.mkdir(exist_ok=True)
    return SimpleNamespace(
        model="test-model",
        tools=[],
        memory=SimpleNamespace(
            config_dir=str(cfg),
            memory_dir=str(mem),
            palace=None,
        ),
        palace=None,
        journal=None,
    ), cfg


def _make_scheduler(tmp_path: Path):
    from harness.scheduler import Scheduler

    agent, cfg = _make_agent(tmp_path)
    return Scheduler(
        agent=agent,
        config_dir=str(cfg),
        memory_dir=str(tmp_path / "memory"),
    ), cfg


def _fixed_dt_cls(fixed: datetime):
    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is None else fixed.astimezone(tz)

    return _FixedDateTime


def _one_iteration_sleep():
    """Let the initial boot grace sleep succeed, then cancel on the 60s poll sleep."""
    calls = {"n": 0}

    async def _fake_sleep(_sec: float) -> None:
        calls["n"] += 1
        if calls["n"] >= 2:
            raise asyncio.CancelledError()

    return _fake_sleep


def test_rhythm_toggles_roundtrip_fired_slots(tmp_path: Path):
    from harness import steward_dreamer as sd

    sched1, cfg = _make_scheduler(tmp_path)
    sched1._fired_stewards = {"2026-12-16:1600", "2026-12-16:1000"}
    sched1._fired_reflections = {"2026-12-16:2000", "2026-12-16:1400"}
    sched1._save_state()

    raw = json.loads((cfg / "scheduler_state.json").read_text(encoding="utf-8"))
    assert raw["fired_stewards"] == ["2026-12-16:1000", "2026-12-16:1600"]
    assert raw["fired_reflections"] == ["2026-12-16:1400", "2026-12-16:2000"]

    toggles = sd.rhythm_toggles(sched1)
    assert toggles["fired_stewards"] == ["2026-12-16:1000", "2026-12-16:1600"]
    assert toggles["fired_reflections"] == ["2026-12-16:1400", "2026-12-16:2000"]

    # Fresh Scheduler instance simulates a process restart reading scheduler_state.json.
    sched2, _ = _make_scheduler(tmp_path)
    assert sched2._fired_stewards == {"2026-12-16:1000", "2026-12-16:1600"}
    assert sched2._fired_reflections == {"2026-12-16:1400", "2026-12-16:2000"}


def test_load_rhythm_toggles_handles_missing_and_malformed_fired_slots():
    from harness import steward_dreamer as sd

    sched = SimpleNamespace(
        steward_enabled=True,
        dreamer_enabled=True,
        steward_model=None,
        dreamer_model=None,
        agent=SimpleNamespace(),
    )

    # Absent keys (older scheduler_state.json) -> empty sets.
    sd.load_rhythm_toggles(sched, {"steward_enabled": True, "dreamer_enabled": True})
    assert sched._fired_stewards == set()
    assert sched._fired_reflections == set()

    # Malformed values -> never raise, ignore invalid entries, keep valid strings.
    sd.load_rhythm_toggles(
        sched,
        {
            "fired_stewards": [123, None, "", "  ", "2026-12-16:1000", " 2026-12-16:1600 "],
            "fired_reflections": {"bad": "dict"},
        },
    )
    assert sched._fired_stewards == {"2026-12-16:1000", "2026-12-16:1600"}
    assert sched._fired_reflections == set()

    sd.load_rhythm_toggles(
        sched,
        {
            "fired_stewards": 42,
            "fired_reflections": None,
        },
    )
    assert sched._fired_stewards == set()
    assert sched._fired_reflections == set()


def test_dreamer_does_not_double_fire_after_restart_within_slot_grace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from harness import steward_dreamer as sd

    slot = sd.REFLECTION_TIMES[-1]  # e.g. 20:00 CET
    first_now = datetime(2026, 12, 16, slot.hour, slot.minute + 1, 0, tzinfo=sd.CET)
    restart_now = datetime(2026, 12, 16, slot.hour, slot.minute + 6, 0, tzinfo=sd.CET)
    expected_key = sd.slot_key("2026-12-16", slot)

    # First boot: fires once and MUST persist the key BEFORE awaiting _reflection_routine().
    sched1, cfg = _make_scheduler(tmp_path)
    sched1.dreamer_enabled = True
    persisted_before_routine: list[list[str]] = []
    fired1: list[str] = []

    async def _routine1():
        state_on_disk = json.loads(
            (cfg / "scheduler_state.json").read_text(encoding="utf-8")
        )
        persisted_before_routine.append(state_on_disk.get("fired_reflections", []))
        fired1.append("boot1")

    sched1._reflection_routine = _routine1  # type: ignore[method-assign]
    monkeypatch.setattr(sd, "datetime", _fixed_dt_cls(first_now))
    monkeypatch.setattr(sd.asyncio, "sleep", _one_iteration_sleep())
    asyncio.run(sd.dreamer_loop(sched1))

    assert fired1 == ["boot1"]
    assert persisted_before_routine == [[expected_key]]

    # Restart 5 minutes later (still inside SLOT_GRACE_SEC = 600s): must NOT double-fire.
    sched2, _ = _make_scheduler(tmp_path)
    sched2.dreamer_enabled = True
    fired2: list[str] = []

    async def _routine2():
        fired2.append("boot2")

    sched2._reflection_routine = _routine2  # type: ignore[method-assign]
    monkeypatch.setattr(sd, "datetime", _fixed_dt_cls(restart_now))
    monkeypatch.setattr(sd.asyncio, "sleep", _one_iteration_sleep())
    asyncio.run(sd.dreamer_loop(sched2))

    assert expected_key in sched2._fired_reflections
    assert fired2 == [], f"Dreamer double-fired after restart within grace window: {fired2}"


def test_steward_does_not_double_fire_after_restart_within_slot_grace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from harness import steward_dreamer as sd

    slot = sd.STEWARD_TIMES[0]  # e.g. 10:00 CET
    first_now = datetime(2026, 12, 16, slot.hour, slot.minute + 1, 0, tzinfo=sd.CET)
    restart_now = datetime(2026, 12, 16, slot.hour, slot.minute + 6, 0, tzinfo=sd.CET)
    expected_key = sd.slot_key("2026-12-16", slot)

    # First boot: fires once and MUST persist the key BEFORE awaiting _steward_routine().
    sched1, cfg = _make_scheduler(tmp_path)
    sched1.steward_enabled = True
    persisted_before_routine: list[list[str]] = []
    fired1: list[str] = []

    async def _routine1():
        state_on_disk = json.loads(
            (cfg / "scheduler_state.json").read_text(encoding="utf-8")
        )
        persisted_before_routine.append(state_on_disk.get("fired_stewards", []))
        fired1.append("boot1")

    sched1._steward_routine = _routine1  # type: ignore[method-assign]
    monkeypatch.setattr(sd, "datetime", _fixed_dt_cls(first_now))
    monkeypatch.setattr(sd.asyncio, "sleep", _one_iteration_sleep())
    asyncio.run(sd.steward_loop(sched1))

    assert fired1 == ["boot1"]
    assert persisted_before_routine == [[expected_key]]

    # Restart 5 minutes later (still inside SLOT_GRACE_SEC = 600s): must NOT double-fire.
    sched2, _ = _make_scheduler(tmp_path)
    sched2.steward_enabled = True
    fired2: list[str] = []

    async def _routine2():
        fired2.append("boot2")

    sched2._steward_routine = _routine2  # type: ignore[method-assign]
    monkeypatch.setattr(sd, "datetime", _fixed_dt_cls(restart_now))
    monkeypatch.setattr(sd.asyncio, "sleep", _one_iteration_sleep())
    asyncio.run(sd.steward_loop(sched2))

    assert expected_key in sched2._fired_stewards
    assert fired2 == [], f"Steward double-fired after restart within grace window: {fired2}"


def test_prior_day_persisted_slots_do_not_block_today(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from harness import steward_dreamer as sd

    slot = sd.REFLECTION_TIMES[-1]
    yesterday_key = sd.slot_key("2026-12-15", slot)
    today_key = sd.slot_key("2026-12-16", slot)
    today_now = datetime(2026, 12, 16, slot.hour, slot.minute + 1, 0, tzinfo=sd.CET)

    sched1, cfg = _make_scheduler(tmp_path)
    sched1._fired_reflections = {yesterday_key}
    sched1._save_state()

    sched2, _ = _make_scheduler(tmp_path)
    sched2.dreamer_enabled = True
    fired: list[str] = []

    async def _routine():
        fired.append("today")

    sched2._reflection_routine = _routine  # type: ignore[method-assign]
    monkeypatch.setattr(sd, "datetime", _fixed_dt_cls(today_now))
    monkeypatch.setattr(sd.asyncio, "sleep", _one_iteration_sleep())
    asyncio.run(sd.dreamer_loop(sched2))

    assert fired == ["today"]
    raw = json.loads((cfg / "scheduler_state.json").read_text(encoding="utf-8"))
    assert today_key in raw["fired_reflections"]


def test_start_rhythm_loops_does_not_duplicate_running_tasks():
    from harness import steward_dreamer as sd

    started_steward = 0
    started_dreamer = 0

    async def _run_test():
        nonlocal started_steward, started_dreamer
        gate = asyncio.Event()

        async def _steward_loop():
            nonlocal started_steward
            started_steward += 1
            await gate.wait()

        async def _reflection_loop():
            nonlocal started_dreamer
            started_dreamer += 1
            await gate.wait()

        sched = SimpleNamespace(
            steward_enabled=True,
            dreamer_enabled=True,
            _steward_task=None,
            _reflection_task=None,
            _steward_loop=_steward_loop,
            _reflection_loop=_reflection_loop,
        )

        sd.start_rhythm_loops(sched)
        first_steward = sched._steward_task
        first_dreamer = sched._reflection_task
        await asyncio.sleep(0)

        # Calling start_rhythm_loops() a second time while tasks are running is a no-op.
        sd.start_rhythm_loops(sched)
        await asyncio.sleep(0)

        assert sched._steward_task is first_steward
        assert sched._reflection_task is first_dreamer
        assert started_steward == 1
        assert started_dreamer == 1

        gate.set()
        await asyncio.gather(first_steward, first_dreamer)

    asyncio.run(_run_test())
