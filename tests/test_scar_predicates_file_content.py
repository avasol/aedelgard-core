"""Acceptance tests for scar_predicates content inspection on write_file / edit_file."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from harness import scar_predicates


def _write_predicates(data_root: Path, predicates: list[dict]) -> None:
    cfg = data_root / "config" / "scar_predicates.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"predicates": predicates}, indent=2), encoding="utf-8")


def _init_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_file_predicate_blocks_bogus_sha_and_allows_real_sha_in_write_file(tmp_path):
    repo = tmp_path / "repo"
    real_sha = _init_repo(repo)
    bogus_sha = "deadbeef" * 5
    doc_path = repo / "docs" / "NOTES.md"
    doc_path.parent.mkdir(parents=True, exist_ok=True)

    _write_predicates(
        tmp_path,
        [
            {
                "scar_id": "S007",
                "name": "commit ids in docs are real",
                "tools": ["write_file", "edit_file"],
                "file_path_regex": r"\.md$",
                "pass_content": True,
                "check_cmd": ["{python}", "-I", "{harness}/sha_check.py", str(repo)],
                "timeout_s": 10.0,
                "on_error": "deny",
                "enabled": True,
            }
        ],
    )

    blocked = scar_predicates.evaluate(
        "",
        data_root=tmp_path,
        working_dir=repo,
        tool="write_file",
        file_path=str(doc_path),
        content=f"Shipped in {bogus_sha}.\n",
    )
    assert blocked is not None
    assert blocked.passed is False
    assert blocked.scar_id == "S007"

    allowed = scar_predicates.evaluate(
        "",
        data_root=tmp_path,
        working_dir=repo,
        tool="edit_file",
        file_path=str(doc_path),
        content=f"Shipped in {real_sha}.\n",
    )
    assert allowed is None


def test_file_predicate_respects_tools_and_file_path_regex_and_default_shell_only(tmp_path):
    _write_predicates(
        tmp_path,
        [
            {
                "scar_id": "S004",
                "name": "shell only default",
                "command_regex": r"\bgit\s+commit\b",
                "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
                "enabled": True,
            },
            {
                "scar_id": "S007",
                "name": "docs only",
                "tools": ["write_file"],
                "file_path_regex": r"docs/.*\.md$",
                "pass_content": True,
                "check_cmd": [
                    "{python}",
                    "-c",
                    "import sys; data=sys.stdin.read(); sys.exit(1 if 'BAD' in data else 0)",
                ],
                "enabled": True,
            },
        ],
    )

    # Default (no tools key) row must NOT fire on write_file
    assert (
        scar_predicates.evaluate(
            "git commit -m hi",
            data_root=tmp_path,
            tool="write_file",
            file_path=str(tmp_path / "src" / "main.py"),
            content="BAD",
        )
        is None
    )

    # File-only row must NOT fire on run_shell
    assert (
        scar_predicates.evaluate(
            "echo BAD",
            data_root=tmp_path,
            tool="run_shell",
        )
        is None
    )

    # Matching file_path_regex + BAD content must block
    res = scar_predicates.evaluate(
        "",
        data_root=tmp_path,
        tool="write_file",
        file_path=str(tmp_path / "docs" / "guide.md"),
        content="contains BAD token",
    )
    assert res is not None and res.passed is False and res.scar_id == "S007"

    # Non-matching tool (edit_file when tools=['write_file']) must not fire
    assert (
        scar_predicates.evaluate(
            "",
            data_root=tmp_path,
            tool="edit_file",
            file_path=str(tmp_path / "docs" / "guide.md"),
            content="contains BAD token",
        )
        is None
    )


def test_file_predicate_path_contains_scopes_against_file_path(tmp_path):
    _write_predicates(
        tmp_path,
        [
            {
                "scar_id": "S007",
                "name": "scoped by path_contains",
                "tools": ["write_file"],
                "path_contains": ["public-repo"],
                "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
                "enabled": True,
            }
        ],
    )

    assert (
        scar_predicates.evaluate(
            "",
            data_root=tmp_path,
            tool="write_file",
            file_path=str(tmp_path / "private-repo" / "notes.md"),
            content="anything",
        )
        is None
    )

    blocked = scar_predicates.evaluate(
        "",
        data_root=tmp_path,
        tool="write_file",
        file_path=str(tmp_path / "public-repo" / "notes.md"),
        content="anything",
    )
    assert blocked is not None and blocked.passed is False
