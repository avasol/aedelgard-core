"""Scars on the palace map — where each scar was earned, and its crossings.

Read-only shapes for the palace viewer's scar plug-in (tower/static/palace-scars.js,
served by GET /api/palace/scars):

  place      the drawer that names the scar (its id, e.g. "S004") first on or
             after the day it was promoted: as a rule the decision drawer the
             mind files after `python -m harness.scars promote`. A scar no drawer
             names falls back to the last drawer filed on its promotion day,
             under its corridor when that corridor filed anything that day.
  evidence   the drawers that name the scar, oldest first: the "why".
  crossings  every time the scar's machine predicate fired afterwards
             (adjudicator trail rows kind=scar_predicate, read through
             harness.scars.predicate_fires_since), grouped by day and by the
             compass corridor that was open at the time. Each crossing is pinned
             to the last drawer filed that day, at or before the first fire:
             what the mind was doing when it reached the hazard again.

What is NOT here, because nothing records it: a predicate that ran and PASSED
leaves no row (harness/adjudicator.py writes only failures), and a prose-only
scar has no machine signal at all. So a crossing is always a fire.

Everything only READS, through harness.palace_map's read-only connection (which
holds palace_io.LOCK for its duration). The queries are bounded and indexed.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import palace_map as pm

MAX_GROUPS_PER_SCAR = 30   # most recent crossing days drawn per scar
EVIDENCE = 6               # drawers that name a scar, shown as its "why"
_ANCHOR_SQL = (
    "SELECT e.embedding_id FROM embedding_metadata fd"
    " JOIN embeddings e ON e.id = fd.id"
    " JOIN segments s ON s.id = e.segment_id JOIN collections c ON c.id = s.collection"
    "{corridor}"
    " WHERE fd.key = 'filed_at' AND fd.string_value >= ? AND fd.string_value <= ?"
    " AND c.name = ?"
    " AND e.embedding_id NOT LIKE '\\_reg\\_%' ESCAPE '\\'"
    " AND e.embedding_id NOT LIKE 'sentinel\\_%' ESCAPE '\\'"
    " ORDER BY fd.string_value DESC LIMIT 1")
_IN_CORRIDOR = (" JOIN embedding_metadata co ON co.id = e.id AND co.key = 'corridor'"
                " AND co.string_value = ?")


def _local(ts: str) -> datetime | None:
    """A trail timestamp as this machine's naive local time (how filed_at is kept)."""
    try:
        at = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return at.astimezone().replace(tzinfo=None) if at.tzinfo else at


def corridor_at(registry: list[dict], ts: str) -> str:
    """The compass corridor open at `ts`, or '' when the mind was drifting."""
    try:
        at = datetime.fromisoformat(str(ts))
    except ValueError:
        return ""
    for c in registry:
        try:
            opened = datetime.fromisoformat(str(c.get("opened_at")))
            closed = datetime.fromisoformat(str(c["closed_at"])) if c.get("closed_at") else None
            if opened <= at and (closed is None or at < closed):
                return str(c.get("name") or "")
        except (ValueError, TypeError):   # a malformed or naive/aware-mixed entry
            continue
    return ""


def _anchor(db, floor: str, until: str, corridor: str) -> str | None:
    """The last drawer filed between floor and until, under `corridor` when it
    filed anything then, else under any heading."""
    if corridor:
        row = db.execute(_ANCHOR_SQL.format(corridor=_IN_CORRIDOR),
                         (corridor, floor, until, pm.COLLECTION)).fetchone()
        if row:
            return row[0]
    row = db.execute(_ANCHOR_SQL.format(corridor=""), (floor, until, pm.COLLECTION)).fetchone()
    return row[0] if row else None


