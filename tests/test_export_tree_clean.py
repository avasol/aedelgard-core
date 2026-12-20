"""The tree bound for the public export must pass the exporter's own audit.

scripts/export_public.py audits only at export time, after a private name or
path has already been merged and tagged. This runs that same exporter (same
file selection, same rules, not a copy of them) against this checkout on every
pull request, so a leak fails the pull request with its file and line instead.

Fixing a finding: use a neutral placeholder (``/home/alice``, ``C:\\Users\\user``,
``/srv/data``), never a real machine's path.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "export_public.py"


def test_public_export_of_this_tree_is_clean(tmp_path: Path):
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--src", str(ROOT), "--dest", str(tmp_path / "export")],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    findings = [line.strip() for line in r.stderr.splitlines() if line.strip().startswith("x ")]
    assert r.returncode == 0, (
        "the public export audit found a private name, path, secret or email "
        "in a file that ships:\n" + ("\n".join(findings) or r.stderr)
    )
