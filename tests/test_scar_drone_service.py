"""Acceptance tests — E2: Worker Drone brief.avoid scar injection (harness/drone_service.py)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import drone_service as ds  # noqa: E402
from harness import scars  # noqa: E402
from tests.test_drone_service import setup, _proj  # noqa: F401, E402


@pytest.fixture(autouse=True)
def _a_python_on_windows(monkeypatch):
    """The shared fixture's stand-in runtime is a shell script, so Windows gets
    the test interpreter itself."""
    if sys.platform == "win32":
        from harness import runtime
        monkeypatch.setattr(runtime, "interpreter", lambda *a, **k: sys.executable)


def _latest_brief(data: Path) -> dict:
    jobs = sorted((data / "drone" / "jobs").iterdir())
    assert jobs, "expected a dispatched drone job"
    return ds.brief(jobs[-1].name)


def test_dispatch_injects_sanitized_scars_into_brief_avoid_without_mutating_caller(
    setup, tmp_path, monkeypatch
):
    data, _ = setup()
    ds.qualify(trial=False)
    monkeypatch.setattr(
        scars,
        "scars_for_drone",
        lambda *, config_dir=None, corridor=None, max_scars=12: [
            "[S001] Check destination shape across boundaries.",
            "[S005] Verify test tree matches shipped dependencies.",
        ],
        raising=False,
    )
    caller_brief = {"goal": "fix parser", "avoid": "touching unrelated modules"}
    out = ds.dispatch({
        "path": str(_proj(tmp_path)),
        "brief": caller_brief,
        "test_cmd": [sys.executable, "check_calc.py"],
        "protected": ["check_calc.py"],
    })
    assert not out.startswith("Dispatch refused"), out
    # Caller's dict must not be mutated
    assert caller_brief == {"goal": "fix parser", "avoid": "touching unrelated modules"}

    rec = _latest_brief(data)
    assert rec is not None
    assert "avoid=touching unrelated modules" in rec["text"]
    assert "avoid=[S001] Check destination shape across boundaries." in rec["text"]
    assert "avoid=[S005] Verify test tree matches shipped dependencies." in rec["text"]
    assert "scars" in rec["sources"]


def test_dispatch_injects_scars_on_task_only_dispatch(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    monkeypatch.setattr(
        scars,
        "scars_for_drone",
        lambda *, config_dir=None, corridor=None, max_scars=12: [
            "[S001] Check destination shape across boundaries.",
        ],
        raising=False,
    )
    out = ds.dispatch({
        "path": str(_proj(tmp_path)),
        "task": "fix add()",
        "test_cmd": [sys.executable, "check_calc.py"],
        "protected": ["check_calc.py"],
    })
    assert not out.startswith("Dispatch refused"), out
    rec = _latest_brief(data)
    assert rec is not None
    assert "avoid=[S001] Check destination shape across boundaries." in rec["text"]
    assert "scars" in rec["sources"]


def test_dispatch_skips_scar_injection_when_env_disabled(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    monkeypatch.setenv("AEDELGARD_DRONE_SCARS", "0")
    monkeypatch.setattr(
        scars,
        "scars_for_drone",
        lambda *, config_dir=None, corridor=None, max_scars=12: [
            "[S001] Should not appear when disabled.",
        ],
        raising=False,
    )
    out = ds.dispatch({
        "path": str(_proj(tmp_path)),
        "brief": {"goal": "fix parser"},
        "test_cmd": [sys.executable, "check_calc.py"],
        "protected": ["check_calc.py"],
    })
    assert not out.startswith("Dispatch refused"), out
    rec = _latest_brief(data)
    assert rec is not None
    assert "Should not appear" not in rec["text"]
    assert "scars" not in rec["sources"]


def test_dispatch_passes_data_root_config_dir_to_scars_for_drone(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    seen = {}

    def _fake_scars(*, config_dir=None, corridor=None, max_scars=12):
        seen["config_dir"] = Path(config_dir) if config_dir is not None else None
        return []

    monkeypatch.setattr(scars, "scars_for_drone", _fake_scars, raising=False)
    out = ds.dispatch({
        "path": str(_proj(tmp_path)),
        "brief": {"goal": "fix parser"},
        "test_cmd": [sys.executable, "check_calc.py"],
        "protected": ["check_calc.py"],
    })
    assert not out.startswith("Dispatch refused"), out
    assert seen["config_dir"] == Path(data).resolve() / "config"
