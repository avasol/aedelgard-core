"""Acceptance tests for Shell Discipline (Rung 1 inline ceiling + Rung 2 recipe shadowing)."""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from harness import reflex_arc, shell_discipline


@pytest.fixture(autouse=True)
def _discipline_on(monkeypatch):
    """The rungs are off by default; these tests exercise them switched on."""
    monkeypatch.setenv("AEDELGARD_SHELL_DISCIPLINE", "1")


def test_discipline_is_off_unless_switched_on(monkeypatch):
    monkeypatch.delenv("AEDELGARD_SHELL_DISCIPLINE", raising=False)
    assert shell_discipline.is_enabled() is False
    body = "x = 1; " * 60
    assert shell_discipline.check(f"python3 -c '{body}'", tier="yellow") is None


def _write_recipe(cdir: Path, name: str, **extra) -> Path:
    data = {
        "name": name,
        "purpose": f"Run {name}",
        "success": "ok",
        "steps": {"posix": ["echo ok"], "windows": ["echo ok"]},
    }
    data.update(extra)
    p = cdir / f"{name}.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


# ── Rung 1: Inline-script ceiling ──────────────────────────────────────────

class TestInlineScriptCeiling:
    def test_short_inline_python_allowed(self):
        cmd = "python3 -c \"import sys; print(sys.version)\""
        assert shell_discipline.check_inline_ceiling(cmd) is None

    def test_long_inline_python_blocked(self):
        body = "x = 1; " * 50  # > 240 chars
        cmd = f"python3 -c '{body}'"
        reason = shell_discipline.check_inline_ceiling(cmd)
        assert reason is not None
        assert reason.startswith("[BLOCKED:shell-discipline]")
        assert "write_file" in reason or "commands/" in reason

    def test_multiline_inline_python_blocked(self):
        cmd = "python3 -c '\na = 1\nb = 2\nc = 3\nd = 4\n'"
        reason = shell_discipline.check_inline_ceiling(cmd)
        assert reason is not None
        assert reason.startswith("[BLOCKED:shell-discipline]")

    def test_venv_path_inline_python_blocked(self):
        body = "print('hello world') # " + ("a" * 250)
        cmd = f"/opt/venv/bin/python -c \"{body}\""
        reason = shell_discipline.check_inline_ceiling(cmd)
        assert reason is not None
        assert reason.startswith("[BLOCKED:shell-discipline]")

    def test_file_based_python_script_allowed_even_when_long(self):
        long_arg = "a" * 300
        cmd = f"python3 scripts/build_release.py --manifest {long_arg}"
        assert shell_discipline.check_inline_ceiling(cmd) is None

    def test_bash_c_long_blocked(self):
        body = "echo hi && " * 30 + "echo done"
        cmd = f"bash -c '{body}'"
        reason = shell_discipline.check_inline_ceiling(cmd)
        assert reason is not None
        assert reason.startswith("[BLOCKED:shell-discipline]")

    def test_short_heredoc_allowed(self):
        cmd = "cat <<'EOF'\nline1\nline2\nEOF"
        assert shell_discipline.check_inline_ceiling(cmd) is None

    def test_long_heredoc_lines_blocked(self):
        lines = "\n".join(f"line {i}" for i in range(8))
        cmd = f"cat <<'EOF' > /tmp/out.txt\n{lines}\nEOF"
        reason = shell_discipline.check_inline_ceiling(cmd)
        assert reason is not None
        assert reason.startswith("[BLOCKED:shell-discipline]")

    def test_long_heredoc_chars_blocked(self):
        body = "x" * 350
        cmd = f"cat <<EOF > /tmp/out.txt\n{body}\nEOF"
        reason = shell_discipline.check_inline_ceiling(cmd)
        assert reason is not None
        assert reason.startswith("[BLOCKED:shell-discipline]")

    def test_short_green_chain_allowed(self):
        cmd = "git status && git diff --stat && ls -la && pwd && date"
        assert shell_discipline.check_inline_ceiling(cmd, tier="green") is None

    def test_long_green_chain_over_8_blocked(self):
        cmd = " && ".join(["pwd"] * 9)
        reason = shell_discipline.check_inline_ceiling(cmd, tier="green")
        assert reason is not None
        assert reason.startswith("[BLOCKED:shell-discipline]")

    def test_mutating_chain_over_3_stages_blocked(self):
        cmd = "mkdir -p /tmp/a && cp /tmp/x /tmp/a/x && mv /tmp/a/x /tmp/a/y && rm /tmp/a/y"
        reason = shell_discipline.check_inline_ceiling(cmd, tier="yellow")
        assert reason is not None
        assert reason.startswith("[BLOCKED:shell-discipline]")

    def test_pipeline_counts_as_one_stage(self):
        cmd = "git log --oneline | grep feat | head -n 5 | wc -l"
        assert shell_discipline.check_inline_ceiling(cmd, tier="green") is None

    def test_env_disable_switch(self, monkeypatch):
        monkeypatch.setenv("AEDELGARD_SHELL_DISCIPLINE", "0")
        assert shell_discipline.is_enabled() is False
        body = "x = 1; " * 60
        assert shell_discipline.check(f"python3 -c '{body}'", tier="yellow") is None

    def test_defcon_and_deny_tiers_not_masked(self):
        body = "x = 1; " * 60
        cmd = f"python3 -c '{body}'"
        assert shell_discipline.check(cmd, tier="defcon") is None
        assert shell_discipline.check(cmd, tier="deny") is None


