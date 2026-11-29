"""The Tower app's source text, for tests that assert on what the code says.

``create_tower`` used to hold every route in ``tower/app.py``. Its route groups
now live in ``tower/app_*.py``; a test that asks "does the Tower's code do X"
reads them together, so it does not depend on which file a route sits in.
"""
from pathlib import Path

_TOWER = Path(__file__).resolve().parents[1] / "tower"


def read() -> str:
    """``tower/app.py`` followed by every ``tower/app_*.py``, in name order."""
    files = [_TOWER / "app.py", *sorted(_TOWER.glob("app_*.py"))]
    return "\n".join(f.read_text(encoding="utf-8") for f in files)
