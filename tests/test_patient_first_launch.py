"""THE PATIENT FIRST LAUNCH (2026-10-08) — see SPEC_patient_first_launch.md.

Field report: a new Windows user's first launch took ~12 minutes (antivirus
scan of a fresh install + a 7-minute first-run palace seed). The launcher gave
up after 30 s, opened the browser on a dead page, and never opened the native
window or the tray. The body was fine; nobody could reach it.
"""
import importlib.util
import inspect
import logging
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location(
        "body_launch_patient", REPO / "packaging" / "common" / "body_launch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def bl():
    return _load()


# ── 1. patient waits ─────────────────────────────────────────────────────────
def test_server_wait_is_long_enough_for_a_slow_first_launch(bl):
    assert bl.SERVER_WAIT_S >= 600


def test_main_no_longer_gives_up_after_30_seconds(bl):
    src = inspect.getsource(bl.main)
    assert "timeout=30.0" not in src
    assert "SERVER_WAIT_S" in src
    assert "alive=" in src


def test_wait_for_server_returns_at_once_when_the_body_is_dead(bl):
    t = time.time()
    ok = bl._wait_for_server("http://127.0.0.1:9/healthz", timeout=600, alive=lambda: False)
    assert ok is False
    assert time.time() - t < 5


def test_wait_for_server_still_times_out_without_alive(bl):
    t = time.time()
    assert bl._wait_for_server("http://127.0.0.1:9/healthz", timeout=1.0) is False
    assert time.time() - t < 5


# ── 2. the seed does not block the start ─────────────────────────────────────
def _stub_prepare(bl, monkeypatch, tmp_path, calls):
    monkeypatch.setattr(bl, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(bl, "resource_root", lambda: tmp_path / "res")
    for name in ("seed_embedding_model", "seed_default_config", "seed_default_skills"):
        monkeypatch.setattr(bl, name, lambda *a, **k: None)
    monkeypatch.setattr(bl, "retire_withdrawn_defaults", lambda *a, **k: 0)
    monkeypatch.setattr(bl, "seed_palace", lambda d: calls.append(("seed", d)))
    monkeypatch.setattr(bl, "scrub_withdrawn_traces", lambda d: calls.append(("scrub", d)) or 0)


def test_prepare_environment_defers_seed_on_request(bl, monkeypatch, tmp_path):
    calls = []
    _stub_prepare(bl, monkeypatch, tmp_path, calls)
    for k in ("AEDELGARD_CONFIG_DIR", "AEDELGARD_MEMORY_DIR", "MEMPALACE_PATH",
              "MEMPALACE_PALACE_PATH", "PALACE_ARCHIVE_ROOT", "AEDELGARD_DEBUG_DIR",
              "AEDELGARD_DOTENV"):
        monkeypatch.delenv(k, raising=False)
    d = bl.prepare_environment(defer_seed=True)
    assert d == tmp_path
    assert calls == []


def test_prepare_environment_default_still_seeds(bl, monkeypatch, tmp_path):
    calls = []
    _stub_prepare(bl, monkeypatch, tmp_path, calls)
    bl.prepare_environment()
    assert [c[0] for c in calls] == ["seed", "scrub"]


def test_deferred_seed_runs_seed_then_scrub_in_background(bl, monkeypatch, tmp_path):
    calls = []
    gate = threading.Event()

    def slow_seed(d):
        gate.wait(5)
        calls.append("seed")

    monkeypatch.setattr(bl, "seed_palace", slow_seed)
    monkeypatch.setattr(bl, "scrub_withdrawn_traces", lambda d: calls.append("scrub") or 0)
    th = bl.start_deferred_seed(tmp_path)
    assert isinstance(th, threading.Thread) and th.daemon and th.name == "palace-seed"
    assert bl._SEED_THREAD is th
    assert calls == []            # returned before the seed finished
    gate.set()
    assert bl.wait_for_deferred_seed(timeout=5) is True
    assert calls == ["seed", "scrub"]


def test_deferred_seed_never_raises(bl, monkeypatch, tmp_path):
    calls = []

    def boom(d):
        raise RuntimeError("seed exploded")

    monkeypatch.setattr(bl, "seed_palace", boom)
    monkeypatch.setattr(bl, "scrub_withdrawn_traces", lambda d: calls.append("scrub") or 0)
    bl.start_deferred_seed(tmp_path)
    assert bl.wait_for_deferred_seed(timeout=5) is True
    assert calls == ["scrub"]     # scrub still runs after a failed seed


def test_wait_without_a_seed_is_immediate(bl):
    bl._SEED_THREAD = None
    assert bl.wait_for_deferred_seed(timeout=0.1) is True


class _Exit(Exception):
    pass


def test_relaunch_waits_for_the_seed_first(bl, monkeypatch):
    order = []
    monkeypatch.setattr(bl, "wait_for_deferred_seed", lambda *a, **k: order.append("wait") or True)
    monkeypatch.setattr(bl, "_kill_window_child", lambda: order.append("kill_window"))
    monkeypatch.setattr(bl, "_kill_tray_child", lambda: order.append("kill_tray"))
    import subprocess

    class P:
        def __init__(self, argv, **kw):
            order.append("spawn")

    monkeypatch.setattr(subprocess, "Popen", P)
    monkeypatch.setattr(bl.os, "_exit", lambda code: (_ for _ in ()).throw(_Exit()))
    with pytest.raises(_Exit):
        bl._relaunch_body("test")
    assert order[0] == "wait"
    assert order.index("spawn") > order.index("kill_window")


def test_main_decides_first_run_before_preparing(bl):
    src = inspect.getsource(bl.main)
    assert "defer_seed=" in src
    assert "start_deferred_seed(" in src
    assert src.index("is_first_run(") < src.index("prepare_environment(")


# ── 3. a leaner seed ─────────────────────────────────────────────────────────
def test_seed_skips_llm_and_git_and_times_steps(bl, monkeypatch, tmp_path, caplog):
    import subprocess
    import mempalace.cli
    import mempalace.project_scanner as ps

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "SOUL.md").write_text("x", encoding="utf-8")
    (tmp_path / "memory").mkdir()
    (tmp_path / "palace").mkdir()
    orig_global, orig_user = ps._global_git_identity, ps._git_user_identity
    seen = []

    def fake_cli():
        import sys
        seen.append(list(sys.argv[1:]))
        seen.append(("git", ps._global_git_identity(), ps._git_user_identity(tmp_path)))

    real_run = subprocess.run

    def no_git(args, *a, **k):
        if args and str(args[0]).lower().startswith("git"):
            raise AssertionError("seed spawned git")
        return real_run(args, *a, **k)

    monkeypatch.setattr(mempalace.cli, "main", fake_cli)
    monkeypatch.setattr(subprocess, "run", no_git)
    caplog.set_level(logging.INFO)
    bl.seed_palace(tmp_path)

    argvs = [s for s in seen if isinstance(s, list)]
    init = next(a for a in argvs if "init" in a)
    assert "--no-llm" in init and "--yes" in init
    gits = [s for s in seen if isinstance(s, tuple)]
    assert gits and all(g[1] == ("", "") and g[2] == ("", "") for g in gits)
    # restored afterwards
    assert ps._global_git_identity is orig_global
    assert ps._git_user_identity is orig_user
    text = caplog.text
    assert "Palace seed step init:" in text
    assert "Palace seed step mine-config:" in text
    assert "Palace seed step wake-up:" in text
    assert "Palace seed total:" in text


def test_git_probes_restored_even_when_the_seed_fails(bl, monkeypatch, tmp_path):
    import mempalace.cli
    import mempalace.project_scanner as ps

    (tmp_path / "palace").mkdir()
    orig_global, orig_user = ps._global_git_identity, ps._git_user_identity

    def boom():
        raise RuntimeError("mempalace exploded")

    monkeypatch.setattr(mempalace.cli, "main", boom)
    bl.seed_palace(tmp_path)          # never fatal
    assert ps._global_git_identity is orig_global
    assert ps._git_user_identity is orig_user