# ── Rung 2: Recipe-first shadowing ─────────────────────────────────────────

class TestRecipeShadowing:
    def test_plain_shadow_blocks_and_names_recipe(self, tmp_path):
        _write_recipe(
            tmp_path,
            "mind-release",
            shadows=["scripts/release.py"],
        )
        reason = shell_discipline.check(
            "python3 scripts/release.py --tag v1.0.0",
            commands_dir=tmp_path,
            tier="yellow",
        )
        assert reason is not None
        assert reason.startswith("[BLOCKED:recipe-shadow]")
        assert "mind-release" in reason
        assert 'run_shell(recipe="mind-release")' in reason

    def test_plain_shadow_respects_word_boundaries(self, tmp_path):
        _write_recipe(tmp_path, "deploy-site", shadows=["deploy.sh"])
        # Exact token matches
        assert shell_discipline.check("./deploy.sh --prod", commands_dir=tmp_path) is not None
        # Substring inside another word does NOT match
        assert shell_discipline.check("cat my_deploy.sh_backup", commands_dir=tmp_path) is None

    def test_regex_shadow_matches(self, tmp_path):
        _write_recipe(
            tmp_path,
            "broker-deploy",
            shadows=[r"re:\baws\s+lambda\s+update-function-code\b"],
        )
        reason = shell_discipline.check(
            "aws lambda update-function-code --function-name svc --zip-file fileb://a.zip",
            commands_dir=tmp_path,
            tier="red",
        )
        assert reason is not None
        assert reason.startswith("[BLOCKED:recipe-shadow]")
        assert 'run_shell(recipe="broker-deploy")' in reason

    def test_stale_recipe_does_not_shadow(self, tmp_path):
        _write_recipe(
            tmp_path,
            "mind-release",
            stale=True,
            shadows=["scripts/release.py"],
        )
        assert shell_discipline.check(
            "python3 scripts/release.py --tag v1.0.0",
            commands_dir=tmp_path,
            tier="yellow",
        ) is None

    def test_shadow_runs_before_inline_ceiling(self, tmp_path):
        _write_recipe(tmp_path, "mind-release", shadows=["scripts/release.py"])
        cmd = "python3 -c '" + ("# scripts/release.py " * 20) + "'"
        reason = shell_discipline.check(cmd, commands_dir=tmp_path, tier="yellow")
        assert reason is not None
        assert reason.startswith("[BLOCKED:recipe-shadow]")

    def test_load_recipe_validates_shadows(self, tmp_path):
        _write_recipe(tmp_path, "good-one", shadows=["scripts/a.py", r"re:\bfoo\b"])
        loaded = reflex_arc.load_recipe(tmp_path, "good-one")
        assert loaded["shadows"] == ["scripts/a.py", r"re:\bfoo\b"]

        # Non-list shadows rejected
        _write_recipe(tmp_path, "bad-type", shadows="scripts/a.py")
        with pytest.raises(reflex_arc.RecipeError):
            reflex_arc.load_recipe(tmp_path, "bad-type")

        # Bad regex rejected
        _write_recipe(tmp_path, "bad-re", shadows=["re:[unclosed"])
        with pytest.raises(reflex_arc.RecipeError):
            reflex_arc.load_recipe(tmp_path, "bad-re")

        # Too many entries rejected
        _write_recipe(tmp_path, "too-many", shadows=[f"cmd-{i}" for i in range(17)])
        with pytest.raises(reflex_arc.RecipeError):
            reflex_arc.load_recipe(tmp_path, "too-many")

    def test_armoury_index_surfaces_shadows_for_active_only(self, tmp_path):
        _write_recipe(tmp_path, "active-rec", shadows=["scripts/release.py"])
        _write_recipe(tmp_path, "stale-rec", stale=True, shadows=["scripts/old.py"])
        text = reflex_arc.armoury_index_text(tmp_path)
        assert "active-rec" in text
        assert "owns: scripts/release.py" in text
        assert "stale-rec" in text
        assert "owns: scripts/old.py" not in text

    def test_agent_run_shell_wires_shell_discipline_without_touching_safety_py(self):
        from harness import agent
        src = inspect.getsource(agent.MindAgent._respond_inner)
        assert "shell_discipline" in src
        safety_lines = len(
            (Path(__file__).resolve().parents[1] / "harness" / "safety.py")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        assert safety_lines <= 1500
