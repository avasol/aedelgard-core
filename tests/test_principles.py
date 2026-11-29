"""THE SCHOOLS — modular, switchable principle modules.

Guards: manifest filtering, zero-config fallback, legacy migration (default
and user-edited), the double-guard against weaving a school twice, and the
stable-block integration end to end.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import principles
from harness.memory import MemoryManager


def _mk(cfg: Path, name: str, text: str):
    d = cfg / "principles"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")


def test_manifest_filters_modules(tmp_path):
    _mk(tmp_path, "coding-karpathy.md", "# Caution school")
    _mk(tmp_path, "coding-tdd.md", "# TDD school")
    (tmp_path / "principles.json").write_text(
        json.dumps({"enabled": ["coding-tdd"]}), encoding="utf-8")
    mods = principles.enabled_modules(tmp_path)
    assert [m.stem for m in mods] == ["coding-tdd"]


def test_missing_manifest_enables_all(tmp_path):
    _mk(tmp_path, "a.md", "# A")
    _mk(tmp_path, "b.md", "# B")
    assert [m.stem for m in principles.enabled_modules(tmp_path)] == ["a", "b"]


def test_defective_manifest_falls_back_to_all(tmp_path):
    _mk(tmp_path, "a.md", "# A")
    (tmp_path / "principles.json").write_text("{not json", encoding="utf-8")
    assert [m.stem for m in principles.enabled_modules(tmp_path)] == ["a"]


def test_weave_renders_only_enabled(tmp_path):
    _mk(tmp_path, "coding-karpathy.md", "# Caution school\ncontent-K")
    _mk(tmp_path, "coding-tdd.md", "# TDD school\ncontent-T")
    (tmp_path / "principles.json").write_text(
        json.dumps({"enabled": ["coding-karpathy"]}), encoding="utf-8")
    out = principles.weave(tmp_path)
    assert "content-K" in out and "content-T" not in out
    assert "## principles/coding-karpathy.md" in out


def test_migration_moves_legacy_root(tmp_path):
    (tmp_path / "CODING_PRINCIPLES.md").write_text("# My edited school",
                                                   encoding="utf-8")
    assert principles.migrate(tmp_path) is True
    assert not (tmp_path / "CODING_PRINCIPLES.md").exists()
    target = tmp_path / "principles" / "coding-karpathy.md"
    assert target.read_text(encoding="utf-8") == "# My edited school"
    manifest = json.loads((tmp_path / "principles.json").read_text())
    assert manifest["enabled"] == ["coding-karpathy"]
    # idempotent — second run is a no-op
    assert principles.migrate(tmp_path) is False


def test_migration_prefers_user_edits_over_seeded_module(tmp_path):
    """Update path: seed placed the default module, user's edited legacy
    root still exists — THEIR text must win (the user owns their config)."""
    _mk(tmp_path, "coding-karpathy.md", "# seeded default")
    (tmp_path / "CODING_PRINCIPLES.md").write_text("# user's own edits",
                                                   encoding="utf-8")
    assert principles.migrate(tmp_path) is True
    target = tmp_path / "principles" / "coding-karpathy.md"
    assert target.read_text(encoding="utf-8") == "# user's own edits"
    assert not (tmp_path / "CODING_PRINCIPLES.md").exists()


def test_stable_block_carries_enabled_school_only(tmp_path):
    (tmp_path / "SOUL.md").write_text("# soul", encoding="utf-8")
    (tmp_path / "MEMORY.md").write_text("# memory", encoding="utf-8")
    _mk(tmp_path, "coding-karpathy.md", "MARKER-KARPATHY")
    _mk(tmp_path, "coding-tdd.md", "MARKER-TDD")
    (tmp_path / "principles.json").write_text(
        json.dumps({"enabled": ["coding-karpathy"]}), encoding="utf-8")
    mm = MemoryManager(config_dir=str(tmp_path), memory_dir=str(tmp_path / "m"))
    stable = mm.build_system_blocks()[0]["text"]
    assert "MARKER-KARPATHY" in stable
    assert "MARKER-TDD" not in stable


def test_double_guard_never_weaves_school_twice(tmp_path):
    """Pre-migration state: legacy root AND seeded module both present —
    the root file must be excluded so the school appears exactly once."""
    (tmp_path / "SOUL.md").write_text("# soul", encoding="utf-8")
    (tmp_path / "CODING_PRINCIPLES.md").write_text("MARKER-SCHOOL",
                                                   encoding="utf-8")
    _mk(tmp_path, "coding-karpathy.md", "MARKER-SCHOOL")
    mm = MemoryManager(config_dir=str(tmp_path), memory_dir=str(tmp_path / "m"))
    stable = mm.build_system_blocks()[0]["text"]
    assert stable.count("MARKER-SCHOOL") == 1


def test_legacy_only_layout_still_weaves(tmp_path):
    """No principles/ dir at all — the root file behaves exactly as before."""
    (tmp_path / "SOUL.md").write_text("# soul", encoding="utf-8")
    (tmp_path / "CODING_PRINCIPLES.md").write_text("MARKER-LEGACY",
                                                   encoding="utf-8")
    mm = MemoryManager(config_dir=str(tmp_path), memory_dir=str(tmp_path / "m"))
    stable = mm.build_system_blocks()[0]["text"]
    assert "MARKER-LEGACY" in stable


def test_shipped_seed_is_modular():
    """The repo seed itself: modular layout present, legacy root gone."""
    root = Path(__file__).resolve().parents[1]
    assert (root / "config" / "principles" / "coding-karpathy.md").is_file()
    assert (root / "config" / "principles" / "coding-tdd.md").is_file()
    assert not (root / "config" / "CODING_PRINCIPLES.md").exists()
    manifest = json.loads((root / "config" / "principles.json").read_text())
    assert manifest["enabled"] == ["coding-karpathy"]
