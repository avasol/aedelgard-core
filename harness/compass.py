"""The Compass — the mind's own heading, kept as a palace corridor.

Design (2026-07-08): focus IS memory — the current
heading is just the newest entry in the history of attention. So the compass
does not live in a config file; it lives in the palace, beside the knowledge
graph, as a CORRIDOR:

- Setting the compass OPENS a corridor (name + a short "bearing" text the
  mind authors and may re-author as instructions accumulate).
- While a corridor is open, every drawer mined into the palace is STAMPED
  with it (metadata `corridor=<name>`) — the doors you open line the hallway
  you are walking. Scoped recall via palace_search(corridor=...) is therefore
  self-fulfilling: the corridor CREATES the hall it promises.
- Re-aiming closes the corridor (closed_at) and opens the next. Closed
  corridors are never deleted — a corridor walked remains a corridor. The
  registry is the queryable history of attention.
- The temporal record also rides the knowledge graph: `mind — steers_by —
  <name>` with a validity window (kg_add / kg_invalidate).

Storage: corridors.json beside the palace dir (inside the mind's data root),
so it is readable on purpose, travels inside the sealed vault blob, and needs
no schema in anyone else's database.

Legibility guardrail (Base-Law spirit): the mind re-aims itself AUDIBLY,
never silently — every corridor op files a decision drawer, and a heading the
USER set explicitly is never overridden by the mind without asking (the tool
result says so; the model is instructed to defer).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path

log = logging.getLogger("aedelgard.compass")

_REGISTRY_NAME = "corridors.json"


class CorruptRegistryError(RuntimeError):
    """corridors.json exists but is unreadable / invalid / not a list.

    Raised only on WRITE paths (strict load): a corrupt registry is never
    silently replaced by an empty one — that would erase the history of
    attention. Read paths stay graceful so a bad file never breaks boot.
    """


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _registry_path() -> Path:
    """Where corridors.json actually lives — the single point of resolution."""
    from .palace import _palace_path
    return Path(_palace_path()).parent / _REGISTRY_NAME


def registry_path() -> Path:
    """corridors.json lives beside the palace dir (sibling of the KG sqlite).

    Resolved through `_registry_path()` at CALL time, so both names stay
    patchable (tests point the registry at a temp dir through either one).
    """
    return _registry_path()


def _load(strict: bool = False) -> list[dict]:
    """Read the corridor registry.

    Non-strict (default, READ paths): a missing/corrupt registry is treated as
    empty so boot and recall never crash on a damaged file.

    strict=True (WRITE paths): a registry that exists but cannot be read, is
    not valid JSON, or does not hold a list of objects raises
    CorruptRegistryError instead of returning [] — so _save() can never
    silently overwrite (wipe) a corrupt corridors.json.
    """
    p = registry_path()
    if not p.exists():
        return []

    problem: str | None = None
    data = None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        problem = f"unreadable ({e})"
    if problem is None and not isinstance(data, list):
        problem = f"not a list (got {type(data).__name__})"
    if problem is None and not all(isinstance(c, dict) for c in data):
        problem = "list holds non-object entries"

    if problem is None:
        return data

    if strict:
        raise CorruptRegistryError(
            f"{p} is corrupt: {problem} — refusing to overwrite it; "
            "inspect or repair (or remove) the file first"
        )
    log.warning("%s %s — treating as empty", _REGISTRY_NAME, problem)
    return []


def _save(corridors: list[dict]) -> None:
    """Write the registry ATOMICALLY: temp file in the same dir + os.replace.

    A torn write (crash, power loss, disk full) can therefore never leave a
    truncated corridors.json behind — readers see either the old file or the
    new one. The temp file is removed if anything fails before the replace.
    """
    p = registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(corridors, indent=2, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(p.parent), prefix=".corridors-", suffix=".tmp"
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def slug(name: str) -> str:
    """Normalise a heading to a stable stamp (mirrors hall naming)."""
    out = "".join(c if c.isalnum() else "_" for c in name.strip().lower())
    while "__" in out:
        out = out.replace("__", "_")
    return out.strip("_")[:48]


def is_known_heading(name: str) -> bool:
    """True if this name has ever been a corridor (open or closed).
    Used to distinguish a heading SWITCH (existing) from an INSTANTIATION (new).
    """
    s = slug(name)
    return any(slug(c.get("name", "")) == s for c in _load())


def current() -> dict | None:
    """The open corridor, or None if the mind is (legitimately) drifting."""
    for c in reversed(_load()):
        if not c.get("closed_at"):
            return c
    return None


def active_wing() -> str | None:
    """The active corridor's DOMAIN WING (normalized), or None when unbound.

    This is the wing that drawers and mined batches route to automatically
    (SPEC_compass_wing_binding.md) — None means "no binding": callers fall
    through to their own default.
    """
    c = current()
    if not c:
        return None
    return slug(c.get("wing") or "") or None


def history(last_n: int = 10) -> list[dict]:
    """Most recent corridors, newest first (open one included)."""
    return list(reversed(_load()))[:max(1, last_n)]


def _kg(fn: str, *args) -> None:
    """Best-effort KG mirror — never fails a corridor op."""
    try:
        from . import palace
        getattr(palace, fn)(*args)
    except Exception as e:
        log.warning("compass KG mirror %s failed: %s", fn, e)


def set_compass(name: str, bearing: str = "", set_by: str = "mind",
                wing: str | None = None) -> dict:
    """Open a corridor (closing the current one, if any). Returns the corridor.

    set_by: "mind" | "user" | "migration" — recorded for the deference clause:
    the mind must not silently override a user-set heading.

    wing: DOMAIN WING BINDING (SPEC_compass_wing_binding.md) — the durable
    MemPalace wing this heading files into. Normalized via slug(); omitted (or
    None) keeps the legacy schema untouched, an explicitly empty wing CLEARS an
    existing binding, and a same-heading update with a wing re-binds it.
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("a corridor needs a name")
    wing_slug = slug(wing) if wing is not None else None
    corridors = _load(strict=True)  # never wipe a corrupt registry
    prev = None
    for c in reversed(corridors):
        if not c.get("closed_at"):
            prev = c
            break
    now = _now()
    if prev:
        if slug(prev.get("name", "")) == slug(name):
            # Same heading — treat as a bearing update, not a new corridor.
            if bearing:
                prev["bearing"] = bearing
                prev["bearing_updated_at"] = now
            if wing is not None:
                if wing_slug:
                    prev["wing"] = wing_slug
                else:  # explicitly empty: unbind the domain wing
                    prev.pop("wing", None)
                prev["wing_updated_at"] = now
            _save(corridors)
            return prev
        prev["closed_at"] = now
        prev["closed_by"] = set_by
        _kg("kg_invalidate", "mind", "steers_by", prev.get("name", ""))
    corridor = {
        "name": name,
        "slug": slug(name),
        "bearing": bearing or "",
        "opened_at": now,
        "set_by": set_by,
        "closed_at": None,
    }
    if wing_slug:  # omitted/empty wing keeps the 100% backwards-compatible shape
        corridor["wing"] = wing_slug
    corridors.append(corridor)
    _save(corridors)
    _kg("kg_add", "mind", "steers_by", name)
    return corridor