def _group(fires: list[dict], registry: list[dict]) -> dict[str, list[dict]]:
    """Fires per scar, one crossing per (local day, corridor), oldest first."""
    per: dict[str, dict[tuple, dict]] = {}
    for f in fires:
        local = _local(f["ts"])
        if local is None:
            continue
        corridor = corridor_at(registry, f["ts"])
        key = (local.date().isoformat(), corridor)
        g = per.setdefault(f["scar_id"], {}).setdefault(key, {
            "day": key[0], "corridor": corridor, "first": f["ts"], "last": f["ts"],
            "at": local.isoformat(timespec="seconds"), "fires": 0, "denied": 0,
            "would_deny": 0, "name": "", "reason": "", "command": "", "place": None})
        g["fires"] += 1
        g["denied"] += 1 if f["denied"] else 0
        g["would_deny"] += 1 if f["would_deny"] else 0
        g["last"] = f["ts"]
        g.update(name=f["name"] or g["name"], reason=f["reason"] or g["reason"],
                 command=f["command"] or g["command"])
    return {sid: sorted(groups.values(), key=lambda g: g["first"])[-MAX_GROUPS_PER_SCAR:]
            for sid, groups in per.items()}


def _origin(scar: dict, naming: list[dict]) -> tuple[str | None, str]:
    """The id of the drawer that marks where the scar was earned, and how it was found."""
    promoted = scar.get("date") or ""
    dated = sorted((d for d in naming if d.get("date")), key=lambda d: (d["date"], d["id"]))
    after = [d for d in dated if d["date"] >= promoted]
    if after or dated:
        return (after or dated)[0]["id"], "names_it"
    return None, ""


def build(palace_path: str, scars: list[dict], fires: list[dict],
          registry: list[dict]) -> dict:
    """Every scar with its place, evidence and crossings. Pure read; a palace that
    cannot be read yields scars without places rather than an error."""
    standing = {s["id"]: s for s in scars}
    crossings = _group(fires, registry)
    ids = list(standing) + sorted(set(crossings) - set(standing))
    db_path = pm._chroma_db(palace_path)
    out = {"scars": [], "fires_total": len(fires), "placed": 0, "unplaced": 0}
    for sid in ids:
        scar = standing.get(sid) or {"id": sid, "date": "", "corridor": "", "text": ""}
        naming = pm.find(palace_path, sid, limit=24) if sid else []
        evidence = sorted(naming, key=lambda d: (d.get("date") or "", d["id"]))[:EVIDENCE]
        place_id, how = _origin(scar, naming)
        groups = crossings.get(sid, [])
        want: list[str] = [place_id] if place_id else []
        if db_path.is_file() and (groups or (not place_id and scar["date"])):
            with pm._ro(db_path) as db:
                if not place_id and scar["date"]:
                    place_id = _anchor(db, scar["date"], scar["date"] + "T99",
                                       scar.get("corridor") or "")
                    how = "filed_that_day" if place_id else ""
                    want += [place_id] if place_id else []
                for g in groups:
                    g["place"] = _anchor(db, g["day"], g["at"], g["corridor"])
                    want += [g["place"]] if g["place"] else []
        where = {d["id"]: d for d in pm.locate(palace_path, want, limit=len(want) + 1)}
        for g in groups:
            g["place"] = where.get(g["place"])
            out["placed" if g["place"] else "unplaced"] += 1
        out["scars"].append({
            "id": sid, "text": scar.get("text", ""), "promoted": scar.get("date", ""),
            "corridor": scar.get("corridor", ""), "standing": sid in standing,
            "place": where.get(place_id), "place_how": how if place_id in where else "",
            "evidence": evidence, "crossings": groups,
        })
    return out


def scar_map(data_root) -> dict:
    """The live build: this body's palace, scars, trail and compass registry."""
    from . import compass, palace, scars as _scars
    fires = _scars.predicate_fires_since(Path(data_root), None, days=3650)
    registry = list(reversed(compass.history(last_n=100000)))
    return build(palace._palace_path(), _scars.list_scars(), fires, registry)
