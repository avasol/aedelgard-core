"""SPEC_drone.md slice 4 — live proof of the AppContainer sandbox on REAL Windows.
Runs only on win32 with AEDELGARD_WIN_SANDBOX_LIVE=1 and python.org Python on PATH."""
import os
import shutil
import sys
import tempfile
import time

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("AEDELGARD_WIN_SANDBOX_LIVE") != "1",
    reason="live Windows AppContainer proof only")

from harness import drone_room as dr  # noqa: E402
from harness import drone_win as dw  # noqa: E402


@pytest.fixture
def env(tmp_path):
    home = os.path.expanduser("~")
    secret_dir = tempfile.mkdtemp(prefix="drone-secret-", dir=home)
    with open(os.path.join(secret_dir, "secret.txt"), "w") as fh:
        fh.write("SECRET")
    wd = tempfile.mkdtemp(prefix="drone-wd-")
    ledger = str(tmp_path / "drone_grants.json")
    yield {"home": home, "secret": secret_dir, "wd": wd, "ledger": ledger}
    shutil.rmtree(secret_dir, ignore_errors=True)
    shutil.rmtree(wd, ignore_errors=True)


def _run(env, script, timeout_s=60):
    run = dr.make_runner("appcontainer", env["home"], timeout_s=timeout_s,
                         ledger_path=env["ledger"])
    return run(["python", "-c", script], env["wd"])


def test_probe_passes(env):
    assert dr.probe_sandbox("appcontainer", env["home"], ledger_path=env["ledger"])["ok"]


def test_workspace_write_works(env):
    code, out = _run(env, "open('w.txt','w').write('x'); print('WROTE')")
    assert code == 0 and "WROTE" in out, out
    assert open(os.path.join(env["wd"], "w.txt")).read() == "x"


def test_home_file_is_unreadable(env):
    p = os.path.join(env["secret"], "secret.txt")
    code, out = _run(env, f"""
try:
    print(open({p!r}).read())
except OSError as e:
    print('DENIED', type(e).__name__)
""")
    assert "DENIED" in out and "SECRET" not in out, out


def test_home_dir_is_not_writable(env):
    p = os.path.join(env["secret"], "planted.txt")
    code, out = _run(env, f"""
try:
    open({p!r}, 'w').write('x'); print('WROTE')
except OSError:
    print('DENIED')
""")
    assert "DENIED" in out and not os.path.exists(p), out


def test_network_is_refused(env):
    code, out = _run(env, """
import socket
s = socket.socket(); s.settimeout(3)
try:
    s.connect(('1.1.1.1', 443)); print('NET')
except OSError:
    print('NONET')
""")
    assert "NONET" in out and "NET\\n" not in out.replace("NONET", ""), out


def test_grandchild_is_killed_on_timeout(env):
    marker = os.path.join(env["wd"], "late.txt")
    script = f"""
import subprocess, sys
subprocess.Popen([sys.executable, '-c',
    "import time; time.sleep(8); open({marker!r}, 'w').write('alive')"])
import time; time.sleep(60)
"""
    t0 = time.time()
    code, out = _run(env, script, timeout_s=3)
    assert code == 124 and time.time() - t0 < 30, (code, out)
    time.sleep(10)
    assert not os.path.exists(marker)


def test_no_grant_remains_afterwards(env):
    _run(env, "print('hi')")
    api = dw.default_api()
    sid = api.ensure_profile(dw.PROFILE_NAME)
    assert not api.has_grant(sid, env["wd"])
    exe = shutil.which("python")
    assert not api.has_grant(sid, os.path.dirname(exe))
    assert dw.GrantLedger(env["ledger"]).pending() == []


def test_a_planted_ledger_entry_is_swept(env):
    api = dw.default_api()
    sid = api.ensure_profile(dw.PROFILE_NAME)
    orphan = tempfile.mkdtemp(prefix="drone-orphan-")
    try:
        led = dw.GrantLedger(env["ledger"])
        led.record(sid, [{"path": orphan, "access": "full"}])
        api.grant(sid, orphan, "full")
        assert api.has_grant(sid, orphan)
        _run(env, "print('hi')")
        assert not api.has_grant(sid, orphan)
    finally:
        shutil.rmtree(orphan, ignore_errors=True)


