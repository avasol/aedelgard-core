"""H1 (docs/SPEC_convoy4.md): the private-name check runs at commit time.

The plaintext test token below is made up; only its sha256 goes into a temporary
guard file, through AEDELGARD_FORBIDDEN_FILE."""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "packaging" / "check_private_names.py"
HOOK = ROOT / "packaging" / "hooks" / "pre-commit"
TOKEN = "zqxvplonk"


def _guard(tmp_path):
    g = tmp_path / "guard.txt"
    g.write_text("sha256:" + hashlib.sha256(TOKEN.encode()).hexdigest() + "\n")
    return g


def _run(args, guard, cwd=None):
    env = dict(os.environ, AEDELGARD_FORBIDDEN_FILE=str(guard))
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd,
                          capture_output=True, text=True, env=env)


def test_clean_file_passes_silently(tmp_path):
    f = tmp_path / "ok.md"
    f.write_text("the operator released a build\n")
    r = _run([str(f)], _guard(tmp_path))
    assert r.returncode == 0
    assert r.stdout.strip() == ""


def test_private_token_fails_and_never_prints_it(tmp_path):
    f = tmp_path / "leak.md"
    f.write_text(f"Spec for {TOKEN.capitalize()}'s body\n")
    r = _run([str(f)], _guard(tmp_path))
    assert r.returncode == 1
    out = r.stdout + r.stderr
    assert "leak.md" in out and "sha256:" in out
    assert TOKEN not in out.lower()


def test_token_inside_compound_is_caught(tmp_path):
    f = tmp_path / "c.py"
    f.write_text(f"path = '/home/{TOKEN}-box/x'\n")
    assert _run([str(f)], _guard(tmp_path)).returncode == 1


def test_binary_and_missing_files_are_skipped(tmp_path):
    b = tmp_path / "x.bin"
    b.write_bytes(b"\xff\xfe\x00" + TOKEN.encode("utf-16"))
    r = _run([str(b), str(tmp_path / "gone.md")], _guard(tmp_path))
    assert r.returncode == 0


def test_tokenizer_matches_the_suite_guard():
    sys.path.insert(0, str(ROOT / "packaging"))
    sys.path.insert(0, str(ROOT / "tests"))
    import check_private_names as cpn
    import test_no_private_names as t
    for s in ["Hello /home/alice/x.y", "a-b_c.d e", "Lord of x-1.2.3", "ÅÄÖ mixed CASE"]:
        assert cpn._tokens_in(s) == t._tokens_in(s)


def test_hook_is_executable_and_uses_staged_files():
    assert HOOK.is_file()
    assert HOOK.stat().st_mode & stat.S_IXUSR
    src = HOOK.read_text()
    assert "git diff --cached --name-only --diff-filter=ACMR" in src
    assert "check_private_names.py" in src


def test_hook_refuses_a_commit_carrying_the_token(tmp_path):
    repo = tmp_path / "r"
    (repo / "packaging" / "hooks").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "packaging" / "check_private_names.py")
    shutil.copy(HOOK, repo / "packaging" / "hooks" / "pre-commit")
    guard = _guard(tmp_path)
    env = dict(os.environ, AEDELGARD_FORBIDDEN_FILE=str(guard),
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@e")
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, env=env, capture_output=True, text=True)
    g("init", "-q")
    g("config", "core.hooksPath", "packaging/hooks")
    (repo / "ok.md").write_text("fine\n")
    g("add", "-A")
    assert g("commit", "-qm", "ok").returncode == 0
    (repo / "bad.md").write_text(f"{TOKEN}\n")
    g("add", "bad.md")
    r = g("commit", "-qm", "bad")
    assert r.returncode != 0
    assert TOKEN not in (r.stdout + r.stderr).lower()
