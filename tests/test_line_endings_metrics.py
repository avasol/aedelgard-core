"""Acceptance tests for per-machine CRLF line-ending metrics and /api/vitals.

Records live CRLF shell failures caught (``source="shell"``) alongside breakage
prevented by the drone room (``source="drone_preserve"`` and
``source="drone_eol_only"``) in ``<data_root>/line_endings.jsonl`` (per-machine,
beside ``wakings.jsonl``, never storing file paths or contents), and exposes the
30-day rollup through ``GET /api/vitals`` as ``line_endings_30d``.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from flask import Flask

from harness import drone_room, line_endings
from tower import status_routes


class _Room:
    """Minimal Room stub matching tests/test_line_endings.py."""

    def __init__(self, wd):
        self.wd = str(wd)

    def _is_protected(self, path):
        return False

    def _resolve(self, path, must_exist=False):
        return str(self.wd + "/" + path)


def _vitals_app(agent):
    app = Flask(__name__)

    @app.route("/healthz")
    def healthz():
        return {"ok": True, "mind": "1.28.185-mind", "shell": "0.28.6"}

    status_routes.register_status(app, agent)
    return app


def test_record_and_summary_window_and_corruption_tolerance(tmp_path):
    now = datetime(2026, 12, 15, 19, 0, 0)
    # Inside 30-day window
    line_endings.record(tmp_path, "shell", "bash_cr", count=1, now=now - timedelta(days=2))
    line_endings.record(tmp_path, "shell", "patch_crlf", count=2, now=now - timedelta(days=1))
    line_endings.record(tmp_path, "drone_preserve", "replace_in_file", count=3, now=now)
    line_endings.record(tmp_path, "drone_eol_only", "changes", count=4, now=now)
    # Outside 30-day window (must be excluded)
    line_endings.record(tmp_path, "shell", "shebang_cr", count=5, now=now - timedelta(days=45))
    # Zero/negative counts must be ignored
    line_endings.record(tmp_path, "shell", "bash_cr", count=0, now=now)
    line_endings.record(tmp_path, "shell", "bash_cr", count=-2, now=now)

    # Inject malformed JSONL line to verify tolerance
    log_path = tmp_path / line_endings.NAME
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write("{not valid json\n")
        fh.write(json.dumps({"at": "not-a-date", "source": "shell", "kind": "bash_cr", "count": 9}) + "\n")

    got = line_endings.summary(tmp_path, days=30, now=now)
    assert got == {
        "window_days": 30,
        "shell_failures": 3,
        "drone_preserved": 3,
        "drone_eol_only": 4,
        "by_kind": {
            "bash_cr": 1,
            "patch_crlf": 2,
            "replace_in_file": 3,
            "changes": 4,
        },
    }

    # Verify rows never contain file paths or raw content keys
    lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.startswith('{"at": "2026')]
    assert len(lines) == 5
    for ln in lines:
        row = json.loads(ln)
        assert set(row.keys()) == {"at", "source", "kind", "count"}


def test_summary_missing_file_and_record_never_raises(tmp_path):
    empty = line_endings.summary(tmp_path, days=30)
    assert empty == {
        "window_days": 30,
        "shell_failures": 0,
        "drone_preserved": 0,
        "drone_eol_only": 0,
        "by_kind": {},
    }
    assert line_endings.summary(None, days=30) == empty
    # Record with None or non-existent parent must not raise
    line_endings.record(None, "shell", "bash_cr")
    line_endings.record(tmp_path / "does_not_exist" / "nested", "shell", "bash_cr")


def test_hint_records_all_four_shell_kinds_via_env_and_stays_quiet_when_clean(tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    data_root.mkdir()
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(data_root))

    work = tmp_path / "work"
    work.mkdir()
    (work / "bad.txt").write_bytes(b"a\r\nb\r\n")

    assert "[line endings]" in line_endings.hint("run.sh: line 2: $'\\r': command not found")
    assert "[line endings]" in line_endings.hint("/bin/bash^M: bad interpreter: No such file or directory")
    assert "[line endings]" in line_endings.hint("error: bad.txt: patch does not apply\n", cwd=work)
    assert "[line endings]" in line_endings.hint("--- a/f\n+++ b/f\n@@ -1 +1 @@\n-one\r\n+one\n")
    # Clean output must not record anything
    assert line_endings.hint("all tests passed\n") == ""

    got = line_endings.summary(data_root, days=30)
    assert got["shell_failures"] == 4
    assert got["by_kind"] == {
        "bash_cr": 1,
        "shebang_cr": 1,
        "patch_crlf": 1,
        "eol_only_diff": 1,
    }


def test_drone_room_records_preserved_crlf_and_eol_only_changes(tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    data_root.mkdir()
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(data_root))

    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "win.txt").write_bytes(b"one\r\ntwo\r\n")
    (wd / "unix.txt").write_bytes(b"one\ntwo\n")
    room = _Room(wd)

    # CRLF edits should record; LF edits and brand-new files should not
    drone_room.Room.replace_in_file(room, "win.txt", "one\ntwo\n", "one\n2\n")
    drone_room.Room.replace_in_file(room, "unix.txt", "one\ntwo\n", "one\n2\n")
    drone_room.Room.write_file(room, "win.txt", "alpha\nbeta\n")
    drone_room.Room.write_file(room, "unix.txt", "alpha\nbeta\n")
    drone_room.Room.write_file(room, "brand_new.txt", "fresh\n")

    # changes() with 2 eol-only files should record count=2
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "a.txt").write_bytes(b"x\r\ny\r\n")
    (dst / "a.txt").write_bytes(b"x\ny\n")
    (src / "b.txt").write_bytes(b"p\r\nq\r\n")
    (dst / "b.txt").write_bytes(b"p\nq\n")
    ch = drone_room.changes(src, dst)
    assert ch["eol_only"] == ["a.txt", "b.txt"]

    # changes() with no eol-only files should not add to drone_eol_only
    (src / "c.txt").write_bytes(b"same\n")
    (dst / "c.txt").write_bytes(b"same\n")
    ch2 = drone_room.changes(dst, dst)
    assert ch2["eol_only"] == []

    got = line_endings.summary(data_root, days=30)
    assert got["shell_failures"] == 0
    assert got["drone_preserved"] == 2
    assert got["drone_eol_only"] == 2
    assert got["by_kind"] == {
        "replace_in_file": 1,
        "write_file": 1,
        "changes": 2,
    }


def test_vitals_exposes_line_endings_30d_and_stays_read_only(tmp_path):
    mem_dir = tmp_path / "memory"
    mem_dir.mkdir()
    agent = SimpleNamespace(memory=SimpleNamespace(memory_dir=str(mem_dir)), conversations={})
    app = _vitals_app(agent)
    client = app.test_client()

    # Before any events: zeroed summary and no file created on disk
    r0 = client.get("/api/vitals")
    assert r0.status_code == 200
    body0 = r0.get_json()
    assert body0["line_endings_30d"] == {
        "window_days": 30,
        "shell_failures": 0,
        "drone_preserved": 0,
        "drone_eol_only": 0,
        "by_kind": {},
    }
    assert not (tmp_path / line_endings.NAME).exists()

    # After recording events: reflected in /api/vitals
    line_endings.record(tmp_path, "shell", "bash_cr", count=2)
    line_endings.record(tmp_path, "drone_preserve", "write_file", count=1)
    line_endings.record(tmp_path, "drone_eol_only", "changes", count=3)

    r1 = client.get("/api/vitals")
    assert r1.status_code == 200
    assert r1.get_json()["line_endings_30d"] == {
        "window_days": 30,
        "shell_failures": 2,
        "drone_preserved": 1,
        "drone_eol_only": 3,
        "by_kind": {
            "bash_cr": 2,
            "write_file": 1,
            "changes": 3,
        },
    }

    # Without an agent: None
    r_none = _vitals_app(None).test_client().get("/api/vitals")
    assert r_none.status_code == 200
    assert r_none.get_json()["line_endings_30d"] is None


def test_default_data_root_returns_none_without_body_env(tmp_path, monkeypatch):
    for var in ("AEDELGARD_DATA_DIR", "AEDELGARD_DOTENV", "AEDELGARD_CONFIG_DIR"):
        monkeypatch.delenv(var, raising=False)
    assert line_endings.default_data_root() is None

    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(tmp_path / "config"))
    assert line_endings.default_data_root() == tmp_path

    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / "alt" / ".env"))
    assert line_endings.default_data_root() == tmp_path / "alt"

    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path / "primary"))
    assert line_endings.default_data_root() == tmp_path / "primary"