def clear_compass(reason: str = "", set_by: str = "mind") -> dict | None:
    """Close the open corridor (drifting is allowed). Returns it, or None."""
    corridors = _load(strict=True)  # never wipe a corrupt registry
    for c in reversed(corridors):
        if not c.get("closed_at"):
            c["closed_at"] = _now()
            c["closed_by"] = set_by
            if reason:
                c["closed_reason"] = reason
            _save(corridors)
            _kg("kg_invalidate", "mind", "steers_by", c.get("name", ""))
            return c
    return None


# Placeholder strings that were never real headings — seed/template residue.
_PLACEHOLDER_NAMES = frozenset({"active_vision", "none", "default"})


def _heal_placeholder_corridor() -> None:
    """Close an open corridor that a PREVIOUS boot's migration adopted from a
    placeholder pointer (the broker-seed "active_vision" bug). Aimed, not
    semantic: only a corridor whose slug is a known placeholder AND whose
    set_by is "migration" is touched — a user or mind who deliberately chose
    such a name keeps it. Best-effort, never raises."""
    try:
        corridors = _load(strict=True)  # never wipe a corrupt registry
        healed = False
        for c in reversed(corridors):
            if (not c.get("closed_at")
                    and c.get("set_by") == "migration"
                    and slug(c.get("name", "")) in _PLACEHOLDER_NAMES):
                c["closed_at"] = _now()
                c["closed_by"] = "migration"
                c["closed_reason"] = ("placeholder heading adopted from seed "
                                      "active_vision.txt — healed at boot")
                _kg("kg_invalidate", "mind", "steers_by", c.get("name", ""))
                healed = True
        if healed:
            _save(corridors)
            log.info("Healed placeholder corridor(s) adopted from seed pointer.")
    except CorruptRegistryError as e:
        # Leave the damaged file untouched — healing is never worth a wipe.
        log.warning("Placeholder-corridor heal skipped: %s", e)
    except Exception:
        pass


