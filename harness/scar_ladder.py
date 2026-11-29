"""THE LADDER, as data (docs/SPEC_palace_convoy.md §11).

The scar doctrine escalates a repeat wound up five rungs: an incident is filed
as a correction drawer, the Rule of Three raises a pattern notice, the mind
promotes a standing instruction (a SCAR), a graft drafts the companion skill,
and a lesson that keeps recurring graduates into a code guard.

``build`` is pure: it reshapes only what the body already keeps. Two of the five
rungs are recorded nowhere — a notice is a whisper in one tool result, a guard
is a line in a release — so they come back with ``count`` None and ``recorded``
False rather than an invented zero. ``blessed`` reads the skills folder for the
provenance line graft writes and never writes anything itself.
"""
from __future__ import annotations

from pathlib import Path

__all__ = ["RUNGS", "build", "blessed"]

# The ladder, low rung to high rung.
RUNGS = (
    ("correction", "Correction"),
    ("notice", "Pattern notice"),
    ("instruction", "Standing instruction"),
    ("skill", "Skill"),
    ("guard", "Code guard"),
)

_DRAFT_PREFIX = "DRAFT_"


def _skill_index(drafts, skills) -> dict[str, dict]:
    """scar_id -> {slug, state}. A blessed skill outranks a draft."""
    index: dict[str, dict] = {}
    for d in drafts or ():
        sid, slug = (d.get("scar_id") or ""), (d.get("slug") or "")
        if sid and slug and sid not in index:
            index[sid] = {"slug": slug, "state": "draft"}
    for s in skills or ():
        sid, slug = (s.get("scar_id") or ""), (s.get("slug") or "")
        if sid and slug and index.get(sid, {}).get("state") != "blessed":
            index[sid] = {"slug": slug, "state": "blessed"}
    return index


def _orphans(entries, known, state: str) -> list[dict]:
    """Drafts or skills whose scar is gone — the reason no longer stands."""
    out = []
    for e in entries or ():
        slug = e.get("slug") or ""
        if not slug:
            continue
        sid = e.get("scar_id") or ""
        if sid in known:
            continue
        out.append({"slug": slug, "scar_id": sid, "state": state})
    return out


def build(scars, drafts, skills, corrections=None, max_scars=12) -> dict:
    """The ladder as data: five rungs, each scar on the highest it has reached,
    the skills whose scar was retired, and the cap that keeps scarcity honest."""
    scars = [dict(s) for s in (scars or ())]
    index = _skill_index(drafts, skills)
    known = {s.get("id") for s in scars}

    standing = []
    for s in scars:
        skill = index.get(s.get("id"))
        s["rung"] = "skill" if skill else "instruction"
        s["skill"] = dict(skill) if skill else None
        standing.append(s)

    counts = {
        "correction": (corrections, corrections is not None),
        "notice": (None, False),      # no record kept: never claim a count
        "instruction": (len(scars), True),
        "skill": (sum(1 for s in scars if s.get("id") in index), True),
        "guard": (None, False),       # graduated into a release: invisible here
    }
    rungs = [{"key": key, "label": label,
              "count": counts[key][0], "recorded": counts[key][1]}
             for key, label in RUNGS]

    return {
        "rungs": rungs,
        "scars": standing,
        "orphans": (_orphans(drafts, known, "draft")
                    + _orphans(skills, known, "blessed")),
        "cap": {"used": len(scars), "max": max_scars},
    }


def blessed(skills_dir=None) -> list[dict]:
    """[{slug, scar_id}] for every blessed skill that carries graft provenance.

    A DRAFT_ file is a skill still awaiting a human eye, and a file with no
    provenance line is not grafted at all: neither counts as blessed. A missing
    folder reads as empty — a body that never grafted has no blessed skills.
    """
    from . import graft

    directory = Path(skills_dir) if skills_dir is not None else graft._skills_dir()
    try:
        files = sorted(directory.glob("*.md"))
    except OSError:
        return []
    out = []
    for path in files:
        if path.name.startswith(_DRAFT_PREFIX):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = graft._PROV_RE.search(text)
        if m:
            out.append({"slug": path.stem, "scar_id": m.group("scar")})
    return out
