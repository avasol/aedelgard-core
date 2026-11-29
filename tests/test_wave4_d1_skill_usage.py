"""Wave 4 D1 acceptance tests: extension skill directories excluded from .usage.json writes."""
from __future__ import annotations

from pathlib import Path

from harness import skill_usage


def test_is_tracked_skill_file_excludes_extension_skills(tmp_path: Path):
    core_skill = tmp_path / "skills" / "deploy-guide.md"
    ext_skill = tmp_path / "extensions" / "my-ext" / "skills" / "ext-guide.md"
    nested_ext_skill = tmp_path / "extensions" / "my-ext" / "sub" / "skills" / "nested.md"

    assert skill_usage.is_tracked_skill_file(core_skill) is True
    assert skill_usage.is_tracked_skill_file(ext_skill) is False
    assert skill_usage.is_tracked_skill_file(nested_ext_skill) is False


def test_record_skill_view_never_writes_usage_file_inside_extension_dir(tmp_path: Path):
    ext_skills_dir = tmp_path / "extensions" / "sample-ext" / "skills"
    ext_skills_dir.mkdir(parents=True)
    (ext_skills_dir / "helper.md").write_text("# Skill: helper\n", encoding="utf-8")

    skill_usage.record_skill_view(ext_skills_dir, "helper")
    skill_usage.record_skill_use(ext_skills_dir, "helper")
    skill_usage.record_skill_patch(ext_skills_dir, "helper")

    assert not (ext_skills_dir / ".usage.json").exists()
    assert not (ext_skills_dir / ".usage.lock").exists()


def test_record_skill_view_still_writes_for_core_skills_dir(tmp_path: Path):
    core_skills_dir = tmp_path / "skills"
    core_skills_dir.mkdir(parents=True)
    (core_skills_dir / "helper.md").write_text("# Skill: helper\n", encoding="utf-8")

    skill_usage.record_skill_view(core_skills_dir, "helper")
    usage = skill_usage.load_usage(core_skills_dir)
    assert usage["helper"]["view_count"] == 1
