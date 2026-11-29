"""THE LIVERY L2 — rasterise a turn card to PNG, locally, never an error.

Contract (docs/SPEC_livery.md, L2):
- The frozen core never imports Playwright. Rendering runs in the TOOLSHED's
  own python (harness.toolshed.venv_bin()) as a child process: card HTML on
  stdin (utf-8), PNG bytes on stdout, PLAYWRIGHT_BROWSERS_PATH in its env.
- rasterise()/card_png() NEVER raise. Any absence or failure (no shed python,
  non-zero exit, timeout, OSError, output that is not a PNG) returns None, and
  the surface falls back to native text.
- The child blocks every network request (route + abort) and launches
  chromium without its sandbox (the body is a user-owned local process).
- A timeout kills the child's whole process tree: no orphaned chromium.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness import livery
from harness import livery_render as lr

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _env(origin="mind"):
    return livery.envelope("Hello **there**.", origin, "complete",
                           move="yours", move_text="review the patch")


# ── shed discovery ──────────────────────────────────────────────────────────

def test_shed_python_none_when_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(lr.toolshed, "venv_bin", lambda: tmp_path / "nope")
    assert lr.shed_python() is None


def test_shed_python_found(monkeypatch, tmp_path):
    name = "python.exe" if os.name == "nt" else "python"
    (tmp_path / name).write_text("")
    monkeypatch.setattr(lr.toolshed, "venv_bin", lambda: tmp_path)
    assert lr.shed_python() == str(tmp_path / name)


# ── rasterise: seams and fallbacks ──────────────────────────────────────────

def test_no_shed_python_returns_none_without_spawning(monkeypatch):
    monkeypatch.setattr(lr, "shed_python", lambda: None)
    called = []
    monkeypatch.setattr(lr, "_run_child", lambda *a, **k: called.append(1))
    assert lr.rasterise("<html></html>") is None
    assert called == []


def test_success_returns_png_and_passes_html_on_stdin(monkeypatch):
    seen = {}

    def fake(args, input_bytes, env, timeout):
        seen.update(args=args, input=input_bytes, env=env, timeout=timeout)
        return 0, PNG

    monkeypatch.setattr(lr, "_run_child", fake)
    out = lr.rasterise("<p>é ✓</p>", python="/shed/python", timeout=7.0)
    assert out == PNG
    assert seen["args"][0] == "/shed/python"
    assert seen["input"] == "<p>é ✓</p>".encode("utf-8")
    assert seen["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(lr.toolshed.BROWSERS_DIR)
    assert seen["timeout"] == 7.0


@pytest.mark.parametrize("rc,out", [(1, PNG), (0, b""), (0, b"not a png"), (0, None)])
def test_failed_or_non_png_child_returns_none(monkeypatch, rc, out):
    monkeypatch.setattr(lr, "_run_child", lambda *a, **k: (rc, out))
    assert lr.rasterise("<html></html>", python="/shed/python") is None


@pytest.mark.parametrize("exc", [
    subprocess.TimeoutExpired(cmd="x", timeout=1), OSError("boom"),
    RuntimeError("anything"), ValueError("bad")])
def test_child_exceptions_never_escape(monkeypatch, exc):
    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(lr, "_run_child", boom)
    assert lr.rasterise("<html></html>", python="/shed/python") is None


def test_card_png_renders_the_envelope(monkeypatch):
    seen = {}

    def fake(args, input_bytes, env, timeout):
        seen["html"] = input_bytes.decode("utf-8")
        return 0, PNG

    monkeypatch.setattr(lr, "_run_child", fake)
    monkeypatch.setattr(lr, "shed_python", lambda: "/shed/python")
    env = _env("system")
    assert lr.card_png(env) == PNG
    assert seen["html"] == livery.render_html(env)
    assert livery.NOT_WRITTEN_BY_THE_MIND in seen["html"]


def test_card_png_never_raises_on_bad_envelope(monkeypatch):
    monkeypatch.setattr(lr, "shed_python", lambda: "/shed/python")
    monkeypatch.setattr(lr, "_run_child", lambda *a, **k: (0, PNG))
    assert lr.card_png({"origin": "nonsense"}) is None


# ── the child script's safety properties ────────────────────────────────────

def test_child_script_blocks_network_and_targets_the_card():
    s = lr.CHILD_SCRIPT
    assert "route(" in s and "abort" in s
    assert ".card" in s
    assert "chromium_sandbox=False" in s or "--no-sandbox" in s
    assert "stdout.buffer" in s
    assert "http://" not in s and "https://" not in s


# ── process-tree hygiene on timeout ─────────────────────────────────────────

def test_run_child_times_out_quickly():
    t0 = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        lr._run_child([sys.executable, "-c", "import time; time.sleep(30)"],
                      b"", dict(os.environ), timeout=1.0)
    assert time.monotonic() - t0 < 10


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group check")
def test_run_child_timeout_kills_grandchildren(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    code = (
        "import subprocess, sys, time;"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid));"
        "time.sleep(60)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        lr._run_child([sys.executable, "-c", code], b"", dict(os.environ), timeout=2.0)
    deadline = time.monotonic() + 5
    while not pidfile.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    pid = int(pidfile.read_text())
    gone = False
    for _ in range(50):
        try:
            os.kill(pid, 0)
            # a zombie reaped by init also counts as gone once it disappears
            time.sleep(0.1)
        except ProcessLookupError:
            gone = True
            break
    assert gone, "grandchild survived the timeout (orphaned chromium risk)"


def test_run_child_returns_rc_and_stdout():
    rc, out = lr._run_child(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()[::-1])"],
        b"abc", dict(os.environ), timeout=10.0)
    assert rc == 0 and out == b"cba"


# ── real render, when this machine has a shed with playwright + chromium ────

def _real_shed_ready():
    py = lr.shed_python()
    if not py or not lr.toolshed.BROWSERS_DIR.exists():
        return False
    try:
        return subprocess.run([py, "-c", "import playwright"], timeout=20,
                              capture_output=True).returncode == 0
    except Exception:
        return False


@pytest.mark.skipif(not _real_shed_ready(), reason="no shed playwright/chromium here")
def test_real_card_png_is_a_png_of_card_width():
    png = lr.card_png(_env(), timeout=60.0)
    assert png and png.startswith(b"\x89PNG\r\n\x1a\n")
    width = int.from_bytes(png[16:20], "big")
    height = int.from_bytes(png[20:24], "big")
    assert width >= 600 and height >= 150
