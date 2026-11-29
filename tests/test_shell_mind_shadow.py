"""The Mind must shadow the frozen harness, even after an early import.

v0.26.3 added anchor_tls() to shell.py, imported from harness BEFORE the Mind
path was inserted. The cached `harness` package then kept every later
harness.* import inside the frozen PYZ, so Mind updates never reached the
harness on Mac or Linux (Field Mac, 2026-10-02: label 1.27.28, code 1.27.27).
"""
import subprocess
import sys
import textwrap
from pathlib import Path

SHELL = Path(__file__).resolve().parents[1] / "packaging" / "common" / "shell.py"


def _tree(root: Path, who: str):
    for pkg in ("harness", "tower"):
        d = root / pkg
        d.mkdir(parents=True)
        (d / "__init__.py").write_text("")
        (d / "tls_trust.py").write_text("")
        (d / "homecoming.py").write_text(f"WHO = {who!r}\n")


def _run(tmp_path, forget: bool) -> str:
    _tree(tmp_path / "frozen", "frozen")
    _tree(tmp_path / "mind", "mind")
    code = textwrap.dedent(f"""
        import importlib.util, sys
        sys.path[:] = [p for p in sys.path if 'aedelgard-body' not in p and p not in ('', '.')]
        spec = importlib.util.spec_from_file_location("shell", {str(SHELL)!r})
        shell = importlib.util.module_from_spec(spec); spec.loader.exec_module(shell)
        sys.path.insert(0, {str(tmp_path / 'frozen')!r})
        import harness.tls_trust                      # the early import (anchor_tls)
        sys.path.insert(0, {str(tmp_path / 'mind')!r})  # the Mind path, inserted later
        if {forget!r}:
            shell._forget_frozen_packages()
        import harness.homecoming
        print(harness.homecoming.WHO)
    """)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_without_the_fix_the_frozen_harness_wins(tmp_path):
    assert _run(tmp_path, forget=False) == "frozen"   # the field bug, reproduced


def test_forgetting_frozen_packages_lets_the_mind_win(tmp_path):
    assert _run(tmp_path, forget=True) == "mind"


def test_shell_forgets_right_after_inserting_the_mind_path():
    """Static guard: shell.py imports from harness before the Mind path exists,
    so the insert must be followed by _forget_frozen_packages()."""
    src = SHELL.read_text(encoding="utf-8")
    insert = src.index("sys.path.insert(0, mind_str)")
    forget = src.index("_forget_frozen_packages()", insert)
    handoff = src.index("import body_launch", insert)
    assert insert < forget < handoff
    assert src.index("from harness") < insert  # the early import this guards against
