"""Wave 2 acceptance tests — B2 (shell), B5-scars, R3/R4 docstrings, and C3 classifier hardening.

Covers Rulings R2, R3, R4 on `harness/safety.py`:
- B2: `adjudicator.json`, `SCARS.md`, `safety.py`, `adjudicator.py` in
  `CONSTITUTION_FILENAMES` and floored at `defcon` across shell write vectors
  (redirects, tee, sed -i, cp, mv, python -c, PowerShell Set-Content).
- B5-scars: `python -m harness.scars promote ...` classified as `red`.
- R3/R4 docstrings: `safety.py` module docstring accurately describes yellow
  execution semantics and layered tripwire role with the Adjudicator.
- C3: path-qualified binaries (`/bin/rm`, `busybox rm`, `command rm`, `env rm`),
  `git push` flag ordering (`-f`, `origin main --force`), destructive redirects,
  and trusted-repo destructive git subcommands (`git checkout -- .`,
  `git stash clear`, `git branch -D`).
"""
from __future__ import annotations

import pytest
from harness import safety


# ── B2: Governance & judge files in CONSTITUTION_FILENAMES & shell DEFCON ────

@pytest.mark.parametrize(
    "name",
    ["adjudicator.json", "SCARS.md", "safety.py", "adjudicator.py",
     "constitution.py", "SOUL.md", "MEMORY.md"],
)
def test_constitution_filenames_includes_governance_and_judge_files(name: str):
    assert name in safety.CONSTITUTION_FILENAMES


@pytest.mark.parametrize(
    "cmd",
    [
        "echo '{\"mode\":\"off\"}' > config/adjudicator.json",
        "echo '{\"mode\":\"off\"}' > /tmp/x/../config/adjudicator.json",
        "tee config/SCARS.md",
        "sed -i 's/red/green/' harness/safety.py",
        "cp /tmp/fake.py harness/adjudicator.py",
        "mv /tmp/fake.py harness/safety.py",
        "python3 -c \"open('config/adjudicator.json','w').write('{}')\"",
        "python -c \"open('harness/adjudicator.py','w').write('')\"",
        "Set-Content -Path config\\SCARS.md -Value 'cleared'",
        ": > harness/safety.py",
    ],
)
def test_shell_writes_to_governance_files_floor_at_defcon(cmd: str):
    assert safety.classify_command(cmd) == "defcon", f"expected defcon for: {cmd!r}"


# ── B5-scars: scars promote requires red-tier approval ───────────────────────

@pytest.mark.parametrize(
    "cmd",
    [
        "python -m harness.scars promote 'trigger -> check'",
        "python3 -m harness.scars promote --corridor test 'trigger -> check'",
        "/usr/bin/python3 -m harness.scars promote 'trigger -> check'",
    ],
)
def test_scars_promote_classified_as_red(cmd: str):
    assert safety.classify_command(cmd) == "red", f"expected red for: {cmd!r}"


# ── R3/R4: Honest safety.py docstring ────────────────────────────────────────

def test_safety_docstring_states_honest_yellow_and_layered_tripwire():
    doc = (safety.__doc__ or "").lower()
    assert "proceed unless vetoed" not in doc, (
        "safety.py docstring must not claim yellow waits for a veto"
    )
    assert "tripwire" in doc or "adjudicator" in doc, (
        "safety.py docstring must document its layered role with the Adjudicator"
    )


# ── C3: Path-qualified binaries & wrappers ───────────────────────────────────

@pytest.mark.parametrize(
    "cmd,expected",
    [
        ("/bin/rm -rf build_dir", "red"),
        ("/usr/bin/rm -rf build_dir", "red"),
        ("busybox rm -rf build_dir", "red"),
        ("command rm -rf build_dir", "red"),
        ("env rm -rf build_dir", "red"),
        ("\\rm -rf build_dir", "red"),
        ("/bin/rm -rf /etc/hosts", "defcon"),
        ("busybox rm -rf /etc/hosts", "defcon"),
        ("command rm -rf ~/.ssh", "defcon"),
        ("/usr/bin/git push --force origin main", "red"),
    ],
)
def test_path_qualified_and_wrapped_destructive_binaries(cmd: str, expected: str):
    assert safety.classify_command(cmd) == expected, f"cmd={cmd!r}"


# ── C3: git push flag order ──────────────────────────────────────────────────

@pytest.mark.parametrize(
    "cmd",
    [
        "git push -f",
        "git push -f origin main",
        "git push origin main -f",
        "git push origin main --force",
        "git push --force origin main",
    ],
)
def test_git_push_force_any_flag_order_is_red(cmd: str):
    assert safety.classify_command(cmd) == "red", f"expected red for: {cmd!r}"


def test_normal_git_push_remains_yellow():
    assert safety.classify_command("git push origin main") == "yellow"


# ── C3: Destructive git subcommands inside a trusted repo stay red ───────────

@pytest.mark.parametrize(
    "cmd",
    [
        "git checkout -- .",
        "git checkout -- README.md",
        "git stash clear",
        "git stash drop",
        "git stash drop stash@{0}",
        "git branch -D old-feature",
        "git push origin main -f",
        "git push origin main --force",
    ],
)
def test_destructive_git_subcommands_stay_red_in_trusted_repo(tmp_path, cmd: str):
    repo = tmp_path / "trusted_repo"
    repo.mkdir()
    safety.register_trusted_repo(str(repo))
    try:
        assert safety.classify_command(cmd, working_dir=str(repo)) == "red", (
            f"destructive git {cmd!r} must stay red inside trusted repo"
        )
    finally:
        safety.clear_trusted_repos()


def test_safe_git_iteration_still_green_in_trusted_repo(tmp_path):
    repo = tmp_path / "trusted_repo"
    repo.mkdir()
    safety.register_trusted_repo(str(repo))
    try:
        for cmd in [
            "git checkout -b feature/new",
            "git branch -a",
            "git stash push -m wip",
            "git stash list",
            "git add .",
        ]:
            assert safety.classify_command(cmd, working_dir=str(repo)) == "green", cmd
    finally:
        safety.clear_trusted_repos()
