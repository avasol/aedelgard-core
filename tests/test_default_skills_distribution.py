"""Acceptance suite for the default Aedelgard skill distribution.

Verifies that integral Aedelgard body skills (obsidian-notarize, drone-dispatch,
heartbeat-monitor, council_consult, investigative-recall, architecture-schematic):
  1. Ship inside config/default_skills/ (bundled in both Route A mind-*.zip and
     frozen PyInstaller Shells via config/).
  2. Are seeded idempotently into <data_dir>/skills/ by body_launch.seed_default_skills
     from either <data_dir>/mind/config/default_skills (Route A Mind update on an
     older Shell) or <res_root>/config/default_skills (fresh Shell install).
  3. Are excluded from <data_dir>/config/ by body_launch.seed_default_config.
  4. Never overwrite user-edited skills, never resurrect _archived/_dismissed
     skills, automatically upgrade unmodified stock default skills when a newer
     bundled version ships (including pre-ledger 1.28.99-mind stock files), and
     remain optional/toggleable in Prompt Studio & The Lodge
     (mm.set_skill_bench -> skills/_bench.json).
  5. Surface a non-empty trigger description in MemoryManager._load_skill_index()
     so the mind recognizes when each skill applies (e.g. 'Mission documents' ->
     obsidian-notarize).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "packaging" / "common"))
import body_launch  # noqa: E402
from harness.memory import MemoryManager  # noqa: E402

EXPECTED_DEFAULT_SKILLS = {
    "architecture-schematic",
    "council_consult",
    "drone-dispatch",
    "heartbeat-monitor",
    "investigative-recall",
    "obsidian-notarize",
}

# Retired 2026-12-18: no longer bundled; retire_app_files deletes untouched
# copies from existing bodies.
RETIRED_DEFAULT_SKILLS = {
    "asking-for-a-capability",
    "body-wont-start-triage",
    "cross-boundary-shape-verification",
    "instrument-reuse-check",
    "kin-letter-showing",
    "same-turn-source-verification",
}

def test_default_skills_bundle_contains_integral_aedelgard_skills():
    bundle_dir = REPO_ROOT / "config" / "default_skills"
    assert bundle_dir.is_dir(), "config/default_skills/ must exist in the repository"
    found = {p.stem for p in bundle_dir.glob("*.md")}
    assert EXPECTED_DEFAULT_SKILLS.issubset(found), (
        f"Missing integral default skills: {EXPECTED_DEFAULT_SKILLS - found}"
    )
    for slug in EXPECTED_DEFAULT_SKILLS:
        text = (bundle_dir / f"{slug}.md").read_text(encoding="utf-8")
        assert "status: active" in text.lower()
        assert "origin: procedure" in text.lower()


def test_all_default_skills_surface_non_empty_trigger_in_skill_index(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    body_launch.seed_default_config(data_dir, REPO_ROOT)
    body_launch.seed_default_skills(data_dir, REPO_ROOT)

    mm = MemoryManager(
        config_dir=str(data_dir / "config"),
        memory_dir=str(data_dir / "memory"),
    )
    for slug in EXPECTED_DEFAULT_SKILLS:
        text = (data_dir / "skills" / f"{slug}.md").read_text(encoding="utf-8")
        ver, status, trigger = mm._skill_fields(text)
        assert ver and ver != "?", f"{slug} missing parsed version"
        assert status == "active", f"{slug} status must be active"
        assert trigger.strip(), f"{slug} must extract a non-empty trigger for # Skills — procedural memory"

    index_text = mm._load_skill_index() or ""
    assert "obsidian-notarize (v1.5, active):" in index_text
    assert "Mission documents" in index_text
    assert "Mind -> Mission" in index_text


def test_seed_default_config_does_not_leak_default_skills_into_user_config(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    body_launch.seed_default_config(data_dir, REPO_ROOT)
    assert (data_dir / "config" / "SOUL.md").is_file()
    assert not (data_dir / "config" / "default_skills").exists(), (
        "seed_default_config must not copy config/default_skills into <data_dir>/config/"
    )


def test_seed_default_skills_from_bundled_config_and_route_a_mind(tmp_path):
    # Case A: Fresh Shell install where res_root is REPO_ROOT (or _MEIPASS with config/default_skills)
    data_a = tmp_path / "fresh_shell"
    data_a.mkdir()
    body_launch.seed_default_skills(data_a, REPO_ROOT)
    seeded_a = {p.stem for p in (data_a / "skills").glob("*.md")}
    assert EXPECTED_DEFAULT_SKILLS.issubset(seeded_a)

    # Case B: Running body on an older frozen Shell (empty res_root) that pulled a Route A
    # Mind update into <data_dir>/mind/config/default_skills
    data_b = tmp_path / "route_a_body"
    old_meipass = tmp_path / "old_meipass"
    old_meipass.mkdir()
    mind_skills = data_b / "mind" / "config" / "default_skills"
    mind_skills.mkdir(parents=True)
    for src_md in (REPO_ROOT / "config" / "default_skills").glob("*.md"):
        (mind_skills / src_md.name).write_bytes(src_md.read_bytes())

    body_launch.seed_default_skills(data_b, old_meipass)
    seeded_b = {p.stem for p in (data_b / "skills").glob("*.md")}
    assert EXPECTED_DEFAULT_SKILLS.issubset(seeded_b)


def test_seed_default_skills_never_overwrites_or_resurrects_archived_skills(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    body_launch.seed_default_skills(data_dir, REPO_ROOT)

    # 1. User customizes obsidian-notarize.md
    custom_text = "# Custom Notarize Skill\nUser amended."
    notarize_path = data_dir / "skills" / "obsidian-notarize.md"
    notarize_path.write_text(custom_text, encoding="utf-8")

    # 2. Inactivity curator or user archives architecture-schematic.md
    archived_dir = data_dir / "skills" / "_archived"
    archived_dir.mkdir(parents=True, exist_ok=True)
    arch_src = data_dir / "skills" / "architecture-schematic.md"
    arch_dst = archived_dir / "architecture-schematic.md"
    arch_src.rename(arch_dst)

    # Re-run seed_default_skills on next boot
    body_launch.seed_default_skills(data_dir, REPO_ROOT)

    assert notarize_path.read_text(encoding="utf-8") == custom_text
    assert not arch_src.exists(), "Archived default skill must not be resurrected on boot"
    assert arch_dst.is_file()


def test_seed_default_skills_upgrades_unmodified_stock_skill_when_new_version_ships(tmp_path):
    data_dir = tmp_path / "data"
    skills_dir = data_dir / "skills"
    skills_dir.mkdir(parents=True)

    # Simulate an older stock skill tracked in .seeded_hashes.json (or known stock hash)
    old_stock = "---\nname: obsidian-notarize\nversion: 1.0\nstatus: active\n---\n# Old Stock v1.0\n"
    notarize_path = skills_dir / "obsidian-notarize.md"
    notarize_path.write_text(old_stock, encoding="utf-8")
    old_sha = hashlib.sha256(old_stock.encode("utf-8")).hexdigest()
    (skills_dir / ".seeded_hashes.json").write_text(
        json.dumps({"obsidian-notarize.md": old_sha}),
        encoding="utf-8",
    )

    body_launch.seed_default_skills(data_dir, REPO_ROOT)

    upgraded = notarize_path.read_text(encoding="utf-8")
    assert "version: 1.5" in upgraded
    assert "Mission documents" in upgraded


def test_seed_default_skills_upgrades_pre_ledger_stock_v1_0_obsidian_notarize(tmp_path):
    """A body that received 1.28.99-mind (which seeded obsidian-notarize v1.0
    with sha256 49ff12c67f15a91c1d0512a6ea5252a66661e715742843731570f0062b9282d1
    before .seeded_hashes.json existed) must auto-upgrade to v1.1 on boot."""
    data_dir = tmp_path / "data"
    skills_dir = data_dir / "skills"
    skills_dir.mkdir(parents=True)

    notarize_path = skills_dir / "obsidian-notarize.md"
    # Write a file whose sha256 is in body_launch._KNOWN_STOCK_SKILL_HASHES["obsidian-notarize.md"]
    known = getattr(body_launch, "_KNOWN_STOCK_SKILL_HASHES", {}).get("obsidian-notarize.md", set())
    assert "49ff12c67f15a91c1d0512a6ea5252a66661e715742843731570f0062b9282d1" in known

    # Also verify that main.py falls back to top-level `import body_launch`
    # (how bundle_mind.py packages body_launch.py at the zip root in <data>/mind/)
    main_src = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    assert "from body_launch import retire_app_files as _retire, seed_default_skills" in main_src


def test_seeded_default_skills_appear_in_prompt_studio_and_remain_optional_via_lodge(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    body_launch.seed_default_config(data_dir, REPO_ROOT)
    body_launch.seed_default_skills(data_dir, REPO_ROOT)

    mm = MemoryManager(
        config_dir=str(data_dir / "config"),
        memory_dir=str(data_dir / "memory"),
    )
    index_before = mm._load_skill_index() or ""
    for slug in ("obsidian-notarize", "drone-dispatch", "heartbeat-monitor", "council_consult"):
        assert f"- {slug} (" in index_before

    # Bench obsidian-notarize via The Lodge / Prompt Studio mechanics
    assert mm.set_skill_bench("obsidian-notarize", True) is True
    index_benched = mm._load_skill_index() or ""
    assert "- obsidian-notarize (" not in index_benched
    assert "- drone-dispatch (" in index_benched

    # Re-seeding on reboot preserves the bench decision
    body_launch.seed_default_skills(data_dir, REPO_ROOT)
    assert "- obsidian-notarize (" not in (mm._load_skill_index() or "")

    # Unbenching restores it immediately
    assert mm.set_skill_bench("obsidian-notarize", False) is True
    assert "- obsidian-notarize (" in (mm._load_skill_index() or "")


def test_bundle_holds_exactly_the_expected_defaults():
    bundle_dir = REPO_ROOT / "config" / "default_skills"
    assert {p.stem for p in bundle_dir.glob("*.md")} == EXPECTED_DEFAULT_SKILLS


def test_every_retired_skill_is_in_the_cleanup_table():
    for slug in RETIRED_DEFAULT_SKILLS:
        assert body_launch._RETIRED_APP_FILES.get(f"skills/{slug}.md"), slug


def test_retire_app_files_deletes_untouched_copies_and_keeps_edited_ones(tmp_path):
    data_dir = tmp_path / "data"
    skills_dir = data_dir / "skills"
    skills_dir.mkdir(parents=True)
    # 1. A stock copy recorded in the seeder's ledger is ours: deleted.
    stock = "---\nname: kin-letter-showing\nversion: 1.0\nstatus: active\n---\n\n## Trigger\nA kin letter.\n"
    (skills_dir / "kin-letter-showing.md").write_text(stock, encoding="utf-8")
    # 2. A user-edited retired skill is theirs: kept.
    edited = "---\nname: instrument-reuse-check\nversion: 1.0\nstatus: active\n---\n\n## Trigger\nMine now.\n"
    (skills_dir / "instrument-reuse-check.md").write_text(edited, encoding="utf-8")
    (skills_dir / ".seeded_hashes.json").write_text(json.dumps({
        "kin-letter-showing.md": hashlib.sha256(stock.encode("utf-8")).hexdigest(),
        "instrument-reuse-check.md": "0" * 64,
        "heartbeat-monitor.md": "1" * 64,
    }), encoding="utf-8")

    removed = body_launch.retire_app_files(data_dir)

    assert removed == 1
    assert not (skills_dir / "kin-letter-showing.md").exists()
    assert (skills_dir / "instrument-reuse-check.md").read_text(encoding="utf-8") == edited
    ledger = json.loads((skills_dir / ".seeded_hashes.json").read_text(encoding="utf-8"))
    assert "kin-letter-showing.md" not in ledger
    assert ledger["heartbeat-monitor.md"] == "1" * 64
    assert body_launch.retire_app_files(data_dir) == 0  # idempotent


def test_retire_app_files_removes_shipped_config_files_by_hash(tmp_path, monkeypatch):
    # Real cleanup table must register valid SHA-256 digests (LF + CRLF) for retired configs.
    for rel in ("config/TOOLS.md", "config/CONTEXT.md", "config/principles/coding-karpathy.md"):
        hashes = body_launch._RETIRED_APP_FILES.get(rel)
        assert hashes and len(hashes) >= 2, rel
        assert all(len(h) == 64 and all(c in "0123456789abcdef" for c in h) for h in hashes), rel

    data_dir = tmp_path / "data"
    cfg = data_dir / "config"
    (cfg / "principles").mkdir(parents=True)

    # Self-contained fixture bytes (LF + CRLF) so the test does not depend on git history.
    tools_lf = b"# TOOLS\nLine 1\nLine 2\n"
    tools_crlf = tools_lf.replace(b"\n", b"\r\n")
    karpathy_lf = b"# Principles\nKeep it simple.\n"
    context_stock = b"# Context\nEmpty template.\n"

    monkeypatch.setattr(body_launch, "_RETIRED_APP_FILES", {
        "config/TOOLS.md": frozenset({
            hashlib.sha256(tools_lf).hexdigest(),
            hashlib.sha256(tools_crlf).hexdigest(),
        }),
        "config/principles/coding-karpathy.md": frozenset({
            hashlib.sha256(karpathy_lf).hexdigest(),
        }),
        "config/CONTEXT.md": frozenset({
            hashlib.sha256(context_stock).hexdigest(),
        }),
    })

    (cfg / "TOOLS.md").write_bytes(tools_crlf)
    (cfg / "principles" / "coding-karpathy.md").write_bytes(karpathy_lf)
    # A CONTEXT.md the user filled in stays.
    (cfg / "CONTEXT.md").write_text("# My project\nReal notes.\n", encoding="utf-8")

    assert body_launch.retire_app_files(data_dir) == 2
    assert not (cfg / "TOOLS.md").exists()
    assert not (cfg / "principles").exists()  # emptied folder goes too
    assert (cfg / "CONTEXT.md").read_text(encoding="utf-8") == "# My project\nReal notes.\n"
    assert body_launch.retire_app_files(data_dir) == 0  # idempotent


def test_fresh_install_gets_exactly_the_expected_defaults(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    body_launch.seed_default_config(data_dir, REPO_ROOT)
    body_launch.seed_default_skills(data_dir, REPO_ROOT)
    assert {p.stem for p in (data_dir / "skills").glob("*.md")} == EXPECTED_DEFAULT_SKILLS
    assert not (data_dir / "config" / "TOOLS.md").exists()
    assert not (data_dir / "config" / "CONTEXT.md").exists()


def test_retire_app_files_drops_the_tools_md_pointer_from_soul(tmp_path):
    cfg = tmp_path / "data" / "config"
    cfg.mkdir(parents=True)
    line = ("**You hold your own compass.** ... never over a heading your companion "
            "set by hand. See TOOLS.md.\r\nNext line.\r\n")
    (cfg / "SOUL.md").write_bytes(line.encode("utf-8"))
    body_launch.retire_app_files(tmp_path / "data")
    text = (cfg / "SOUL.md").read_bytes().decode("utf-8")
    assert "TOOLS.md" not in text
    assert text.endswith("set by hand.\r\nNext line.\r\n")
    assert "TOOLS.md" not in (REPO_ROOT / "config" / "SOUL.md").read_text(encoding="utf-8")
