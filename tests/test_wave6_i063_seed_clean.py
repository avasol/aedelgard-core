"""Wave 6 I-063 acceptance tests: default-deny runtime-state allowlist in scripts/check_seed_clean.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_seed_checker():
    script = Path(__file__).resolve().parent.parent / "scripts" / "check_seed_clean.py"
    spec = importlib.util.spec_from_file_location("check_seed_clean", script)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_i063_check_seed_rejects_stray_runtime_json_and_state_files(tmp_path: Path):
    mod = _load_seed_checker()
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "SOUL.md").write_text("# Soul\n", encoding="utf-8")
    (cfg / "scheduler_state.json").write_text('{"heartbeat_prompt": "test"}', encoding="utf-8")
    (cfg / "corridors.json").write_text("{}", encoding="utf-8")
    (cfg / ".notarize_seals.json").write_text("{}", encoding="utf-8")

    offenders = mod.check_seed(cfg)
    joined = "\n".join(offenders)
    assert "scheduler_state.json" in joined
    assert "corridors.json" in joined
    assert ".notarize_seals.json" in joined


def test_i063_check_seed_accepts_known_blank_slate_entries(tmp_path: Path):
    mod = _load_seed_checker()
    cfg = tmp_path / "config"
    cfg.mkdir()
    for fname in ("CONTEXT.md", "MEMORY.md", "SOUL.md", "TOOLS.md", "first_run_demo.txt", "principles.json"):
        (cfg / fname).write_text("clean\n", encoding="utf-8")
    for dname in ("default_skills", "principles", "soul_templates"):
        (cfg / dname).mkdir()

    offenders = mod.check_seed(cfg)
    assert offenders == [], f"Valid seed entries rejected: {offenders}"
