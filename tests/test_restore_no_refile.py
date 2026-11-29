"""A RESTORED MIND MUST NOT RE-FILE ITS MEMORIES (2026-10-06).

The wound (twin evaluation, 2026-10-05): a mind restored onto a fresh body
re-filed every daily log it carried — ~1,700 duplicate drawers in minutes.
Two causes, both guarded here:

  1. mempalace dedups by the ABSOLUTE source path of the staged copy. On a
     new machine (or a new data root) the stage path differs, so nothing
     matches and everything is filed again.
  2. restore_mind_zip wrote every file with a fresh mtime, so the gleaner's
     "touched in the last 14 days" window swallowed the whole history.

The cure: a content ledger that rides inside the mind (memory/gleaned_logs.json,
{daily-log filename: sha256 of its bytes}). A log whose bytes are already in
the ledger is never staged again, whatever machine or path it now lives on.
A restore that arrives without a ledger adopts every daily log it carried
(they were the source mind's, already filed there). Restored files keep the
mtime stored in the zip.

Every test MOCKS mine_batch_dir (see test_gleaner.py for why).
"""
import asyncio
import hashlib
import io
import json
import os
import time
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock

from harness import mind_sync, palace

LEDGER = "gleaned_logs.json"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _zip(entries: dict, stamp=(2026, 1, 2, 3, 4, 6)) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name, date_time=stamp)
            z.writestr(info, data)
    return buf.getvalue()


def _ledger(memory: Path) -> dict:
    return json.loads((memory / LEDGER).read_text(encoding="utf-8"))


# ── restore ──────────────────────────────────────────────────────────

def test_restore_preserves_zip_mtime(tmp_path):
    zb = _zip({"memory/2026-01-02.md": b"- old day"})
    mind_sync.restore_mind_zip(tmp_path, zb)
    f = tmp_path / "memory" / "2026-01-02.md"
    want = time.mktime((2026, 1, 2, 3, 4, 6, 0, 0, -1))
    assert abs(f.stat().st_mtime - want) < 3


def test_restore_without_ledger_adopts_carried_logs(tmp_path):
    a, b = b"- day one", b"- day two"
    zb = _zip({"memory/2026-10-01.md": a, "memory/2026-10-02.md": b,
               "memory/notes.md": b"not a log", "palace/x.bin": b"\0"})
    mind_sync.restore_mind_zip(tmp_path, zb)
    led = _ledger(tmp_path / "memory")
    assert led == {"2026-10-01.md": _sha(a), "2026-10-02.md": _sha(b)}


def test_restore_keeps_the_source_ledger(tmp_path):
    a, b = b"- filed on the source", b"- never filed on the source"
    src_ledger = json.dumps({"2026-10-01.md": _sha(a)})
    zb = _zip({"memory/2026-10-01.md": a, "memory/2026-10-02.md": b,
               f"memory/{LEDGER}": src_ledger})
    mind_sync.restore_mind_zip(tmp_path, zb)
    led = _ledger(tmp_path / "memory")
    assert led == {"2026-10-01.md": _sha(a)}   # the unfiled log stays unfiled


# ── staging ──────────────────────────────────────────────────────────

def _mem(tmp_path, logs: dict) -> Path:
    mem = tmp_path / "memory"
    mem.mkdir(exist_ok=True)
    for name, data in logs.items():
        (mem / name).write_bytes(data)
    return mem


def test_stage_skips_logs_already_in_ledger(tmp_path):
    a, b = b"- filed", b"- new"
    mem = _mem(tmp_path, {"2026-10-01.md": a, "2026-10-02.md": b})
    (mem / LEDGER).write_text(json.dumps({"2026-10-01.md": _sha(a)}))
    stage = palace.stage_daily_logs(mem, tmp_path / "stage")
    assert stage is not None
    assert sorted(p.name for p in stage.iterdir()) == ["2026-10-02.md"]


def test_stage_returns_none_when_everything_is_ledgered(tmp_path):
    a = b"- filed"
    mem = _mem(tmp_path, {"2026-10-01.md": a})
    (mem / LEDGER).write_text(json.dumps({"2026-10-01.md": _sha(a)}))
    assert palace.stage_daily_logs(mem, tmp_path / "stage") is None


def test_stage_restages_a_log_whose_bytes_changed(tmp_path):
    mem = _mem(tmp_path, {"2026-10-01.md": b"- grew today"})
    (mem / LEDGER).write_text(json.dumps({"2026-10-01.md": _sha(b"- old")}))
    stage = palace.stage_daily_logs(mem, tmp_path / "stage")
    assert stage is not None and (stage / "2026-10-01.md").is_file()


