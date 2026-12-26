"""I-030 — THE REAPER: storage on the body root grows and nothing prunes it.

Measured 2026-11-05/06: venvs/ held 23 project venvs (~655 MB each), 13 of
them for projects whose directory no longer exists (/tmp worktrees long
gone); drone/jobs/ held 276 job copies, ~1.3 GB of them older than 14 days
for jobs that ended long ago. Nothing reaped them and nothing reported it.

The cure is a RULE over machine-readable facts (scar S002), run by the
scheduler, never by the keeper. It reaps ONLY rebuildable scaffolding:

  1. venvs/<16-hex digest>/ whose aedelgard-venv.json names a project path
     that no longer exists. ensure_venv rebuilds a venv on demand.
  2. drone/jobs/<12-hex id>/work/ for a job that has ENDED (no
     drone/running/<id>.json) and whose brief.json is older than 14 days.
     brief.json is KEPT: it is the record; the patch lives in done/delivered.

Anything unrecognised is KEPT. archive/, palace/, memory/, mind*/ are never
touched. Every reap is logged to logs/reaper.jsonl; one REAPER line lands in
the daily log when something was reaped or the disk is >= 85% used.
"""

import ast
import asyncio
import json
import os
import sys
import time
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import reaper  # noqa: E402

DAY = 86400.0
NOW = 1_800_000_000.0  # a fixed clock; files are aged relative to it
DU = namedtuple("DU", "total used free")


def _healthy_disk(_path):
    return DU(total=100, used=50, free=50)


def _full_disk(_path):
    return DU(total=100, used=90, free=10)


def _venv(root, digest, project):
    d = root / "venvs" / digest
    (d / "lib").mkdir(parents=True)
    (d / "lib" / "payload.bin").write_bytes(b"x" * 4096)
    (d / "aedelgard-venv.json").write_text(json.dumps(
        {"project": str(project), "runtime_version": "3.13", "created_at": "2026-10-20T00:00:00Z"}))
    return d


def _job(root, job_id, age_days, running=False):
    j = root / "drone" / "jobs" / job_id
    (j / "work" / "pkg").mkdir(parents=True)
    (j / "work" / "pkg" / "big.py").write_bytes(b"y" * 8192)
    brief = j / "brief.json"
    brief.write_text(json.dumps({"composed_at": "2026-10-01T00:00:00Z"}))
    t = NOW - age_days * DAY
    os.utime(brief, (t, t))
    os.utime(j, (t, t))
    if running:
        r = root / "drone" / "running"
        r.mkdir(parents=True, exist_ok=True)
        (r / f"{job_id}.json").write_text("{}")
    return j


def _root(tmp_path):
    root = tmp_path / "data"
    (root / "memory").mkdir(parents=True)
    return root


# ── venvs ────────────────────────────────────────────────────────────────────

def test_orphan_venv_is_planned_live_venv_is_not(tmp_path):
    root = _root(tmp_path)
    live_project = tmp_path / "proj"
    live_project.mkdir()
    orphan = _venv(root, "aaaaaaaaaaaaaaaa", tmp_path / "gone-worktree")
    live = _venv(root, "bbbbbbbbbbbbbbbb", live_project)

    items = reaper.plan(root, now=NOW)
    paths = {i["path"] for i in items}
    assert str(orphan) in paths
    assert str(live) not in paths
    item = next(i for i in items if i["path"] == str(orphan))
    assert item["kind"] == "venv"
    assert item["bytes"] >= 4096
    assert "gone-worktree" in item["reason"]


def test_unrecognised_venv_dirs_are_kept(tmp_path):
    root = _root(tmp_path)
    # no marker
    (root / "venvs" / "cccccccccccccccc" / "lib").mkdir(parents=True)
    # unreadable marker
    bad = root / "venvs" / "dddddddddddddddd"
    bad.mkdir(parents=True)
    (bad / "aedelgard-venv.json").write_text("{not json")
    # marker without a project
    noproj = root / "venvs" / "eeeeeeeeeeeeeeee"
    noproj.mkdir(parents=True)
    (noproj / "aedelgard-venv.json").write_text(json.dumps({"runtime_version": "3.13"}))
    # a name that is not a digest, even with an orphan marker
    _venv(root, "not-a-digest", tmp_path / "gone")
    assert reaper.plan(root, now=NOW) == []


def test_symlinked_venv_is_never_followed(tmp_path):
    root = _root(tmp_path)
    target = _venv(tmp_path / "elsewhere", "ffffffffffffffff", tmp_path / "gone")
    (root / "venvs").mkdir(parents=True)
    link = root / "venvs" / "ffffffffffffffff"
    if os.name == "nt":                      # a symlink needs a privilege there; a junction does not
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link)
    assert reaper.plan(root, now=NOW) == []


# ── drone job copies ─────────────────────────────────────────────────────────

def test_old_ended_job_work_is_planned_young_and_running_are_not(tmp_path):
    root = _root(tmp_path)
    old = _job(root, "0123456789ab", age_days=20)
    young = _job(root, "123456789abc", age_days=3)
    running_old = _job(root, "23456789abcd", age_days=30, running=True)

    items = reaper.plan(root, now=NOW)
    paths = {i["path"] for i in items}
    assert str(old / "work") in paths
    assert str(young / "work") not in paths
    assert str(running_old / "work") not in paths
    item = next(i for i in items if i["path"] == str(old / "work"))
    assert item["kind"] == "drone_work"
    assert item["bytes"] >= 8192


