"""THE RATCHET (2026-09-30): packaging/test_gate.py - no release may add a failing test."""
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("test_gate_mod", REPO / "packaging" / "test_gate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAMPLE = """\
........F.....E
=========================== short test summary info ===========================
FAILED tests/test_a.py::test_one - AssertionError: assert 1 == 2
FAILED tests/test_b.py::test_param[C:/Windows/x] - OSError: nope - with a dash
ERROR tests/test_c.py - ModuleNotFoundError: No module named 'winrt'
ERROR tests/test_d.py::test_fixture
2 failed, 10 passed, 2 errors in 1.23s
"""


def test_parse_failures_reads_the_short_summary():
    got = _load().parse_failures(SAMPLE)
    assert got == {"tests/test_a.py::test_one", "tests/test_b.py::test_param[C:/Windows/x]",
                   "tests/test_c.py", "tests/test_d.py::test_fixture"}


def test_compare_separates_new_from_fixed():
    new, fixed = _load().compare({"a", "b", "n"}, {"a", "b", "gone"})
    assert new == ["n"] and fixed == ["gone"]


def _gate_with(tmp_path, monkeypatch, baseline_lines, current):
    mod = _load()
    monkeypatch.setattr(mod, "BASELINE_DIR", tmp_path)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    if baseline_lines is not None:
        (tmp_path / f"{mod.platform_key()}.txt").write_text("\n".join(baseline_lines) + "\n", encoding="utf-8")
    monkeypatch.setattr(mod, "run_suite", lambda: (set(current), "N failed in 1s"))
    monkeypatch.setattr(mod, "dirty_paths", lambda: [])
    return mod.gate()


def test_dirty_tree_refuses_before_running_anything(tmp_path, monkeypatch, capsys):
    # 2026-10-02: fd03198 shipped two EMPTY files that were full on disk; the
    # gate had blessed the working tree. The verdict must be about a commit.
    mod = _load()
    monkeypatch.setattr(mod, "BASELINE_DIR", tmp_path)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    (tmp_path / f"{mod.platform_key()}.txt").write_text("tests/x.py::known\n", encoding="utf-8")
    monkeypatch.setattr(mod, "dirty_paths", lambda: ["harness/portable_ids.py"])
    ran = []
    monkeypatch.setattr(mod, "run_suite", lambda: ran.append(1) or (set(), "0 failed"))
    assert mod.gate() == 1 and ran == []
    out = capsys.readouterr().out
    assert "differs from HEAD" in out and "harness/portable_ids.py" in out
    assert mod.gate(allow_dirty=True) == 0
    assert "NOT a verdict" in capsys.readouterr().out


def test_dirty_paths_sees_untracked_and_modified(tmp_path, monkeypatch):
    import subprocess
    mod = _load()
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "a.py"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-q", "-m", "c"], check=True)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    assert mod.dirty_paths() == []
    (tmp_path / "a.py").write_text("", encoding="utf-8")   # the empty-file case
    (tmp_path / "new.py").write_text("y\n", encoding="utf-8")
    assert sorted(mod.dirty_paths()) == ["a.py", "new.py"]


def test_release_gates_only_the_commit_it_ships():
    rel_path = REPO / "packaging" / "release.py"
    if not rel_path.exists():
        import pytest
        pytest.skip("packaging/release.py is excluded from public export")
    src = rel_path.read_text(encoding="utf-8")
    i = src.index("test_gate.gate()")
    assert "rev-parse" in src[i - 900:i] and "is not {args.to_ref}" in src[i - 900:i]


def test_new_failure_refuses(tmp_path, monkeypatch, capsys):
    rc = _gate_with(tmp_path, monkeypatch, ["# header", "tests/x.py::known"],
                    {"tests/x.py::known", "tests/y.py::brand_new"})
    assert rc == 1
    out = capsys.readouterr().out
    assert "REFUSED" in out and "NEW: tests/y.py::brand_new" in out


def test_known_failures_pass_and_fixed_ones_are_named(tmp_path, monkeypatch, capsys):
    rc = _gate_with(tmp_path, monkeypatch, ["tests/x.py::known", "tests/z.py::healed"],
                    {"tests/x.py::known"})
    assert rc == 0
    assert "FIXED (drop from baseline): tests/z.py::healed" in capsys.readouterr().out


def test_missing_baseline_is_never_all_clear(tmp_path, monkeypatch, capsys):
    rc = _gate_with(tmp_path, monkeypatch, None, set())
    assert rc == 1 and "no baseline" in capsys.readouterr().out


def test_update_baseline_writes_sorted_with_header(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "BASELINE_DIR", tmp_path)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "run_suite", lambda: ({"b::t", "a::t"}, "2 failed in 1s"))
    assert mod.main(["--update-baseline"]) == 0
    text = (tmp_path / f"{mod.platform_key()}.txt").read_text(encoding="utf-8")
    assert text.startswith("# Known failures") and "\na::t\nb::t\n" in text
    assert mod.read_baseline(tmp_path / f"{mod.platform_key()}.txt") == {"a::t", "b::t"}


def test_release_runs_the_gate_before_anything_fires():
    rel_path = REPO / "packaging" / "release.py"
    if not rel_path.exists():
        import pytest
        pytest.skip("packaging/release.py is excluded from public export")
    src = rel_path.read_text(encoding="utf-8")
    main = src.split("def main():")[1]
    assert "test_gate.gate()" in main and "--skip-tests" in src
    assert main.index("test_gate.gate()") < main.index("git_changed_files(")
    assert "TEST GATE SKIPPED" in main   # a bypass is never silent


def test_changing_the_gate_ships_nothing():
    """The gate is release tooling: editing it must never buy a signature."""
    if not (REPO / "packaging" / "release.py").exists():
        import pytest
        pytest.skip("packaging/release.py is excluded from public export")
    import sys
    sys.path.insert(0, str(REPO / "packaging"))
    from release import classify
    assert classify(["packaging/test_gate.py"]) == (False, False, False, False)
    assert classify(["tests/known_failures/windows.txt"]) == (False, False, False, False)


def test_windows_baseline_is_committed():
    assert (REPO / "tests" / "known_failures" / "windows.txt").exists()


# 2026-10-07: the gate said PASS when pytest never ran (an interpreter without
# pytest: "(no summary)", zero failures parsed, so every baseline entry looked
# FIXED). A suite that did not run is never a pass.

def test_a_suite_that_did_not_run_refuses(tmp_path, monkeypatch, capsys):
    mod = _load()
    monkeypatch.setattr(mod, "BASELINE_DIR", tmp_path)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    (tmp_path / f"{mod.platform_key()}.txt").write_text("tests/test_a.py::test_one\n", encoding="utf-8")
    monkeypatch.setattr(mod, "run_suite", lambda: (set(), "(no summary)"))
    monkeypatch.setattr(mod, "dirty_paths", lambda: [])
    assert mod.gate() == 1
    out = capsys.readouterr().out
    assert "REFUSED" in out and "did not run" in out
    assert "PASS" not in out


def test_run_suite_reports_no_summary_when_pytest_is_missing(tmp_path, monkeypatch):
    import sys
    mod = _load()
    fake = tmp_path / "python-without-pytest"
    fake.write_text("#!/bin/sh\necho 'No module named pytest' >&2\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(fake))
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    failures, summary = mod.run_suite()
    assert summary == "(no summary)" and failures == set()


def test_onboarding_runs_once_in_fresh_process_and_still_blocks(tmp_path, monkeypatch):
    gate = _load()
    monkeypatch.setattr(gate, 'REPO_ROOT', tmp_path)
    tests = tmp_path / 'tests'
    tests.mkdir()
    target = 'tests/test_local_onboarding_browser.py'
    other = 'tests/test_other_browser.py'
    for path in (target, other):
        (tmp_path / path).touch()
    calls = []
    failure = target + '::test_local_setup_and_keys_in_browser'

    def run(paths, *, parallel):
        assert not parallel
        calls.append(paths)
        if target in paths:
            return {failure}, '1 failed in 1.00s'
        return set(), '1 passed in 1.00s'

    monkeypatch.setattr(gate, '_run_pytest_pass', run)
    failures, summary = gate.run_suite()
    assert sorted(calls) == sorted([[target], [other]])
    assert failures == {failure}
    assert '1 failed, 1 passed' in summary


def test_ci_preserves_first_traceback_without_captured_output(tmp_path, monkeypatch, capsys):
    gate = _load()
    monkeypatch.setattr(gate, 'REPO_ROOT', tmp_path)
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.setenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', '1')
    probe = tmp_path / 'test_probe.py'
    probe.write_text("def test_first():\n    print('capture-marker')\n    raise ValueError('first-run')\n", encoding='utf-8')
    failed, summary = gate._run_pytest_pass([probe.name], parallel=False)
    assert failed == {'test_probe.py::test_first'} and '1 failed' in summary
    log = capsys.readouterr()
    assert not log.out and 'test_probe.py:3' in log.err
    assert 'ValueError: first-run' in log.err and 'capture-marker' not in log.err
    probe.write_text('def test_first(): pass\n', encoding='utf-8')
    assert not gate._run_pytest_pass([probe.name], parallel=False)[0]
    assert not capsys.readouterr().err
