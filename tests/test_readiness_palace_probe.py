"""Readiness must prove the palace can be READ, not merely that it exists.

RED-FIRST (I-022, half B). Measured live 2026-11-04: `/api/readiness` answered
"memory, dreams and tools ready" while `palace_taxonomy` was dead with
"too many SQL variables" — the light was green over a blind instrument because
`_memory()` only checked that the palace DIRECTORY existed and was readable.
Existence is not function.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class _Loop:
    def is_running(self):
        return True


class _Sched:
    _loop = _Loop()


def _check(**kw):
    from harness import readiness
    args = dict(palace_path=None, palace_off=False, scheduler=_Sched(), tool_defs=[{}])
    args.update(kw)
    return readiness.check(**args)


def _palace_dir_with_db(tmp_path):
    """A palace directory that carries a database file (so the probe applies)."""
    p = tmp_path / "palace"
    p.mkdir()
    (p / "chroma.sqlite3").write_bytes(b"")
    return p


def test_unreadable_palace_turns_the_light_red(tmp_path, monkeypatch):
    """A palace whose instrument is blind must NOT report ready."""
    from harness import readiness
    p = _palace_dir_with_db(tmp_path)

    def _boom(_path):
        raise RuntimeError("too many SQL variables")

    monkeypatch.setattr(readiness, "_probe_palace_readable", _boom)
    r = _check(palace_path=str(p))
    mem = r["checks"][0]
    assert mem["ok"] is False, "readiness stayed green over a blind instrument"
    assert "unreadable" in mem["detail"], mem
    assert r["ready"] is False


def test_readable_palace_reports_ready_with_the_count(tmp_path, monkeypatch):
    from harness import readiness
    p = _palace_dir_with_db(tmp_path)
    monkeypatch.setattr(readiness, "_probe_palace_readable", lambda _p: 1234)
    r = _check(palace_path=str(p))
    mem = r["checks"][0]
    assert mem["ok"] is True
    assert "1234" in mem["detail"], mem


def test_empty_directory_is_a_legitimate_fresh_body(tmp_path, monkeypatch):
    """No database yet is not a failure — a fresh body has nothing to read."""
    from harness import readiness
    empty = tmp_path / "fresh"
    empty.mkdir()

    def _must_not_run(_p):
        raise AssertionError("probe ran on a palace with no database")

    monkeypatch.setattr(readiness, "_probe_palace_readable", _must_not_run)
    from types import SimpleNamespace
    healthy = SimpleNamespace(total=100 << 30, used=40 << 30, free=60 << 30)
    r = _check(palace_path=str(empty), disk_usage=lambda _: healthy)
    assert r["checks"][0]["ok"] is True
    assert r["ready"] is True


def test_missing_palace_still_names_itself(tmp_path):
    r = _check(palace_path=str(tmp_path / "gone"))
    assert r["checks"][0]["detail"] == "palace missing"
    assert r["ready"] is False
