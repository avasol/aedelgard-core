"""THE PALACE STAYS HOME (2026-10-15) — no test may open a live palace.

Field wound: Mind 1.27.98's release gate ran 21 minutes instead of ~4, and
py-spy showed the gate's pytest holding the LIVE palace open
(<data>/palace/chroma.sqlite3 + HNSW files). Cause: a pytest started from a
body's own shell inherits MEMPALACE_PATH / MEMPALACE_PALACE_PATH /
PALACE_ARCHIVE_ROOT, which the 2026-10-14 conftest strip (AEDELGARD_/AGENT_/
TOWER_ prefixes) did not cover. Merely stripping is not enough either: unset,
the palace falls back to ~/.mempalace (another real mind on a server). So the
suite pins every palace path into a temp dir.
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PALACE_VARS = ("MEMPALACE_PATH", "MEMPALACE_PALACE_PATH", "PALACE_ARCHIVE_ROOT")


def _under_tmp(p: str) -> bool:
    tmp = Path(tempfile.gettempdir()).resolve()
    return Path(p).expanduser().resolve().is_relative_to(tmp)


@pytest.mark.parametrize("name", PALACE_VARS)
def test_palace_vars_point_into_tmp(name):
    val = os.environ.get(name)
    assert val, f"{name} must be pinned by conftest, else the palace falls back to ~/.mempalace"
    assert _under_tmp(val), f"{name}={val} is outside tmp: a test could open a live palace"


def test_harness_palace_paths_resolve_into_tmp():
    from harness import palace
    assert _under_tmp(palace._palace_path())
    assert _under_tmp(str(palace._archive_root()))
    kg = palace._kg_path()
    assert kg and _under_tmp(str(kg)), f"KG path {kg} must sit beside the tmp palace"


def test_every_data_layout_key_is_isolated():
    """The layout map is the single truth of what a body exports; none of it
    may reach a test carrying a real path."""
    from harness.data_layout import LAYOUT
    for key in LAYOUT:
        val = os.environ.get(key)
        assert val is None or _under_tmp(val), f"{key}={val} leaked a real path"
