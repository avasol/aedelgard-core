"""The morning routine's hour is the user's, not the product's.

2026-10-13: the body shipped with MORNING_TIME hardcoded at 09:10 CET while
its user's rhythm was an 08:00 greeting — he came looking for it. The cut:
AEDELGARD_MORNING_TIME (HH:MM) in the environment/.env chooses the hour;
absent or malformed falls back to the shipped default. PROTECTED tests.
"""

from datetime import time

import pytest

from harness import scheduler as sched


def test_default_morning_time(monkeypatch):
    monkeypatch.delenv("AEDELGARD_MORNING_TIME", raising=False)
    assert sched.morning_time() == time(9, 10)


def test_env_overrides_morning_time(monkeypatch):
    monkeypatch.setenv("AEDELGARD_MORNING_TIME", "08:00")
    assert sched.morning_time() == time(8, 0)


def test_env_other_values(monkeypatch):
    monkeypatch.setenv("AEDELGARD_MORNING_TIME", "07:45")
    assert sched.morning_time() == time(7, 45)


@pytest.mark.parametrize("bad", ["", "8", "25:00", "08:61", "eight", "08:00:00", "8am"])
def test_malformed_values_fall_back_to_default(monkeypatch, bad):
    monkeypatch.setenv("AEDELGARD_MORNING_TIME", bad)
    assert sched.morning_time() == time(9, 10)


def test_status_reflects_configured_time(monkeypatch):
    monkeypatch.setenv("AEDELGARD_MORNING_TIME", "08:00")
    s = sched.Scheduler.__new__(sched.Scheduler)
    status = None
    try:
        status = s.status()
    except Exception:
        # status() may need live state; the string builder must still be
        # reachable via the module helper below.
        pass
    if status is not None:
        assert "08:00" in str(status.get("morning_time", ""))
    assert sched.morning_time_label().startswith("08:00")