def test_a_real_pytest_project_runs_in_the_container(env, tmp_path):
    """The drone's real path: a copied project, pytest inside the container,
    subprocess with DEVNULL, and the .env never copied."""
    src = tmp_path / "proj"
    (src / "tests").mkdir(parents=True)
    (src / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (src / ".env").write_text("SECRET=1")
    (src / "tests" / "test_calc.py").write_text(
        "import subprocess, sys\nfrom calc import add\n"
        "def test_add():\n    assert add(2, 3) == 5\n"
        "def test_child():\n    assert subprocess.run([sys.executable, '-c', 'print(1)'],"
        " stdin=subprocess.DEVNULL, capture_output=True).returncode == 0\n")
    wd = os.path.join(env["wd"], "job")
    copied = dr.prepare_workspace(str(src), wd)
    assert ".env" not in copied
    run = dr.make_runner("appcontainer", env["home"], timeout_s=120, ledger_path=env["ledger"])
    cmd = ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    code, out = run(cmd, wd)
    assert code == 1 and "1 failed, 1 passed" in out, out
    with open(os.path.join(wd, "calc.py"), "w") as fh:
        fh.write("def add(a, b):\n    return a + b\n")
    code, out = run(cmd, wd)
    assert code == 0 and "2 passed" in out, out
    ch = dr.changes(str(src), wd)
    assert ch["changed"] == ["calc.py"] and ch["added"] == [], ch


# ── slice 4b.2: ancestor attrs grants never re-walk the subtree ───────────

def test_attrs_grant_and_revoke_take_seconds_on_a_big_subtree(env):
    big = tempfile.mkdtemp(prefix="drone-big-", dir=env["home"])
    try:
        for i in range(60):
            d = os.path.join(big, f"d{i}")
            os.makedirs(d)
            for j in range(60):
                open(os.path.join(d, f"f{j}.txt"), "w").write("x")
        api = dw.default_api()
        sid = api.ensure_profile(dw.PROFILE_NAME)
        child = os.path.join(big, "d0", "f0.txt")
        before = api.has_grant(sid, child)
        t = time.monotonic()
        api.grant(sid, big, "attrs")
        assert api.has_grant(sid, big)
        api.revoke(sid, big, "attrs")
        elapsed = time.monotonic() - t
        assert not api.has_grant(sid, big)
        assert api.has_grant(sid, child) == before      # nothing leaked onto children
        assert elapsed < 5, elapsed
    finally:
        shutil.rmtree(big, ignore_errors=True)


def test_a_job_with_wd_under_the_profile_is_fast(env):
    wd = tempfile.mkdtemp(prefix="drone-wd-", dir=os.path.join(env["home"], "AppData", "Local", "Temp"))
    try:
        run = dr.make_runner("appcontainer", env["home"], timeout_s=60, ledger_path=env["ledger"])
        t = time.monotonic()
        code, out = run(["python", "-c", "open('w','w').write('x'); print('ok')"], wd)
        assert code == 0, out
        assert time.monotonic() - t < 30
    finally:
        shutil.rmtree(wd, ignore_errors=True)


# ── slice 4b.1: an install-manager launcher is resolved, never run inside ──

def test_launcher_with_a_sidecar_runs_the_real_interpreter(env, tmp_path):
    bindir = tmp_path / "Python" / "bin"
    bindir.mkdir(parents=True)
    fake = bindir / "python.exe"
    shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "where.exe"), fake)
    (bindir / "python.exe.__target__").write_text(sys.executable + "\n")
    run = dr.make_runner("appcontainer", env["home"], timeout_s=60, ledger_path=env["ledger"])
    code, out = run([str(fake), "-c", "import sys; print('REAL', sys.version_info[0])"], env["wd"])
    assert code == 0 and "REAL 3" in out, out