def test_stage_tolerates_a_corrupt_ledger(tmp_path):
    mem = _mem(tmp_path, {"2026-10-01.md": b"- a"})
    (mem / LEDGER).write_text("{not json")
    stage = palace.stage_daily_logs(mem, tmp_path / "stage")
    assert stage is not None


# ── recording after a successful mine ───────────────────────────────

def test_successful_glean_records_and_second_glean_mines_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("PALACE_ARCHIVE_ROOT", str(tmp_path / "archive"))
    mock = AsyncMock(return_value=True)
    monkeypatch.setattr(palace, "mine_batch_dir", mock)
    a = b"- a day"
    mem = _mem(tmp_path, {"2026-10-01.md": a})
    asyncio.run(palace.glean_unmined_days(str(mem)))
    assert mock.await_count == 1
    assert _ledger(mem) == {"2026-10-01.md": _sha(a)}
    # a new machine: different stage root, fresh mtime — still nothing to file
    monkeypatch.setenv("PALACE_ARCHIVE_ROOT", str(tmp_path / "elsewhere"))
    os.utime(mem / "2026-10-01.md", None)
    asyncio.run(palace.glean_unmined_days(str(mem)))
    assert mock.await_count == 1


def test_failed_mine_records_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("PALACE_ARCHIVE_ROOT", str(tmp_path / "archive"))
    monkeypatch.setattr(palace, "mine_batch_dir", AsyncMock(return_value=False))
    mem = _mem(tmp_path, {"2026-10-01.md": b"- a"})
    asyncio.run(palace.glean_unmined_days(str(mem)))
    assert not (mem / LEDGER).exists() or _ledger(mem) == {}


def test_goodnight_archive_records_too(monkeypatch, tmp_path):
    monkeypatch.setenv("PALACE_ARCHIVE_ROOT", str(tmp_path / "archive"))
    monkeypatch.setattr(palace, "mine_batch_dir", AsyncMock(return_value=True))
    a = b"- night"
    mem = _mem(tmp_path, {"2026-10-01.md": a})
    asyncio.run(palace.archive_daily_logs(str(mem)))
    assert _ledger(mem) == {"2026-10-01.md": _sha(a)}


# ── the whole journey ───────────────────────────────────────────────

def test_round_trip_backup_restore_files_nothing_twice(monkeypatch, tmp_path):
    monkeypatch.setenv("PALACE_ARCHIVE_ROOT", str(tmp_path / "archive_a"))
    monkeypatch.setattr(palace, "mine_batch_dir", AsyncMock(return_value=True))
    src = tmp_path / "A"
    (src / "palace").mkdir(parents=True)
    mem = _mem(src, {"2026-10-01.md": b"- one", "2026-10-02.md": b"- two"})
    asyncio.run(palace.glean_unmined_days(str(mem)))
    zb = mind_sync.build_mind_zip(src)
    dst = tmp_path / "B"
    mind_sync.restore_mind_zip(dst, zb)
    assert palace.stage_daily_logs(dst / "memory", tmp_path / "stage_b") is None


def test_ledger_records_what_was_mined_not_what_came_after(monkeypatch, tmp_path):
    """A log that grows WHILE the mine runs must be staged again next time:
    the ledger holds the bytes that were actually filed (the staged copy),
    never the newer bytes in memory/."""
    monkeypatch.setenv("PALACE_ARCHIVE_ROOT", str(tmp_path / "archive"))
    mem = _mem(tmp_path, {"2026-10-01.md": b"- morning"})

    async def mine_and_meanwhile_append(stage, **kw):
        with open(mem / "2026-10-01.md", "ab") as fh:
            fh.write(b"\n- written during the mine")
        return True
    monkeypatch.setattr(palace, "mine_batch_dir", mine_and_meanwhile_append)
    asyncio.run(palace.glean_unmined_days(str(mem)))
    assert _ledger(mem) == {"2026-10-01.md": _sha(b"- morning")}
    assert palace.stage_daily_logs(mem, tmp_path / "archive" / "daily_logs") is not None


def test_restore_still_returns_the_file_count(tmp_path):
    zb = _zip({"memory/2026-10-01.md": b"- a"})
    assert mind_sync.restore_mind_zip(tmp_path, zb) == 1
