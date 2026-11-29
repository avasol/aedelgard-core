"""THE VENV OWED — a project that declares its dependencies is never tested bare.

Found live 2026-10-15 (organ job 9eb4f94df0fb): aedelgard-body carries a
requirements.lock but had no project venv yet, so resolve_test_cmd fell through to
the bare pinned runtime. The job ran without pytest and the drone spent its steps
blind; the verdict read "fail" for a reason that had nothing to do with its code.

Law: when a python test command is dispatched for a project that has a
requirements file (requirements.lock or requirements.txt) but no project venv,
the dispatch is REFUSED before anything runs, naming the file and the remedy
`/runtime venv <project path>`. A missing runtime still refuses first with
`/drone setup`. Projects without a requirements file keep running on the bare
runtime; projects with a venv keep running on it.

Planner-written (Galadriel); protected.
"""
import sys

import pytest

from harness import drone_service as ds
from harness import runtime as rt
from tests.test_drone_service import _proj
from tests.test_runtime_drone import _real_runtime, env  # noqa: F401  (fixture re-used)

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shim runtime")


def _dirs(tmp_path):
    data = tmp_path / "d"; data.mkdir(exist_ok=True)
    proj = tmp_path / "p"; proj.mkdir(exist_ok=True)
    return data, proj


def _fake_venv(data, proj):
    py = rt.venv_dir(data, proj) / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\n"); py.chmod(0o755)
    return py


@posix
@pytest.mark.parametrize("name", ["requirements.lock", "requirements.txt"])
def test_declared_deps_without_venv_refuse_with_the_remedy(tmp_path, name):
    data, proj = _dirs(tmp_path)
    _real_runtime(data)
    (proj / name).write_text("pytest==9 --hash=sha256:aa\n")
    with pytest.raises(rt.RuntimeRefusal) as exc:
        rt.resolve_test_cmd(data, proj, ["python", "-m", "pytest", "-q"])
    msg = str(exc.value)
    assert "/runtime venv" in msg
    assert str(proj) in msg
    assert name in msg


@posix
def test_no_requirements_file_still_runs_on_the_runtime(tmp_path):
    data, proj = _dirs(tmp_path)
    st = _real_runtime(data)
    out, kind, _ = rt.resolve_test_cmd(data, proj, ["python", "t.py"])
    assert kind == "runtime" and out == [st["exe"], "t.py"]


@posix
def test_declared_deps_with_venv_run_on_the_venv(tmp_path):
    data, proj = _dirs(tmp_path)
    _real_runtime(data)
    (proj / "requirements.lock").write_text("pytest==9 --hash=sha256:aa\n")
    py = _fake_venv(data, proj)
    out, kind, _ = rt.resolve_test_cmd(data, proj, ["python", "-m", "pytest"])
    assert kind == "venv" and out == [str(py), "-m", "pytest"]


def test_missing_runtime_still_names_drone_setup_first(tmp_path):
    data, proj = _dirs(tmp_path)
    (proj / "requirements.lock").write_text("pytest==9 --hash=sha256:aa\n")
    with pytest.raises(rt.RuntimeRefusal) as exc:
        rt.resolve_test_cmd(data, proj, ["python", "-m", "pytest"])
    assert "/drone setup" in str(exc.value)


@posix
def test_dispatch_refuses_and_runs_nothing(env, tmp_path):  # noqa: F811
    data, seen = env
    _real_runtime(data)
    ds.qualify(trial=False)
    proj = _proj(tmp_path)
    (proj / "requirements.lock").write_text("pytest==9 --hash=sha256:aa\n")
    out = ds.dispatch({"path": str(proj), "task": "Make add add.",
                       "test_cmd": ["python", "check_calc.py"], "protected": ["check_calc.py"]})
    assert out.startswith("Dispatch refused"), out
    assert "/runtime venv" in out
    assert not any("argv" in s for s in seen), seen
