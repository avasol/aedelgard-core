"""Acceptance tests — E4 Repo-Portable `.aedelgard/scars.md` loader & drone wiring.

Verifies:
- `scars.find_repo_scars_file(start_dir)` walks up to the repo root (`.git`)
  and returns `<root>/.aedelgard/scars.md` if present, else None.
- `scars.load_repo_scars(repo_dir)` supports both marker-bounded and plain
  scar lists (`S###` and `R###` IDs), hard-caps at `MAX_SCARS` (12), and
  never raises on missing or corrupt files.
- `scars.repo_scars_for_drone(repo_dir)` sanitizes, redacts secrets, and
  deduplicates repo scars.
- `scars.scars_for_drone(..., repo_dir=...)` merges mind scars + repo scars
  deduplicated and capped at `max_scars`.
- `drone_service._dispatch()` passes the target project `path` as `repo_dir`
  so Worker Drones automatically inherit `.aedelgard/scars.md` into
  `brief["avoid"]` even when mind `config/SCARS.md` is empty.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import drone_service as ds  # noqa: E402
from harness import scars  # noqa: E402
from tests.test_drone_service import setup, _proj  # noqa: F401, E402


def test_find_repo_scars_file_walks_up_and_stops_at_git_root(tmp_path):
    repo = tmp_path / "myrepo"
    (repo / ".git").mkdir(parents=True)
    nested = repo / "src" / "pkg"
    nested.mkdir(parents=True)

    # Absent before creation
    assert scars.find_repo_scars_file(nested) is None

    # Found from nested subdirectory once created at repo root
    scars_file = repo / ".aedelgard" / "scars.md"
    scars_file.parent.mkdir(parents=True)
    scars_file.write_text("- [R001 | 2026-11-30] Before editing -> check tests\n", encoding="utf-8")
    assert scars.find_repo_scars_file(nested) == scars_file.resolve()

    # Does not walk past a .git boundary into a parent repo's scars
    inner = repo / "subrepo"
    (inner / ".git").mkdir(parents=True)
    assert scars.find_repo_scars_file(inner) is None


def test_load_repo_scars_supports_markers_and_plain_lines_and_caps_at_12(tmp_path):
    # Plain file without <!-- SCARS:BEGIN --> markers, 15 entries -> capped at 12
    repo = tmp_path / "plain_repo"
    (repo / ".git").mkdir(parents=True)
    scars_file = repo / ".aedelgard" / "scars.md"
    scars_file.parent.mkdir(parents=True)
    lines = ["# Repo Scars\n"] + [
        f"- [R{i:03d} | 2026-11-30] Before action {i} -> verify gate {i}"
        for i in range(1, 16)
    ]
    scars_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    loaded = scars.load_repo_scars(repo)
    assert len(loaded) == scars.MAX_SCARS == 12
    assert loaded[0]["id"] == "R001"
    assert loaded[-1]["id"] == "R012"

    # Marker-bounded file -> only entries inside markers are loaded
    repo2 = tmp_path / "marker_repo"
    (repo2 / ".git").mkdir(parents=True)
    sf2 = repo2 / ".aedelgard" / "scars.md"
    sf2.parent.mkdir(parents=True)
    sf2.write_text(
        "- [R099 | 2026-11-01] Outside marker -> must be ignored\n"
        f"{scars.BEGIN}\n"
        "- [S001 | 2026-11-30 | 🧭 core] Inside marker -> must load\n"
        f"{scars.END}\n",
        encoding="utf-8",
    )
    loaded2 = scars.load_repo_scars(repo2)
    assert [s["id"] for s in loaded2] == ["S001"]

    # Missing repo -> empty list, never raises
    assert scars.load_repo_scars(tmp_path / "does-not-exist") == []


def test_repo_scars_for_drone_sanitizes_and_redacts_secrets(tmp_path):
    repo = tmp_path / "secret_repo"
    (repo / ".git").mkdir(parents=True)
    sf = repo / ".aedelgard" / "scars.md"
    sf.parent.mkdir(parents=True)
    sf.write_text(
        "- [R001 | 2026-11-30] Before pushing -> scrub sk-ant-api03-ABCDEF1234567890ABCDEF1234567890. "
        "(3 incidents: commit abc1234)\n"
        "- [R002 | 2026-11-30] Before pushing -> scrub sk-ant-api03-ABCDEF1234567890ABCDEF1234567890.\n",
        encoding="utf-8",
    )

    lines = scars.repo_scars_for_drone(repo)
    assert len(lines) == 1  # deduplicated by body
    assert "sk-ant-api03-" not in lines[0]
    assert "abc1234" not in lines[0]
    assert "\n" not in lines[0]
    assert lines[0].startswith("[R001]")


def test_scars_for_drone_merges_mind_and_repo_scars_deduped(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "SCARS.md").write_text(
        f"{scars.BEGIN}\n"
        "- [S001 | 2026-11-01 | 🧭 core] Verify shape at destination.\n"
        f"{scars.END}\n",
        encoding="utf-8",
    )
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    sf = repo / ".aedelgard" / "scars.md"
    sf.parent.mkdir(parents=True)
    sf.write_text(
        "- [R001 | 2026-11-30] Verify shape at destination.\n"
        "- [R002 | 2026-11-30] Never serve stub assets in fidelity tests.\n",
        encoding="utf-8",
    )

    merged = scars.scars_for_drone(config_dir=cfg, corridor="core", repo_dir=repo)
    assert len(merged) == 2
    assert merged[0].startswith("[S001]")
    assert merged[1].startswith("[R002]")
    assert "Never serve stub assets" in merged[1]


def test_drone_dispatch_inherits_repo_scars_into_brief_avoid(setup, tmp_path, monkeypatch):
    if sys.platform == "win32":     # the shared fixture's stand-in runtime is a shell script
        from harness import runtime
        monkeypatch.setattr(runtime, "interpreter", lambda *a, **k: sys.executable)
    data, _ = setup()
    ds.qualify(trial=False)
    monkeypatch.delenv("AEDELGARD_DRONE_SCARS", raising=False)

    proj = _proj(tmp_path)
    (proj / ".git").mkdir(exist_ok=True)
    sf = proj / ".aedelgard" / "scars.md"
    sf.parent.mkdir(parents=True, exist_ok=True)
    sf.write_text(
        "- [R001 | 2026-11-30] Before trusting green -> verify real assets were served.\n",
        encoding="utf-8",
    )

    out = ds.dispatch({
        "path": str(proj),
        "brief": {"goal": "fix parser", "avoid": "touching unrelated modules"},
        "test_cmd": [sys.executable, "check_calc.py"],
        "protected": ["check_calc.py"],
    })
    assert not out.startswith("Dispatch refused"), out
    jobs = sorted((data / "drone" / "jobs").iterdir())
    assert jobs, "expected a dispatched drone job"
    rec = ds.brief(jobs[-1].name)
    assert rec is not None
    assert "verify real assets were served" in rec["text"]
    assert "scars" in rec["sources"]
