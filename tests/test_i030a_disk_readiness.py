"""I-030 (a) · THE BODY MUST BE ABLE TO SEE ITS OWN DISK.

RED-FIRST. The wound (I-030, filed 2026-11-05, re-measured 2026-11-08): the
mechanical reaper shipped, but the mind is still blind to its own storage.
`/api/readiness` checks `['memory', 'dreams', 'tools']` — no disk report
anywhere — and `reaper.run()` logs `used_pct` only when it warns or reaps, so a
body in silent accretion cannot see itself filling up. The data root was 18 G of
a 96 G root at 68%; the venvs, archive, drone jobs and palace are four mouths
and nothing reports any of them.

WHAT IS PINNED HERE (behaviour, not snippets):
  - `readiness.check()` returns FOUR checks, in the order memory, dreams, tools,
    disk. The disk check measures FREE SPACE on the filesystem holding the data
    root and goes RED at the reaper's own threshold — one threshold in the body,
    not two that can drift apart.
  - `detail` names the numbers (`"68% used · 31 GB free"`), so the light is
    legible instead of merely coloured.
  - A disk that cannot be measured is `"check failed"` (red), never an exception
    and never a silent green: an unread instrument is not a passing one (S006).
  - The root is the caller's `data_root` when given, else `AEDELGARD_DATA_DIR`,
    else the user's home — the same derivation the rest of the harness uses, so
    `tower/app.py` needs no change to get a disk report.
  - The four per-directory sizes (venvs/archive/drone/palace) are deliberately
    NOT here: measuring them costs ~1.2 s over 6.5 G of venvs and this endpoint
    is polled every 20 s. Free space is one `statvfs`. The sizes belong in the
    boot-time report (a separate cut), not on a poll.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class _Loop:
    def is_running(self):
        return True


class _Sched:
    _loop = _Loop()


class _Usage:
    """What `shutil.disk_usage` returns: a plain triple, no behaviour needed."""

    def __init__(self, used, free, total):
        self.used, self.free, self.total = used, free, total


GB = 1024 ** 3


def _usage(used_pct, size=100):
    total = size * GB
    used = int(total * used_pct / 100)
    return _Usage(used, total - used, total)


def _check(**kw):
    """Call ``check`` with the disk leg isolated.

    NOTE (contract repair, 2026-11-09): ``palace_path=None`` means "we could not
    even find the palace" — the one place prod passes it is ``tower/app.py``'s
    fallback when the tools import threw — and memory is RED there, as
    tests/test_live_status_line.py has pinned since ec78caa. So the default here
    is deliberately ``None`` (a test that only reads the disk leg does not care),
    and any test that asserts the WHOLE verdict must hand in a green palace
    explicitly rather than lean on this default. The two that assert ``ready``
    below pass ``str(tmp_path)``: a real dir with no store yet is "palace
    reachable" (green) without needing a palace to exist.
    """
    from harness import readiness
    args = dict(palace_path=None, palace_off=False, scheduler=_Sched(),
                tool_defs=[{}], data_root="/tmp", disk_usage=lambda _p: _usage(50))
    args.update(kw)
    return readiness.check(**args)


def _disk(r):
    return {c["name"]: c for c in r["checks"]}["disk"]


# ── the shape ──────────────────────────────────────────────────────────

def test_disk_is_a_fourth_check_and_sits_last():
    r = _check()
    assert [c["name"] for c in r["checks"]] == ["memory", "scheduler", "tools", "disk"]


def test_a_healthy_disk_is_ok_and_names_its_own_numbers(tmp_path):
    r = _check(palace_path=str(tmp_path), disk_usage=lambda _p: _usage(68))
    d = _disk(r)
    assert d["ok"] is True
    assert "68% used" in d["detail"], d
    assert "32 GB free" in d["detail"], d
    assert r["ready"] is True


def test_a_full_disk_turns_the_check_red_and_the_light_with_it():
    r = _check(disk_usage=lambda _p: _usage(91))
    d = _disk(r)
    assert d["ok"] is False, "a body at 91% must not report a green light"
    assert "91% used" in d["detail"], d
    assert "— LOW" in d["detail"], d
    assert r["ready"] is False
    assert r["summary"].startswith("not ready: ")
    assert "disk (" in r["summary"]


def test_the_red_line_sits_exactly_where_the_reaper_warns():
    """ONE threshold in the body. Two constants that can drift is the wound."""
    from harness import readiness, reaper
    assert readiness.DISK_WARN_PCT == reaper.WARN_PCT

    at = _check(disk_usage=lambda _p: _usage(readiness.DISK_WARN_PCT, 50))
    under = _check(disk_usage=lambda _p: _usage(readiness.DISK_WARN_PCT - 1, 50))
    assert _disk(at)["ok"] is False, "at the threshold is already a warning"
    assert _disk(under)["ok"] is True


# ── an unread instrument is not a passing one (S006) ───────────────────

def test_an_unmeasurable_disk_is_check_failed_never_silently_green():
    def _boom(_p):
        raise OSError("statvfs: no such file or directory")

    r = _check(disk_usage=_boom)
    d = _disk(r)
    assert d["ok"] is False
    assert d["detail"] == "check failed"
    assert r["ready"] is False


def test_check_never_raises_even_with_garbage_disk_inputs():
    """The REAL instrument, fed a root that cannot be measured: a verdict, not a traceback.

    Deliberately no stub here — an injected healthy lambda would prove only that
    my own lambda does not raise (S006: an unread instrument is not a passing one).
    """
    import shutil

    for bad in (12345, object(), os.urandom(0)):
        r = _check(data_root=bad, disk_usage=shutil.disk_usage)
        assert set(r) >= {"ready", "checks", "summary"}
        d = _disk(r)
        assert d["ok"] is False, (bad, d)
        assert d["detail"] == "check failed", (bad, d)


# ── which filesystem is measured ───────────────────────────────────────

def test_the_callers_data_root_wins(monkeypatch):
    """An explicit root beats the environment — the same precedence the harness uses."""
    monkeypatch.setenv("AEDELGARD_DATA_DIR", "/definitely/not/this")
    seen = []

    def _usage(path):
        seen.append(path)
        return _Usage(0, 100 * GB, 100 * GB)

    _check(data_root="/tmp/wt-i030a-root", disk_usage=_usage)
    assert seen == ["/tmp/wt-i030a-root"], seen


def test_the_root_defaults_to_the_env_when_no_argument_is_given(monkeypatch):
    monkeypatch.setenv("AEDELGARD_DATA_DIR", "/env/derived/root")
    seen = []
    _check(data_root=None, disk_usage=lambda p: (seen.append(p) or _usage(10)))
    assert seen == ["/env/derived/root"], seen


def test_the_root_falls_back_to_home_when_the_env_is_absent(monkeypatch):
    monkeypatch.delenv("AEDELGARD_DATA_DIR", raising=False)
    seen = []
    _check(data_root=None, disk_usage=lambda p: (seen.append(p) or _usage(10)))
    assert seen == [os.path.expanduser("~")], seen


# ── the real instrument, on a real filesystem (S006) ───────────────────

def test_the_real_filesystem_is_actually_measured(tmp_path):
    """No injection, no stub: the shipped call runs `shutil.disk_usage`."""
    import shutil

    r = _check(data_root=str(tmp_path), disk_usage=shutil.disk_usage)
    d = _disk(r)
    assert d["detail"].endswith("GB free" if d["ok"] else "GB free — LOW"), d
    real_pct = round(shutil.disk_usage(str(tmp_path)).used * 100
                     / shutil.disk_usage(str(tmp_path)).total)
    assert f"{real_pct}% used" in d["detail"], (d, real_pct)


# ── the summary speaks all four ────────────────────────────────────────

def test_summary_names_every_check_when_all_are_well(tmp_path):
    r = _check(palace_path=str(tmp_path))
    assert r["summary"] == "memory, scheduler, tools and disk ready"
    assert r["ready"] is True


def test_disk_readiness_absolute_headroom():
    for free, expected in [(9, False), (10, True), (13, True)]:
        result = _disk(_check(disk_usage=lambda _p: _usage(100 - free)))
        assert result["ok"] is expected
        assert ("LOW" in result["detail"]) is (not expected)