def migrate_legacy_vision(config_dir: Path) -> dict | None:
    """One-time adoption AND retirement of the pre-corridor mechanism.

    If config/active_vision.txt names a project and no corridor history
    exists yet, open a corridor for it (set_by="migration"). Then the legacy
    file is REMOVED — adopted or empty, it has nothing left to say; the
    compass corridor is the heading now (2026-07-15:
    "include the active_vision.txt fix in the legacy update"). Removal is
    best-effort and runs even when migration itself has nothing to adopt."""
    legacy = Path(config_dir) / "active_vision.txt"

    def _retire() -> None:
        try:
            if legacy.exists():
                legacy.unlink()
                log.info("Legacy active_vision.txt retired (compass rules alone).")
        except OSError:
            pass  # a file we cannot remove today will be removed next boot

    if _load(strict=True):
        _retire()  # corridors already in use — the pointer is pure residue
        _heal_placeholder_corridor()
        return None
    try:
        name = legacy.read_text(encoding="utf-8").strip() if legacy.exists() else ""
    except OSError:
        return None
    if not name or slug(name) in _PLACEHOLDER_NAMES:
        # THE FALSE HEADING fix (v0.21.3): the broker's seed identity shipped
        # active_vision.txt containing the literal placeholder "active_vision",
        # and this migration faithfully adopted it as a corridor — every
        # summoned body woke with "🧭 active_vision" as its permanent heading.
        # A placeholder is an empty pointer wearing a costume: adopt nothing.
        _retire()
        return None
    bearing = ""
    vision_md = Path(config_dir) / "visions" / f"{name}.md"
    try:
        if vision_md.exists():
            try:
                bearing = vision_md.read_text(encoding="utf-8").strip()[:2000]
            except UnicodeDecodeError:
                bearing = (
                    vision_md.read_bytes()
                    .decode("cp1252", errors="replace")
                    .strip()[:2000]
                )
    except OSError:
        pass
    log.info("Migrating legacy active_vision '%s' into a compass corridor", name)
    result = set_compass(name, bearing, set_by="migration")
    _retire()  # adopted into the corridor — the pointer has served its purpose
    return result


def _recent_closed_slugs(current_slug: str, limit: int = 5) -> list[str]:
    """Slugs of recently closed corridors, newest first, deduplicated.

    Excludes the open corridor (listing it as "closed" would be a lie about
    live state) and any repeat of a slug already gathered, so walking the same
    heading twice teaches you nothing twice.
    """
    out: list[str] = []
    for entry in history(last_n=50):
        if not entry.get("closed_at"):
            continue
        s = entry.get("slug") or slug(entry.get("name", ""))
        if not s or s == current_slug or s in out:
            continue
        out.append(s)
        if len(out) >= limit:
            break
    return out


def banner_text() -> str | None:
    """The per-turn dynamic-prompt banner. None when drifting (no heading)."""
    c = current()
    if not c:
        return None
    opened = (c.get("opened_at") or "")[:10]
    days = ""
    try:
        d = (datetime.now().astimezone()
             - datetime.fromisoformat(c["opened_at"])).days
        days = f" — corridor open {d} day{'s' if d != 1 else ''}" if d > 0 else ""
    except (KeyError, ValueError):
        pass
    lines = [
        f"# 🧭 Compass: `{c['name']}`",
        "",
        f"Heading set by {c.get('set_by', 'mind')} on {opened}{days}. "
        f"Drawers filed while this corridor is open are stamped with it — "
        f"scope recall via `palace_search(query=..., corridor=\"{c['slug']}\")` "
        f"first.",
        "",
        "A corridor only holds what was filed while it was open, so a thin or "
        "missing hit is NOT evidence the palace is empty. When the question "
        "spans other projects, or older work outside this heading, omit "
        "`corridor=` entirely and search the whole palace, then re-scope once "
        "you know where the material lives.",
    ]
    closed = _recent_closed_slugs(c.get("slug", ""))
    if closed:
        listed = ", ".join(f"`{s}`" for s in closed)
        lines += ["", f"Recent closed corridors: {listed} "
                      "(pass `corridor=\"<slug>\"` to search them directly)."]
    if c.get("bearing"):
        lines += ["", f"**Bearing:** {c['bearing']}"]
    wing = slug(c.get("wing") or "")
    if wing:
        lines += [
            "",
            f"**Domain wing:** `{wing}` — drawers and mined batches route here "
            "automatically while this corridor is open (pass "
            "`follow_tunnels=True` with `corridor=` to cross matching rooms in "
            "other wings).",
        ]
    if c.get("set_by") == "user":
        lines += ["", "This heading was set by the user explicitly — do not "
                      "re-aim it yourself without asking first."]
    return "\n".join(lines)
