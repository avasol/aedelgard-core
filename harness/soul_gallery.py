"""THE SOUL GALLERY — ready-made souls to choose from, and the souls set aside.

Stock souls ship in config/soul_templates/ (index.json names them; the Seed is
the shipped config/SOUL.md itself). Choosing one writes it to the body's
SOUL.md. A soul that is neither stock nor already archived is first copied to
<data>/soul_archive/SOUL-<yyyymmdd>-<hhmmss>.md, so a choice never loses a
grown soul and any archived soul can be chosen back.

Turning the soul off altogether is not done here: that is the soul layer in
the Prompt Studio.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

ARCHIVE_DIR = "soul_archive"
_ARCHIVE_NAME = re.compile(r"SOUL-\d{8}-\d{6}(-\d+)?\.md")


def templates_dir(data_root: Path | None = None) -> Path:
    """A Route A Mind update first, then the frozen bundle or the repo."""
    if data_root is not None:
        updated = Path(data_root) / "mind" / "config" / "soul_templates"
        if (updated / "index.json").is_file():
            return updated
    meipass = getattr(sys, "_MEIPASS", None)
    root = Path(meipass) if meipass else Path(__file__).resolve().parents[1]
    return root / "config" / "soul_templates"


def _read(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def list_templates(data_root: Path | None = None) -> list[dict]:
    """The stock souls, in index order, each with its full text."""
    base = templates_dir(data_root)
    try:
        index = json.loads((base / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for e in index:
        path = (base / e["file"]).resolve()
        if base.parent.resolve() not in path.parents:
            continue
        text = _read(path)
        if text is not None:
            out.append({"id": e["id"], "title": e["title"], "tagline": e["tagline"],
                        "chars": len(text), "content": text})
    return out


def list_archive(data_root: Path) -> list[dict]:
    """The souls this body set aside, newest first."""
    d = Path(data_root) / ARCHIVE_DIR
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("SOUL-*.md"), reverse=True):
        text = _read(p) if _ARCHIVE_NAME.fullmatch(p.name) else None
        if text is not None:
            saved = datetime.strptime(p.name[5:20], "%Y%m%d-%H%M%S").isoformat(timespec="minutes")
            out.append({"name": p.name, "saved": saved, "chars": len(text), "content": text})
    return out


def gallery(config_dir: Path, data_root: Path) -> dict:
    current = _read(Path(config_dir) / "SOUL.md") or ""
    stock, archive = list_templates(data_root), list_archive(data_root)
    return {
        "current": {
            "content": current, "chars": len(current),
            "template": next((t["id"] for t in stock if t["content"] == current), None),
            "archive": next((a["name"] for a in archive if a["content"] == current), None),
        },
        "templates": stock,
        "archive": archive,
    }


def _archive_current(current: str, data_root: Path) -> str | None:
    d = Path(data_root) / ARCHIVE_DIR
    d.mkdir(parents=True, exist_ok=True)
    stem = "SOUL-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    name, n = stem + ".md", 1
    while (d / name).exists():
        name, n = f"{stem}-{n}.md", n + 1
    (d / name).write_text(current, encoding="utf-8")
    return name


def choose(config_dir: Path, data_root: Path, *, template: str | None = None,
           archive: str | None = None) -> dict:
    """Make the chosen soul the body's SOUL.md. LookupError if it is unknown."""
    g = gallery(config_dir, data_root)
    if template is not None:
        pick = next((t for t in g["templates"] if t["id"] == template), None)
    else:
        pick = next((a for a in g["archive"] if a["name"] == archive), None)
    if pick is None:
        raise LookupError(template or archive)
    cur = g["current"]
    archived = None
    if cur["content"].strip() and cur["template"] is None and cur["archive"] is None:
        archived = _archive_current(cur["content"], data_root)
    target = Path(config_dir) / "SOUL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(pick["content"], encoding="utf-8")
    return {**gallery(config_dir, data_root), "archived": archived}
