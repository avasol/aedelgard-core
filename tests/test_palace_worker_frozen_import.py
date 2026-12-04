"""Regression tests for frozen --run-mcp import of palace_wakeup in palace_worker.py.

On frozen bodies (AppImage / .dmg / .msix), ``--run-mcp <mind_root> <worker>``
invokes ``runpy.run_path(worker, run_name="__main__")`` with ``mind_root`` (NOT
``mind_root/harness``) on ``sys.path[0]`` and ``__package__ == ""``.
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKER_PATH = REPO_ROOT / "harness" / "palace_worker.py"


def test_wakeup_module_works_under_frozen_run_mcp_path(monkeypatch):
    """Simulate packaging/common/shell.py --run-mcp: only mind_root on sys.path,
    __package__ == '' via runpy.run_path(..., run_name='__main__')."""
    # Build a clean sys.path that has REPO_ROOT (mind_root) but NOT harness/
    harness_dir = str((REPO_ROOT / "harness").resolve())
    clean_path = [str(REPO_ROOT)] + [
        p for p in sys.path
        if Path(p).resolve() != Path(harness_dir) and p != ""
    ]
    monkeypatch.setattr(sys, "path", clean_path)
    # Ensure bare 'palace_wakeup' is not cached in sys.modules
    monkeypatch.delitem(sys.modules, "palace_wakeup", raising=False)

    # Load palace_worker as __main__ via runpy without executing main()
    # (run_name='__palace_worker_test__' sets __package__ == '' identically
    # to run_name='__main__' without triggering `if __name__ == '__main__':`).
    ns = runpy.run_path(str(WORKER_PATH), run_name="__palace_worker_test__")
    mod = ns["_wakeup_module"]()
    assert hasattr(mod, "build_curated_l1")


def test_wakeup_module_works_as_package_import():
    """Standard package import `from harness import palace_worker` still works."""
    from harness import palace_worker
    mod = palace_worker._wakeup_module()
    assert hasattr(mod, "build_curated_l1")
