"""EDGE skins — load the vendored widget's build.py (SPEC_edge.md §5.3).

The widget under ``tower/edge_widget/`` is a verbatim copy of the open
xeneon-edge-companion widget. Its ``build.py`` owns the skin rules; we import it
once (never modifying it) and reuse ``load_skin``/``SkinError``/``build`` so a
skin extension is validated by exactly the same code the widget ships.
"""
import importlib.util
import json
import tempfile
from pathlib import Path

WIDGET_DIR = Path(__file__).resolve().parents[1] / "tower" / "edge_widget"

_build = None


def load_build():
    """Import ``tower/edge_widget/build.py`` once and return the module."""
    global _build
    if _build is None:
        path = WIDGET_DIR / "build.py"
        spec = importlib.util.spec_from_file_location("aedelgard_edge_build", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _build = module
    return _build


# ── the skins on offer ───────────────────────────────────────────────────

def builtin_skins() -> list:
    """The skins that ship inside the body, ``aedelgard`` first."""
    skins_dir = WIDGET_DIR / "skins"
    entries = []
    try:
        folders = sorted(p for p in skins_dir.iterdir() if p.is_dir())
    except OSError:
        return []
    for folder in folders:
        try:
            skin = load_build().load_skin(folder)
        except Exception:
            continue
        entries.append({
            "id": "builtin:" + skin["id"],
            "skin_id": skin["id"],
            "name": skin["name"],
            "version": skin["version"],
            "source": "builtin",
            "dir": Path(folder),
        })
    entries.sort(key=lambda e: (e["skin_id"] != "aedelgard", e["skin_id"]))
    return entries


def extension_skins(data_root) -> list:
    """The enabled, valid skin extensions under ``data_root``."""
    if data_root is None:
        return []
    from harness import extensions
    entries = []
    for rec in extensions.discover(data_root):
        if rec.get("kind") != "skin" or rec.get("state") != "enabled":
            continue
        info = rec.get("skin")
        if not info:
            continue
        rel = (rec.get("contributes") or {}).get("skin")
        if not isinstance(rel, str) or not rel:
            continue
        try:
            d = (extensions.extensions_dir(data_root) / rec["name"] / rel).resolve()
        except Exception:
            continue
        entries.append({
            "id": "ext:" + rec["name"],
            "skin_id": info.get("id"),
            "name": info.get("name"),
            "version": info.get("version"),
            "source": "extension",
            "dir": d,
        })
    return entries


def list_skins(data_root) -> list:
    """Every skin on offer: the shipped ones, then the extensions."""
    return builtin_skins() + extension_skins(data_root)


def public(entry) -> dict:
    """An entry without its ``dir`` — JSON-safe."""
    return {k: v for k, v in entry.items() if k != "dir"}


def find(data_root, sid):
    """The entry whose id is ``sid``, or None."""
    if not isinstance(sid, str):
        return None
    for entry in list_skins(data_root):
        if entry["id"] == sid:
            return entry
    return None


# ── the owner's choice ───────────────────────────────────────────────────

def _choice_path(data_root) -> Path:
    return Path(data_root) / "edge" / "settings.json"


def get_choice(data_root, fallback=None):
    """The remembered skin id, or the fallback / the shipped default."""
    stored = fallback
    if data_root is not None:
        try:
            stored = json.loads(_choice_path(data_root).read_text(encoding="utf-8")).get("skin")
        except Exception:
            stored = fallback
    if find(data_root, stored) is not None:
        return stored
    return "builtin:aedelgard"


def set_choice(data_root, sid):
    """Remember ``sid`` as the chosen skin."""
    if find(data_root, sid) is None:
        raise ValueError("unknown skin")
    if data_root is not None:
        path = _choice_path(data_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"skin": sid}), encoding="utf-8")


# ── building and saving the package ──────────────────────────────────────

def build_widget(entry):
    """Build ``entry``'s skin into a temp dir; return (filename, bytes)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(load_build().build(entry["dir"], tmpdir))
        return path.name, path.read_bytes()


def downloads_dir() -> Path:
    """The owner's Downloads folder, or their home when it is absent."""
    home = Path.home()
    downloads = home / "Downloads"
    return downloads if downloads.is_dir() else home
