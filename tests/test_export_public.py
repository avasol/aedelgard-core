"""Acceptance tests for scripts/export_public.py — clean-root public export & audit gate.

All fixtures use synthetic placeholder names/tokens only (never private operator
identities or real credentials).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "export_public.py"


def _run_export(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _make_sample_repo(base: Path) -> Path:
    src = base / "src_repo"
    src.mkdir(parents=True)
    (src / "README.md").write_text(
        "# Aedelgard\nSee https://github.com/oldorg/aedelgard-body for source.\n",
        encoding="utf-8",
    )
    (src / "LICENSE").write_text(
        "MIT License\n\nCopyright (c) 2026 Placeholder Person\n\nPermission is hereby granted.\n",
        encoding="utf-8",
    )
    (src / "harness").mkdir()
    (src / "harness" / "core.py").write_text(
        'REPO = "https://github.com/oldorg/aedelgard-body"\n',
        encoding="utf-8",
    )
    # Internal runbooks and lineage files that must be excluded by default.
    (src / "packaging" / "windows").mkdir(parents=True)
    (src / "packaging" / "windows" / "CODE_SIGNING_EV.md").write_text(
        "Signatory: Placeholder Person\nContact: private@corp-example.se\n",
        encoding="utf-8",
    )
    (src / "packaging" / "windows" / "SIGNING.md").write_text(
        "Internal signing notes.\n", encoding="utf-8"
    )
    (src / "packaging" / "windows" / "SIGNING_KEYS_OF_THE_KINGDOM.md").write_text(
        "Internal HSM runbook.\n", encoding="utf-8"
    )
    (src / "packaging" / "windows" / "MSIX_MIGRATION_SPEC.md").write_text(
        "Internal org.nr 123456-7890.\n", encoding="utf-8"
    )
    (src / "docs").mkdir()
    (src / "docs" / "ROADMAP_macos_build.md").write_text(
        "Internal D-U-N-S notes.\n", encoding="utf-8"
    )
    (src / "docs" / "README_galadriel_lineage.md").write_text(
        "Legacy lineage doc.\n", encoding="utf-8"
    )
    (src / "LINEAGE.md").write_text("Private lineage.\n", encoding="utf-8")
    (src / "CACHING.md").write_text("Legacy caching doc.\n", encoding="utf-8")
    (src / "cmd").mkdir()
    (src / "cmd" / "galadriel.service").write_text(
        "Environment=HOME=" + "/home/" + "ubuntu\n", encoding="utf-8"
    )
    # Synthetic secret inside tests/ is allowed by the narrow test fixture allowlist.
    (src / "tests").mkdir()
    (src / "tests" / "test_dummy.py").write_text(
        'TOKEN = "ghp_synthetic000000000000000000000003"\n',
        encoding="utf-8",
    )
    return src


def test_clean_export_excludes_runbooks_rewrites_license_and_org(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    dest = tmp_path / "out_public"
    report_path = tmp_path / "report.json"

    res = _run_export(
        "--src", str(src),
        "--dest", str(dest),
        "--old-org", "oldorg",
        "--org", "aedelgard",
        "--copyright", "Aedelgard",
        "--report-json", str(report_path),
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"

    # Excluded internal runbooks and lineage files must not exist in dest.
    for excluded in (
        "packaging/windows/CODE_SIGNING_EV.md",
        "packaging/windows/SIGNING.md",
        "packaging/windows/SIGNING_KEYS_OF_THE_KINGDOM.md",
        "packaging/windows/MSIX_MIGRATION_SPEC.md",
        "docs/ROADMAP_macos_build.md",
        "docs/README_galadriel_lineage.md",
        "LINEAGE.md",
        "CACHING.md",
        "cmd/galadriel.service",
    ):
        assert not (dest / excluded).exists(), f"{excluded} must be excluded"

    # LICENSE copyright rewritten cleanly.
    lic = (dest / "LICENSE").read_text(encoding="utf-8")
    assert "Copyright (c) 2026 Aedelgard" in lic
    assert "Placeholder Person" not in lic

    # Org URL rewritten cleanly.
    readme = (dest / "README.md").read_text(encoding="utf-8")
    assert "https://github.com/aedelgard/aedelgard-body" in readme
    assert "oldorg" not in readme
    core = (dest / "harness" / "core.py").read_text(encoding="utf-8")
    assert "https://github.com/aedelgard/aedelgard-body" in core

    # Report JSON exists and is clean.
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is True
    assert report["findings"] == []
    assert report["excluded_count"] >= 9
    assert report["file_count"] >= 4


def test_export_fails_hard_on_secret_outside_tests(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    (src / "harness" / "leak.py").write_text(
        'API_KEY = "sk-ant-api03-LeakedSecretToken1234567890"\n',
        encoding="utf-8",
    )
    dest = tmp_path / "out_secret"
    report_path = tmp_path / "report.json"

    res = _run_export(
        "--src", str(src),
        "--dest", str(dest),
        "--old-org", "oldorg",
        "--org", "aedelgard",
        "--report-json", str(report_path),
    )
    assert res.returncode != 0, "live-looking secret outside tests/ must fail export"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is False
    assert any(f["path"] == "harness/leak.py" for f in report["findings"])


def test_export_fails_hard_on_non_public_email_and_local_path(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    op_home = "/home/" + "ubuntu"
    (src / "harness" / "ops.py").write_text(
        f'CONTACT = "founder@private-corp.se"\nBASE = "{op_home}/secrets"\n',
        encoding="utf-8",
    )
    dest = tmp_path / "out_pii"
    report_path = tmp_path / "report.json"

    res = _run_export(
        "--src", str(src),
        "--dest", str(dest),
        "--old-org", "oldorg",
        "--report-json", str(report_path),
    )
    assert res.returncode != 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is False
    kinds = {f["kind"] for f in report["findings"]}
    assert "email" in kinds
    assert "local_path" in kinds


def test_export_honors_external_blocklist_literal_regex_and_sha256(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    (src / "harness" / "notes.py").write_text(
        '# SecretProjectX and org 559900-1122 and secretword99\n',
        encoding="utf-8",
    )
    digest = hashlib.sha256(b"secretword99").hexdigest()
    blocklist = tmp_path / "private_blocklist.txt"
    blocklist.write_text(
        f"# private rules\nSecretProjectX\nre:\\b559900-1122\\b\nsha256:{digest}\n",
        encoding="utf-8",
    )
    dest = tmp_path / "out_block"
    report_path = tmp_path / "report.json"

    res = _run_export(
        "--src", str(src),
        "--dest", str(dest),
        "--old-org", "oldorg",
        "--blocklist-file", str(blocklist),
        "--report-json", str(report_path),
    )
    assert res.returncode != 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is False
    assert len(report["findings"]) >= 3


def test_init_git_creates_single_clean_root_commit(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    dest = tmp_path / "out_git"

    res = _run_export(
        "--src", str(src),
        "--dest", str(dest),
        "--old-org", "oldorg",
        "--org", "aedelgard",
        "--copyright", "Aedelgard",
        "--init-git",
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"

    count = subprocess.check_output(
        ["git", "-C", str(dest), "rev-list", "--count", "HEAD"], text=True
    ).strip()
    assert count == "1"

    author = subprocess.check_output(
        ["git", "-C", str(dest), "log", "-1", "--format=%an <%ae>"], text=True
    ).strip()
    assert author == "Aedelgard <dev@aedelgard.com>"


def _git_in(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def _make_public_clone(base: Path) -> Path:
    """A stand-in for a clone of the public repo with one earlier release on main."""
    public = base / "public_clone"
    public.mkdir()
    subprocess.run(["git", "init", "-q", str(public)], check=True)
    (public / "README.md").write_text("previous release\n", encoding="utf-8")
    (public / "stale.py").write_text("gone in the next export\n", encoding="utf-8")
    _git_in(public, "add", "-A")
    _git_in(
        public, "-c", "user.name=Prev", "-c", "user.email=prev@example.com",
        "-c", "commit.gpgsign=false", "commit", "-q", "-m", "release: previous",
    )
    return public


def test_onto_git_commits_export_on_top_of_public_history(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    _git_in(src, "add", "-A")
    _git_in(
        src, "-c", "user.name=Src", "-c", "user.email=src@example.com",
        "-c", "commit.gpgsign=false", "commit", "-q", "-m", "source",
    )
    source_sha = _git_in(src, "rev-parse", "HEAD")
    public = _make_public_clone(tmp_path)
    base_sha = _git_in(public, "rev-parse", "HEAD")

    res = _run_export(
        "--src", str(src),
        "--dest", str(public),
        "--old-org", "oldorg",
        "--org", "aedelgard",
        "--onto-git",
        "--message", "release: 9.9.9-mind (Sample)",
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"

    # One new commit whose parent is the public repo's previous head: a normal PR.
    assert _git_in(public, "rev-parse", "HEAD^") == base_sha
    assert _git_in(public, "rev-list", "--count", "HEAD") == "2"
    assert _git_in(public, "log", "-1", "--format=%an <%ae>") == "Aedelgard <dev@aedelgard.com>"
    body = _git_in(public, "log", "-1", "--format=%B")
    assert body.startswith("release: 9.9.9-mind (Sample)")
    assert body.endswith(f"Source-Commit: {source_sha}")
    # The tree is exactly the export: files gone from the source are gone here.
    assert not (public / "stale.py").exists()
    assert (public / "harness" / "core.py").is_file()
    assert _git_in(public, "status", "--porcelain") == ""


def test_onto_git_refuses_a_dest_that_is_not_a_clone(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    dest = tmp_path / "plain_dir"
    dest.mkdir()
    (dest / "keep.txt").write_text("not a clone\n", encoding="utf-8")
    res = _run_export("--src", str(src), "--dest", str(dest), "--onto-git")
    assert res.returncode == 2
    assert (dest / "keep.txt").is_file()  # nothing was deleted


def test_onto_git_and_init_git_are_exclusive(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    res = _run_export(
        "--src", str(src), "--dest", str(tmp_path / "out"), "--onto-git", "--init-git"
    )
    assert res.returncode == 2


def test_export_refuses_dest_inside_src(tmp_path: Path):
    src = _make_sample_repo(tmp_path)
    res = _run_export("--src", str(src), "--dest", str(src / "sub"))
    assert res.returncode != 0


def test_export_allows_placeholder_windows_user_paths_but_blocks_real_usernames(
    tmp_path: Path,
):
    src = _make_sample_repo(tmp_path)
    (src / "tests" / "test_paths.py").write_text(
        'P1 = r"C:\\Users\\alice\\Documents"\n'
        'P2 = r"C:\\Users\\bob\\AppData\\Local\\Aedelgard"\n'
        'P3 = r"C:\\Users\\user\\Desktop"\n',
        encoding="utf-8",
    )
    (src / "docs" / "GUIDE.md").write_text(
        "Example path: `C:\\Users\\<user>\\AppData\\Roaming\\Aedelgard`.\n",
        encoding="utf-8",
    )
    dest_ok = tmp_path / "out_ok"
    report_ok = tmp_path / "report_ok.json"
    res_ok = _run_export(
        "--src", str(src),
        "--dest", str(dest_ok),
        "--old-org", "oldorg",
        "--org", "aedelgard",
        "--copyright", "Aedelgard",
        "--report-json", str(report_ok),
    )
    assert res_ok.returncode == 0, f"stdout={res_ok.stdout}\nstderr={res_ok.stderr}"
    assert json.loads(report_ok.read_text(encoding="utf-8"))["findings"] == []

    # A real-looking username must still fail hard.
    (src / "tests" / "test_paths.py").write_text(
        'LEAK = r"C:\\Users\\realperson\\Documents"\n',
        encoding="utf-8",
    )
    dest_bad = tmp_path / "out_bad"
    report_bad = tmp_path / "report_bad.json"
    res_bad = _run_export(
        "--src", str(src),
        "--dest", str(dest_bad),
        "--old-org", "oldorg",
        "--org", "aedelgard",
        "--copyright", "Aedelgard",
        "--report-json", str(report_bad),
    )
    assert res_bad.returncode != 0
    bad = json.loads(report_bad.read_text(encoding="utf-8"))
    assert bad["ok"] is False
    assert any(
        f["kind"] == "local_path" and f["path"] == "tests/test_paths.py"
        for f in bad["findings"]
    )


def test_export_excludes_forbidden_strings_guard_set_and_export_ignore(tmp_path):
    """packaging/forbidden_strings.txt and .gitattributes export-ignore files
    must never be copied into the public export, while the leak gate still
    reads src/packaging/forbidden_strings.txt to audit the exported files."""
    import hashlib

    src = _make_sample_repo(tmp_path / "src")
    secret_token = "xylophoneguardtoken"
    digest = hashlib.sha256(secret_token.encode("utf-8")).hexdigest()
    (src / "packaging").mkdir(exist_ok=True)
    (src / "packaging" / "forbidden_strings.txt").write_text(
        f"# private guard set\nsha256:{digest}\n",
        encoding="utf-8",
    )
    (src / "internal_only.txt").write_text("do not export\n", encoding="utf-8")
    (src / ".gitattributes").write_text(
        "packaging/forbidden_strings.txt export-ignore\n"
        "internal_only.txt export-ignore\n",
        encoding="utf-8",
    )

    dest_clean = tmp_path / "out_clean"
    report_clean = tmp_path / "report_clean.json"
    res_clean = _run_export(
        "--src", str(src),
        "--dest", str(dest_clean),
        "--old-org", "oldorg",
        "--org", "aedelgard",
        "--copyright", "Aedelgard",
        "--report-json", str(report_clean),
    )
    assert res_clean.returncode == 0, f"stdout={res_clean.stdout}\nstderr={res_clean.stderr}"
    assert not (dest_clean / "packaging" / "forbidden_strings.txt").exists()
    assert not (dest_clean / "internal_only.txt").exists()

    # The guard list must still be enforced against exported files even though
    # it is excluded from the destination tree.
    (src / "harness" / "leaky.py").write_text(
        f'NOTE = "{secret_token}"\n',
        encoding="utf-8",
    )
    dest_leak = tmp_path / "out_leak"
    report_leak = tmp_path / "report_leak.json"
    res_leak = _run_export(
        "--src", str(src),
        "--dest", str(dest_leak),
        "--old-org", "oldorg",
        "--org", "aedelgard",
        "--copyright", "Aedelgard",
        "--report-json", str(report_leak),
    )
    assert res_leak.returncode != 0
    leak_report = json.loads(report_leak.read_text(encoding="utf-8"))
    assert leak_report["ok"] is False
    assert any(
        f["path"] == "harness/leaky.py" for f in leak_report["findings"]
    )


def test_default_org_and_copyright_are_avasol_and_millenion_ab(tmp_path: Path):
    """Default --org and --copyright must target avasol and Millenion AB so
    omitting flags cannot silently regress to an unowned org or non-entity."""
    src = _make_sample_repo(tmp_path)
    dest = tmp_path / "out_defaults"
    report_path = tmp_path / "report_defaults.json"

    res = _run_export(
        "--src", str(src),
        "--dest", str(dest),
        "--old-org", "oldorg",
        "--report-json", str(report_path),
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is True
    assert report["org"] == "avasol"
    assert report["copyright"] == "Millenion AB"

    lic = (dest / "LICENSE").read_text(encoding="utf-8")
    assert "Copyright (c) 2026 Millenion AB" in lic
    assert "Placeholder Person" not in lic

    readme = (dest / "README.md").read_text(encoding="utf-8")
    assert "https://github.com/avasol/aedelgard-body" in readme
    assert "oldorg" not in readme


def test_nested_license_files_are_never_rewritten(tmp_path: Path):
    """Only the repository root LICENSE may be rewritten; nested or third-party
    LICENSE files must retain their original copyright holder untouched."""
    src = _make_sample_repo(tmp_path)
    nested = src / "vendor" / "thirdparty" / "LICENSE"
    nested.parent.mkdir(parents=True)
    nested.write_text(
        "MIT License\n\nCopyright (c) 2024 Upstream Author\n",
        encoding="utf-8",
    )
    dest = tmp_path / "out_nested_lic"

    res = _run_export(
        "--src", str(src),
        "--dest", str(dest),
        "--old-org", "oldorg",
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"

    root_lic = (dest / "LICENSE").read_text(encoding="utf-8")
    assert "Copyright (c) 2026 Millenion AB" in root_lic

    nested_lic = (dest / "vendor" / "thirdparty" / "LICENSE").read_text(encoding="utf-8")
    assert "Copyright (c) 2024 Upstream Author" in nested_lic
    assert "Millenion AB" not in nested_lic




def test_export_keeps_the_executable_bit(tmp_path: Path):
    """A shipped hook or build script must stay runnable in the export.

    The copy rewrites text in place, which used to drop the mode bits: core's
    packaging/hooks/pre-commit landed as 100644 and its hook tests failed.
    """
    import os
    import stat

    src = _make_sample_repo(tmp_path)
    hook = src / "packaging" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True)
    hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(hook, 0o755)
    dest = tmp_path / "out_public"

    res = _run_export("--src", str(src), "--dest", str(dest), "--old-org", "oldorg")
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"

    assert (dest / "packaging" / "hooks" / "pre-commit").stat().st_mode & stat.S_IXUSR
    assert not (dest / "README.md").stat().st_mode & stat.S_IXUSR
