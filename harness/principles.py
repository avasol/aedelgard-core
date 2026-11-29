"""THE SCHOOLS (v0.21.5) — modular, switchable principle modules.

Design (2026-07-16: "I'd like the Karpathy principles to be
modular and perhaps switchable to Other principles"): behavioral guideline
sets — coding schools, counsel styles — are MODULES, not monoliths. Each
lives as a .md in ``config/principles/``; ``config/principles.json`` names
which are enabled; only enabled modules are woven into the stable prompt.
Swap the Karpathy-derived caution school for test-first TDD, run both, or
drop in your own.

The boundary this deliberately keeps: schools of PRACTICE are switchable;
the Essence (what kind of being the mind is) is not. Principles shape how
work is done — never who is doing it.

Back-compatibility: a legacy root ``config/CODING_PRINCIPLES.md`` is
migrated at boot into ``principles/coding-karpathy.md`` (+ manifest); if
migration hasn't run, the weaver's double-guard prevents the same content
appearing twice. Never raises anywhere — a mind with unreadable principles
still boots.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path

log = logging.getLogger("aedelgard.principles")

MODULES_DIR = "principles"
MANIFEST_NAME = "principles.json"
LEGACY_ROOT_FILE = "CODING_PRINCIPLES.md"
LEGACY_MODULE_NAME = "coding-karpathy"

# THE TWO SHELVES (v0.21.7): schools are evidence-graded. A machine-readable
# stamp names the shelf; an ## Evidence section carries the WHY for humans
# and the catalog. Both are stripped from the mind's working prompt — the
# discipline is for the mind, the evidence is for the shelf.
_META_RE = re.compile(r"<!--\s*aedelgard-school:(.*?)-->", re.S)
_META_KV_RE = re.compile(r'(\w+)=(?:"([^"]*)"|(\S+))')
DEFAULT_META = {"shelf": "experimental", "grade": "", "provenance": ""}


def _read_utf8(path: str | Path) -> str:
    """Read markdown as UTF-8, healing Windows-1252 bytes when needed.

    A single 0x97 em-dash from a Windows editor must never raise; decode the
    raw bytes as cp1252 (falling back to replacement) so the content survives.
    """
    p = Path(path)
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raw = p.read_bytes()
        try:
            return raw.decode("cp1252")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")


def module_meta(path: str | Path) -> dict:
    """Parse the school's shelf stamp. Missing/defective stamp = the honest
    default: experimental, ungraded — a school is unproven until it says
    otherwise. Never raises."""
    meta = dict(DEFAULT_META)
    try:
        m = _META_RE.search(_read_utf8(path))
        if m:
            for k, v_q, v_b in _META_KV_RE.findall(m.group(1)):
                if k in meta:
                    meta[k] = v_q or v_b
        if meta["shelf"] not in ("evidenced", "experimental"):
            meta["shelf"] = "experimental"
    except Exception:
        pass
    return meta


def strip_evidence(text: str) -> str:
    """Remove the shelf stamp and the ## Evidence section from module text —
    the working prompt carries discipline, never its own bibliography."""
    text = _META_RE.sub("", text)
    lines, out, skipping = text.splitlines(), [], False
    for ln in lines:
        if re.match(r"^##\s+Evidence\b", ln):
            skipping = True
            continue
        if skipping and re.match(r"^##\s+\S", ln):
            skipping = False
        if not skipping:
            out.append(ln)
    return "\n".join(out).strip()


def migrate(config_dir: str | Path) -> bool:
    """Move a legacy root CODING_PRINCIPLES.md into the modular layout.

    Runs at every boot (idempotent). Only acts when the user has the legacy
    root file AND no module of its name yet — their edits travel into the
    module verbatim (the user owns their config; we relocate, never rewrite).
    Returns True if a migration happened.
    """
    try:
        cfg = Path(config_dir)
        legacy = cfg / LEGACY_ROOT_FILE
        if not legacy.is_file():
            return False
        mod_dir = cfg / MODULES_DIR
        target = mod_dir / f"{LEGACY_MODULE_NAME}.md"
        if target.exists():
            # Module already present (seeded by an update) — the root file is
            # the user's own copy; keep THEIRS as the module, ours is default.
            legacy_text = _read_utf8(legacy)
            seeded_text = _read_utf8(target)
            if legacy_text.strip() and legacy_text != seeded_text:
                target.write_text(legacy_text, encoding="utf-8")
                log.info("Principles migrate: user-edited legacy %s adopted as %s",
                         LEGACY_ROOT_FILE, target.name)
            legacy.unlink()
        else:
            mod_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(legacy), str(target))
            log.info("Principles migrate: %s -> %s", LEGACY_ROOT_FILE, target)
        manifest = cfg / MANIFEST_NAME
        if not manifest.exists():
            manifest.write_text(json.dumps(
                {"enabled": [LEGACY_MODULE_NAME]}, indent=2), encoding="utf-8")
        return True
    except Exception as e:
        log.warning("Principles migration failed (%s) — continuing.", e)
        return False


def enabled_modules(config_dir: str | Path) -> list[Path]:
    """Return the enabled principle module files, sorted by name.

    Manifest missing → ALL modules in the folder are enabled (zero-config).
    Manifest present → only the named ones, in folder-sorted order.
    Never raises; on any defect, falls back to all-present.
    """
    cfg = Path(config_dir)
    mod_dir = cfg / MODULES_DIR
    if not mod_dir.is_dir():
        return []
    modules = sorted(p for p in mod_dir.glob("*.md") if p.is_file())
    manifest = cfg / MANIFEST_NAME
    if not manifest.is_file():
        return modules
    try:
        names = json.loads(manifest.read_text(encoding="utf-8")).get("enabled")
        if not isinstance(names, list):
            return modules
        wanted = {str(n).removesuffix(".md") for n in names}
        return [p for p in modules if p.stem in wanted]
    except Exception as e:
        log.warning("Principles manifest unreadable (%s) — enabling all.", e)
        return modules


def weave(config_dir: str | Path) -> str:
    """Render the enabled modules as markdown sections for the stable block."""
    parts = []
    for mod in enabled_modules(config_dir):
        try:
            content = strip_evidence(_read_utf8(mod))
        except Exception:
            continue
        if content:
            parts.append(f"## principles/{mod.name}\n\n{content}")
    return "\n\n".join(parts)
