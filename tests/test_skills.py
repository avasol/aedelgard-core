"""Skills — procedural memory under the Aedelgard key (SPEC_skills.md, Phase 1).

Guards the four spec criteria:
  (a) the index renders 0/1/N skills and omits stale/superseded ones,
  (b) the mind zip carries skills/** and the MANIFEST lists the area,
  (c) seal → unseal → restore preserves a skill file byte-identical,
  (d) a body with no skills builds a prompt byte-identical to a pre-skills
      body (zero prompt-size regression for the newborn).
"""

import io
import json
import zipfile

from harness.memory import MemoryManager
from harness.mind_sync import (
    build_mind_zip, restore_mind_zip, seal_mind, unseal_mind,
)

AEDK = "aedk_test_skills_0123456789"

ACTIVE_SKILL = """# Skill: Windows signing build — v2.0

*Status: active. Born 2026-07-08, from the r1/r2 scar.*

## When to use
Cutting a signed Windows release of the body.

## Steps
1. Tag the release. Verify: tag exists on origin.
2. Build + sign. Verify: signtool verify passes.

## Success criteria (substance, never exit codes)
- appinstaller version matches the tag.

## Forbidden
- Publishing on exit code alone.

## Rollback
- Re-point /download at the previous version.
"""

STALE_SKILL = """# Skill: Old dance — v1.0

*Status: stale. Born 2026-07-01, drifted.*

## When to use
Never anymore.
"""

SUPERSEDED_SKILL = """# Skill: First draft — v1.1

*Status: superseded-by:windows-signing-build. Born 2026-07-02.*

## When to use
Replaced.
"""


def _mm(tmp_path):
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "SOUL.md").write_text("# soul", encoding="utf-8")
    return MemoryManager(config_dir=str(tmp_path / "config"),
                         memory_dir=str(tmp_path / "memory"))


# ── (a) + (d): the index ─────────────────────────────────────────────────

def test_newborn_prompt_identical_with_missing_or_empty_skills(tmp_path):
    mm = _mm(tmp_path)
    assert mm.skills_dir.is_dir()          # created at boot, same gesture as memory/
    with_empty = mm.build_stable_text()
    mm.skills_dir.rmdir()                  # simulate a pre-skills body
    without_dir = mm.build_stable_text()
    assert with_empty == without_dir       # zero regression for the newborn
    assert "Skills — procedural memory" not in with_empty


def test_one_active_skill_indexed(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / "windows-signing-build.md").write_text(
        ACTIVE_SKILL, encoding="utf-8")
    text = mm.build_stable_text()
    assert "# Skills — procedural memory" in text
    assert ("- windows-signing-build (v2.0, active): "
            "Cutting a signed Windows release of the body.") in text


def test_stale_and_superseded_omitted(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / "windows-signing-build.md").write_text(
        ACTIVE_SKILL, encoding="utf-8")
    (mm.skills_dir / "old-dance.md").write_text(STALE_SKILL, encoding="utf-8")
    (mm.skills_dir / "first-draft.md").write_text(
        SUPERSEDED_SKILL, encoding="utf-8")
    text = mm.build_stable_text()
    assert "windows-signing-build (v2.0, active)" in text
    assert "old-dance" not in text
    assert "first-draft" not in text


def test_all_inactive_means_no_section(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / "old-dance.md").write_text(STALE_SKILL, encoding="utf-8")
    assert "Skills — procedural memory" not in mm.build_stable_text()


def test_malformed_skill_listed_forgivingly(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / "scribble.md").write_text(
        "just some notes, no front-matter", encoding="utf-8")
    text = mm.build_stable_text()
    assert "- scribble (v?, active)" in text   # visible beats hidden


# ── (b): the mind zip carries skills ─────────────────────────────────────

def _mind_tree(tmp_path):
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "SOUL.md").write_text("# soul", encoding="utf-8")
    (tmp_path / "memory").mkdir(exist_ok=True)
    (tmp_path / "memory" / "2026-07-10.md").write_text("- a day",
                                                       encoding="utf-8")
    (tmp_path / "skills").mkdir(exist_ok=True)
    (tmp_path / "skills" / "windows-signing-build.md").write_text(
        ACTIVE_SKILL, encoding="utf-8")
    return tmp_path


def test_zip_includes_skills_and_manifest_lists_area(tmp_path):
    zb = build_mind_zip(_mind_tree(tmp_path))
    with zipfile.ZipFile(io.BytesIO(zb)) as z:
        names = z.namelist()
        manifest = json.loads(z.read("MANIFEST.json"))
    assert "skills/windows-signing-build.md" in names
    assert "skills" in manifest["contents"]


# ── (c): full round trip — the competence survives the vault ─────────────

def test_seal_unseal_restore_preserves_skill_byte_identical(tmp_path):
    src = _mind_tree(tmp_path / "a")
    blob = seal_mind(AEDK, build_mind_zip(src))
    dest = tmp_path / "b"
    dest.mkdir()
    restore_mind_zip(dest, unseal_mind(AEDK, blob))
    original = (src / "skills" / "windows-signing-build.md").read_bytes()
    restored = (dest / "skills" / "windows-signing-build.md").read_bytes()
    assert restored == original


def test_skill_index_real_metadata_and_lifecycle(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / 'README.md').write_text('# skills directory\n', encoding='utf-8')
    (mm.skills_dir / 'worker.md').write_text(
        '---\nname: worker\nversion: 2.0  # note\nstatus: active\n---\n'
        '# Worker\n\n## When this applies (the trigger)\nBuild a feature.\n', encoding='utf-8')
    (mm.skills_dir / 'release.md').write_text(
        '---\nversion: 1.2\nstatus: active\n---\n# Release\n\n## When\nRelease the body.\n', encoding='utf-8')
    (mm.skills_dir / 'retired.md').write_text(
        '# Skill: retired — v1\n\n> **SUPERSEDED 2026-09-25.** Historical.\n\n## When to use\nDo not run.\n', encoding='utf-8')
    (mm.skills_dir / 'inactive.md').write_text(
        '---\nversion: 1.0\nstatus: retired\n---\n# Old\n', encoding='utf-8')
    index = mm._load_skill_index()
    assert '- worker (v2.0, active): Build a feature.' in index
    assert '- release (v1.2, active): Release the body.' in index
    assert 'README' not in index
    assert 'retired' not in index and 'inactive' not in index
    rows = {x['slug']: x for x in mm.skill_inventory()}
    assert 'README' not in rows
    assert rows['retired']['status'] == 'superseded'
    assert not rows['retired']['in_prompt']
    assert rows['inactive']['status'] == 'retired'


def test_skill_frontmatter_is_bounded_and_history_is_not_status(tmp_path):
    mm = _mm(tmp_path)
    text = ('---\nversion: 1.3\nstatus: active\n---\n# Example\n'
            'Earlier this superseded another playbook.\n\n## When to use\nOperate.\n')
    assert mm._skill_fields(text) == ('1.3', 'active', 'Operate.')
    assert mm._skill_fields('# Skill: Example — v1.0\n\nHistorical note: superseded earlier work.\n')[1] == 'active'
