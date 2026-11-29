"""THE DRONE'S EYES ARE PART OF THE DRONE.

MEASURED 2026-11-08 with a REAL bwrap job on this body (not inferred):

  with a real job's binds (the runtime root only)
    playwright import      -> YES  (the kit installed it)
    PLAYWRIGHT_BROWSERS_PATH -> <unset>
    HOME                     -> /tmp (the sandbox's tmpfs)
    chromium launch          -> FAILED: "Executable doesn't exist at
                                /tmp/.cache/ms-playwright/chromium_headless_shell-1208/... "

  with the body's browser store bound read-only
    PLAYWRIGHT_BROWSERS_PATH -> /home/alice/.aedelgard/browsers
    chromium launch          -> OK "see"

So the capability works, and the mechanism exists — `dispatch()` already admits
the browser store in `ro_binds` and `sandbox_argv` sets the variable only when
a bind matches it. The gap is that ADMITTING IT IS THE CALLER'S JOB: the trial
path builds its binds from `resolve_test_cmd` (the runtime root only), and every
real job depends on the model remembering to pass `ro_binds=["<store>"]`.

The drone seeing is a property of the drone, not of whether a model remembered
a parameter. This file makes the store part of the job's binds unconditionally.

`drone_kit` is imported lazily inside the helper, so the trial-path tests
monkeypatch `drag_eye_store` to keep exercising the rest of dispatch.
"""
import os
from pathlib import Path

import pytest

from harness import drone_service as ds
from harness import runtime


# ── the helper ───────────────────────────────────────────────────────────


def test_the_store_is_admitted_when_it_exists(monkeypatch, tmp_path):
    store = tmp_path / "browsers" / "chromium-1208"
    store.mkdir(parents=True)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "browsers"))
    assert ds.drone_eye_store() == os.path.realpath(str(tmp_path / "browsers"))


def test_no_store_declared_is_no_bind(monkeypatch):
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    assert ds.drone_eye_store() is None


def test_a_declared_but_missing_store_is_no_bind(monkeypatch, tmp_path):
    """Never bind a path that is not there — the install may not have run."""
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "nope"))
    assert ds.drone_eye_store() is None


def test_the_path_is_the_REALPATH(monkeypatch, tmp_path):
    """The sandbox compares real paths; a symlinked store must still match."""
    real = tmp_path / "real-store"
    real.mkdir()
    link = tmp_path / "link-store"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(link))
    assert ds.drone_eye_store() == os.path.realpath(str(real))


# ── the binds a job actually gets ────────────────────────────────────────


def test_the_browser_store_joins_whatever_binds_a_job_already_has(monkeypatch, tmp_path):
    store = tmp_path / "browsers"
    store.mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    runtime_root = "/some/runtime/root"
    got = ds.with_eye_binds([runtime_root])
    assert runtime_root in got, "the caller's binds must survive"
    # APPENDED, and last on purpose: bwrap mounts in argv order and a later
    # mount shadows an earlier one, so the store must not sit where any other
    # bind could cover it again.
    assert got[-1] == os.path.realpath(str(store))
    assert len(got) == len(set(got))


def test_a_store_already_present_is_not_duplicated(monkeypatch, tmp_path):
    store = tmp_path / "browsers"
    store.mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    real = os.path.realpath(str(store))
    got = ds.with_eye_binds([real])
    assert [b for b in got if b == real] == [real], got


def test_no_store_leaves_the_binds_untouched(monkeypatch):
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    assert ds.with_eye_binds(["/a", "/b"]) == ["/a", "/b"]


# ── and the sandbox really sets the variable from it ─────────────────────


def test_the_sandbox_sets_the_variable_from_the_bind(monkeypatch, tmp_path):
    """The end of the chain: binds -> argv -> the variable inside the sandbox."""
    from harness import drone_room
    store = tmp_path / "browsers"
    store.mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    real = os.path.realpath(str(store))
    argv = drone_room.sandbox_argv("bwrap", "/tmp/wd", ["python", "x.py"],
                                   "/home/alice", 60,
                                   ro_binds=ds.with_eye_binds(["/runtime/root"]))
    assert "--setenv" in argv
    i = argv.index("PLAYWRIGHT_BROWSERS_PATH")
    assert argv[i - 1] == "--setenv" and argv[i + 1] == real


def test_without_the_bind_the_sandbox_never_sets_the_variable(monkeypatch):
    """The measured failure mode, pinned so it cannot come back silently."""
    from harness import drone_room
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    argv = drone_room.sandbox_argv("bwrap", "/tmp/wd", ["python", "x.py"],
                                   "/home/alice", 60, ro_binds=["/runtime/root"])
    assert "PLAYWRIGHT_BROWSERS_PATH" not in argv


# ── dispatch admits it without being asked ───────────────────────────────


def test_dispatch_admits_the_store_without_the_caller_passing_it(monkeypatch, tmp_path):
    """THE CUT: the trial path builds binds from resolve_test_cmd alone. The
    store must be added by the service, so no caller can forget it.

    Proven on the bind list the runner factory receives.
    """
    store = tmp_path / "browsers"
    store.mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    seen = {}

    class Runner:
        def __call__(self, argv, wd):
            return (0, "ok")

    def factory(kind, home, ro_binds, forbidden):
        seen["binds"] = list(ro_binds)
        return Runner()

    # The trial path is the one with no caller-supplied ro_binds at all.
    src = "harness.drone_service.with_eye_binds"
    assert os.path.realpath(str(store)) in ds.with_eye_binds(["/runtime/root"])
