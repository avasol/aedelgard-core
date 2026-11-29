"""Aedelsten — Aedelgard's model routing service (formerly Palantír).

The single resolver for the service URL and the catalogue cache file name.
Stdlib only: os, pathlib.
"""
import os
from pathlib import Path

NAME = "Aedelsten"
DEFAULT_URL = "https://api.aedelgard.com/v1"


def base_url() -> str:
    """Resolve the Aedelsten base URL at call time.

    ``AEDELSTEN_URL`` wins if set and non-empty, else the legacy
    ``PALANTIR_URL`` if set and non-empty, else ``DEFAULT_URL``.
    Trailing ``/`` is stripped.
    """
    url = os.environ.get("AEDELSTEN_URL") or os.environ.get("PALANTIR_URL") or DEFAULT_URL
    return url.rstrip("/")


def catalogue_cache_path(dotenv_dir: Path) -> Path:
    """Return ``dotenv_dir/"aedelsten-catalogue.json"``.

    If the new file is absent and the legacy ``palantir-catalogue.json``
    exists, the legacy file is renamed to the new name first (one-time
    migration). Never raises — on any OSError the new path is still returned.
    """
    new = Path(dotenv_dir) / "aedelsten-catalogue.json"
    old = Path(dotenv_dir) / "palantir-catalogue.json"
    if not new.exists() and old.exists():
        try:
            old.rename(new)
        except OSError:
            pass
    return new