def test_job_age_threshold_is_configurable(tmp_path):
    root = _root(tmp_path)
    j = _job(root, "0123456789ab", age_days=5)
    assert reaper.plan(root, now=NOW) == []
    assert {i["path"] for i in reaper.plan(root, now=NOW, job_age_days=4)} == {str(j / "work")}


def test_non_id_job_dirs_are_kept(tmp_path):
    root = _root(tmp_path)
    _job(root, "trial-9992832531ae", age_days=60)
    _job(root, "NOT-AN-ID", age_days=60)
    assert reaper.plan(root, now=NOW) == []


def test_plan_deletes_nothing(tmp_path):
    root = _root(tmp_path)
    orphan = _venv(root, "aaaaaaaaaaaaaaaa", tmp_path / "gone")
    old = _job(root, "0123456789ab", age_days=20)
    assert len(reaper.plan(root, now=NOW)) == 2
    assert orphan.exists() and (old / "work").exists()


# ── run: reap, log, report ───────────────────────────────────────────────────

def test_run_reaps_keeps_brief_and_logs_every_item(tmp_path):
    root = _root(tmp_path)
    orphan = _venv(root, "aaaaaaaaaaaaaaaa", tmp_path / "gone")
    old = _job(root, "0123456789ab", age_days=20)

    out = reaper.run(root, now=NOW, disk_usage=_healthy_disk)

    assert not orphan.exists()
    assert not (old / "work").exists()
    assert (old / "brief.json").exists(), "brief.json is the record and must survive"
    assert len(out["reaped"]) == 2
    assert out["freed_bytes"] >= 4096 + 8192

    lines = (root / "logs" / "reaper.jsonl").read_text().strip().splitlines()
    rows = [json.loads(l) for l in lines]
    assert {r["path"] for r in rows} == {str(orphan), str(old / "work")}
    for r in rows:
        assert {"ts", "kind", "path", "bytes", "reason"} <= set(r)


def test_run_never_touches_the_mind_or_memory(tmp_path):
    root = _root(tmp_path)
    keep = []
    for rel in ("archive/conv/a.md", "palace/chroma.sqlite3", "memory/2026-11-06.md",
                "mind/harness/x.py", "mind.old/harness/x.py", "mind-1.28.60-rotated/x.py"):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("keep")
        t = NOW - 400 * DAY
        os.utime(p, (t, t))
        keep.append(p)
    _venv(root, "aaaaaaaaaaaaaaaa", tmp_path / "gone")
    reaper.run(root, now=NOW, disk_usage=_healthy_disk)
    for p in keep:
        assert p.exists(), p


def test_daily_log_line_when_something_was_reaped(tmp_path):
    root = _root(tmp_path)
    _venv(root, "aaaaaaaaaaaaaaaa", tmp_path / "gone")
    reaper.run(root, now=NOW, disk_usage=_healthy_disk)
    day = time.strftime("%Y-%m-%d", time.localtime(NOW))
    text = (root / "memory" / f"{day}.md").read_text()
    assert "REAPER" in text
    assert "50%" in text


def test_daily_log_line_when_disk_is_full_even_with_nothing_to_reap(tmp_path):
    root = _root(tmp_path)
    out = reaper.run(root, now=NOW, disk_usage=_full_disk)
    assert out["reaped"] == []
    assert out["warn"] is True
    assert out["used_pct"] == 90
    day = time.strftime("%Y-%m-%d", time.localtime(NOW))
    text = (root / "memory" / f"{day}.md").read_text()
    assert "REAPER" in text and "90%" in text


def test_quiet_when_nothing_reaped_and_disk_healthy(tmp_path):
    root = _root(tmp_path)
    out = reaper.run(root, now=NOW, disk_usage=_healthy_disk)
    assert out["reaped"] == [] and out["warn"] is False
    day = time.strftime("%Y-%m-%d", time.localtime(NOW))
    assert not (root / "memory" / f"{day}.md").exists()


def test_run_never_raises(tmp_path):
    def boom(_p):
        raise OSError("disk gone")
    out = reaper.run(tmp_path / "missing-root", now=NOW, disk_usage=boom)
    assert out["reaped"] == []


def test_schedule_runs_off_the_event_loop_and_never_raises(tmp_path):
    root = _root(tmp_path)
    orphan = _venv(root, "aaaaaaaaaaaaaaaa", tmp_path / "gone")

    async def go():
        fut = reaper.schedule(str(root / "memory"))
        assert fut is not None
        await fut

    asyncio.run(go())
    assert not orphan.exists()
    assert reaper.schedule(str(root / "memory")) is None  # no running loop: no-op, no raise


# ── wiring: boot and goodnight both reap ─────────────────────────────────────

def _calls_reaper_schedule(fn_node):
    for n in ast.walk(fn_node):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                and n.func.attr == "schedule" and isinstance(n.func.value, ast.Name) \
                and n.func.value.id == "reaper":
            return True
    return False


def test_scheduler_reaps_at_boot_and_goodnight():
    src = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fns = {n.name: n for n in ast.walk(tree)
           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert _calls_reaper_schedule(fns["start"]), "boot must reap"
    assert _calls_reaper_schedule(fns["_goodnight_routine"]), "goodnight must reap"
