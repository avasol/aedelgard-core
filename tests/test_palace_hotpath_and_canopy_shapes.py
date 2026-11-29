"""Acceptance tests for 1.28.85-mind fixes:
1. harness/palace.py: drawer_count() uses read-only SQLite (never ChromaBackend),
   and _shared_chroma_backend() reuses mempalace.palace._DEFAULT_BACKEND instead
   of creating throwaway ChromaBackend() instances that invalidate freshness stamps.
2. harness/mission_events.py: _read_repos() and collect_mission_events() support
   the real {"repos": [...]} dict shape written by harness/repos.py (as well as list).
3. harness/workspace_live.py: _build_connections() unwraps {"selected": {"model": ...}}
   from drone_state.json into a string model id.
4. harness/scheduler.py: _reflection_loop() sleeps REFLECTION_BOOT_GRACE_SEC (>= 60s)
   at boot before checking REFLECTION_TIMES so app launch never collides with T+0s reflection.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _seed_chroma_sqlite(palace_dir: Path, n_rows: int = 42) -> None:
    palace_dir.mkdir(parents=True, exist_ok=True)
    db = palace_dir / "chroma.sqlite3"
    con = sqlite3.connect(str(db))
    try:
        con.execute("CREATE TABLE embeddings (id INTEGER PRIMARY KEY, segment_id TEXT)")
        con.executemany(
            "INSERT INTO embeddings (segment_id) VALUES (?)",
            [("seg-1",)] * n_rows,
        )
        con.commit()
    finally:
        con.close()


def test_palace_drawer_count_uses_readonly_sqlite_and_never_opens_chromabackend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mempalace.backends.chroma as mc
    from harness import palace

    palace_dir = tmp_path / "palace"
    _seed_chroma_sqlite(palace_dir, n_rows=42)
    monkeypatch.setattr(palace, "_palace_path", lambda: str(palace_dir))

    def _forbid_chroma(*args, **kwargs):
        raise AssertionError("drawer_count must not instantiate or call ChromaBackend")

    monkeypatch.setattr(mc.ChromaBackend, "__init__", _forbid_chroma)
    monkeypatch.setattr(mc.ChromaBackend, "get_collection", _forbid_chroma)

    assert palace.drawer_count() == 42


def test_palace_shared_chroma_backend_reuses_default_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mempalace.backends.chroma as mc
    import mempalace.palace as mp
    from harness import palace

    assert hasattr(palace, "_shared_chroma_backend"), (
        "harness.palace must define _shared_chroma_backend() to avoid throwaway ChromaBackend instances"
    )
    default_be = getattr(mp, "_DEFAULT_BACKEND", None)
    assert isinstance(default_be, mc.ChromaBackend)
    assert palace._shared_chroma_backend() is default_be


def test_mission_events_and_canopy_handle_dict_shaped_repos_json(tmp_path: Path) -> None:
    from harness.mission_events import build_mission_canopy_state, collect_mission_events

    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "repos.json").write_text(
        json.dumps(
            {
                "repos": [
                    {
                        "slug": "org/aedelgard-body",
                        "path": "/workspace/aedelgard-body",
                        "trusted": True,
                        "heading": "next_ui",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    state = build_mission_canopy_state(tmp_path)
    repos = state["as_it_stands"]["repos"]
    assert len(repos) == 1
    assert repos[0]["slug"] == "org/aedelgard-body"
    assert repos[0]["heading"] == "next_ui"

    events = collect_mission_events(tmp_path, limit=30)
    repo_events = [e for e in events if e.get("kind") == "repo.touched"]
    assert len(repo_events) == 1
    assert "org/aedelgard-body" in repo_events[0]["title"]


def test_workspace_live_connections_unwraps_selected_dict_from_drone_state(
    tmp_path: Path,
) -> None:
    from harness.workspace_live import build_live_workspace_state

    (tmp_path / "drone_state.json").write_text(
        json.dumps(
            {
                "selected": {
                    "model": "nvidia/Nemotron-3-Ultra-550b-a55b",
                    "source": "nebius",
                }
            }
        ),
        encoding="utf-8",
    )

    state = build_live_workspace_state(tmp_path)
    drone_info = state["connections"]["drone"]
    assert isinstance(drone_info["model"], str)
    assert drone_info["model"] == "nvidia/Nemotron-3-Ultra-550b-a55b"


def test_scheduler_reflection_loop_waits_boot_grace_before_firing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness import scheduler as sched_mod

    grace = getattr(sched_mod, "REFLECTION_BOOT_GRACE_SEC", 0)
    assert isinstance(grace, (int, float)) and grace >= 60, (
        "scheduler.REFLECTION_BOOT_GRACE_SEC must be >= 60s so boot never fires reflection at T+0s"
    )

    slept: list[float] = []
    fired: list[bool] = []

    async def _fake_sleep(sec: float) -> None:
        slept.append(sec)
        raise asyncio.CancelledError()

    monkeypatch.setattr(sched_mod.asyncio, "sleep", _fake_sleep)

    s = object.__new__(sched_mod.Scheduler)
    s._fired_reflections = set()

    async def _fake_reflection_routine():
        fired.append(True)

    s._reflection_routine = _fake_reflection_routine  # type: ignore[method-assign]

    asyncio.run(s._reflection_loop())
    assert slept and slept[0] == grace
    assert fired == []
