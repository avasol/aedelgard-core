"""SERVER MODE — one variable gives a source-run body its own house.

A body run straight from source on a server that sets only some of its paths
falls back to the user's home (~/.mempalace/...) for everything else, so its
first boot can write into ANOTHER mind's folders on the same machine.

The installer launcher (packaging/common/body_launch.py) already derives every
path from one data dir. This module lifts that derivation into one pure
function, apply_data_root, used by BOTH doors: the installer launcher and
main.py when AEDELGARD_DATA_DIR is set.

The launcher keeps an identical copy of this layout until the next Shell cut
(touching it routes a release to the three signed lanes); until then the parity
guard in tests/test_server_mode.py is the single truth that both agree.
"""
import os
from pathlib import Path

# Ordered mapping: environment key -> subpath under the data root.
LAYOUT = {
    "AEDELGARD_CONFIG_DIR": "config",
    "AEDELGARD_MEMORY_DIR": "memory",
    "MEMPALACE_PATH": "palace",
    "MEMPALACE_PALACE_PATH": "palace",
    "PALACE_ARCHIVE_ROOT": "archive",
    "AEDELGARD_DEBUG_DIR": "debug",
    "AEDELGARD_DOTENV": ".env",
}


def apply_data_root(data_dir, environ=None) -> Path:
    """Point every path variable at ``data_dir`` and create the floors.

    ``environ`` defaults to ``os.environ``. Existing explicit choices are never
    overridden (setdefault), so a caller that already named a path keeps it.
    """
    if environ is None:
        environ = os.environ
    root = Path(data_dir).expanduser().resolve()
    for key, sub in LAYOUT.items():
        environ.setdefault(key, str(root / sub))
    for sub in ("config", "memory", "palace", "archive", "debug"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def server_data_root(environ=None):
    """Return the server data root from AEDELGARD_DATA_DIR, or None.

    Empty or missing means this is not a server-mode run.
    """
    if environ is None:
        environ = os.environ
    value = environ.get("AEDELGARD_DATA_DIR", "").strip()
    if not value:
        return None
    return Path(value).expanduser().resolve()
