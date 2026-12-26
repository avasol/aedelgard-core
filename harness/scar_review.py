"""THE REVIEW QUEUE: which scars and skill drafts wait on the person, and why.

A scar rides every reply, so someone must judge whether it earns its place. The
body already gathers the evidence (harness/evidence.py) and prescribes the next
rung (harness/scars.py, scar_ladder.py). This module puts the two together: one
item per scar, the most pressing reason first, with a suggested remedy.

  draft      a skill was drafted from the scar and waits for a blessing
  orphan     a draft whose scar was retired
  returning  corrections like it kept coming after it was promoted
  firing     its check fires so often that a skill should show the right way
  idle       its check caught nothing for 90 days
  asked      the mind was asked to act on it, and nothing has changed
  amended    its words changed after it was judged
  new        nobody has judged it yet

``record`` keeps the person's verdict in memory/scar_reviews.json, with the
words that were judged, so a judged scar stays quiet until something changes.
Nothing here promotes, amends or retires a scar: that stays with the mind.
"""
from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path

from .atomic_write import write_text_atomic

__all__ = ["DECISIONS", "queue", "record"]

_FILE = "scar_reviews.json"
_ASKED = ("check", "sharpen", "retire")          # the mind acts on these
DECISIONS = ("keep", "skill") + _ASKED
_ORDER = ("draft", "orphan", "returning", "firing", "idle", "asked", "amended", "new")
_lock = threading.Lock()


def _path(data_root) -> Path:
    return Path(data_root) / "memory" / _FILE


def _reviews(data_root) -> dict[str, dict]:
    """The verdicts kept so far; an unreadable one is as good as none."""
    try:
        data = json.loads(_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and isinstance(v.get("at"), str)}


def _why(scar, seen, ev, tel, today) -> tuple[str, str, str, str] | None:
    """(kind, why, remedy, why that remedy), or None when nothing waits."""
    from .evidence import REOFFER_DAYS
    from .scars import RETIRE_PROPOSAL_UNFIRED_DAYS

    checked, after = bool(ev.get("checked")), ev.get("after") or 0
    judged = seen if seen and seen.get("text") == scar["text"] else {}
    try:
        days = (today - date.fromisoformat(judged["at"])).days if judged else None
    except ValueError:
        judged, days = {}, None
    asked = judged.get("decision") if judged.get("decision") in _ASKED else None
    if asked == "check" and checked:
        asked = None                             # it was asked for, and it is there
    if asked:
        if days < REOFFER_DAYS:
            return None
        return ("asked", f"You asked the mind about this on {judged['at']}, and nothing has changed since.",
                asked, "Ask again, or decide otherwise.")
    if after > (judged.get("after") or 0):
        if checked:
            return ("returning", "The mistake came back although a check is attached.",
                    "sharpen", "The check or the wording misses it. Ask the mind for a sharper rule.")
        return ("returning", "The mistake came back after this scar was promoted.",
                "check", "The rule alone is not holding. A check can stop the command itself.")
    if tel.get("proposal") == "graft" and (days is None or days >= REOFFER_DAYS):
        why = f"Its check fired {tel.get('fires_7d')} times in 7 days."
        if tel.get("skill"):
            return ("firing", why, "sharpen", "It has a skill already. Ask the mind for a sharper rule.")
        return ("firing", why, "draft", "The rule says no. A skill shows the right way to do it.")
    if ev.get("offer") == "retire" and (days is None or days >= RETIRE_PROPOSAL_UNFIRED_DAYS):
        return ("idle", f"Its check has caught nothing for {ev.get('days_idle')} days.",
                "retire", "It may have done its work. Its place can go to another.")
    if judged:
        return None
    keep = "No sign that it fails. Keep it if the rule still makes sense to you."
    if seen and isinstance(seen.get("text"), str):
        return ("amended", "Its wording changed after you judged it.", "keep", keep)
    return ("new", "You have not judged this scar yet.", "keep", keep)


def queue(data_root, today: date | None = None) -> dict:
    """{"count", "items"}, most pressing first. A pure read; never raises.

    An item: {key, kind, scar_id, scar, draft, was, why, evidence,
    remedy: {do, why} | None, choices}."""
    try:
        items = _items(data_root, today or date.today())
    except Exception:  # noqa: BLE001 - a queue that cannot be read asks nothing
        items = []
    return {"count": len(items), "items": items}


def _items(data_root, today: date) -> list[dict]:
    from . import evidence, graft, scar_ladder, scars

    out, drafted = [], set()
    for d in graft.list_drafts():
        kind = "orphan" if d["orphan"] else "draft"
        drafted.add(d["scar_id"])
        out.append({
            "key": d["slug"], "kind": kind, "scar_id": d["scar_id"], "scar": d["scar"], "draft": d,
            "was": None, "evidence": "", "remedy": {"do": "dismiss", "why": "Its reason no longer stands."}
            if d["orphan"] else None,
            "why": f"Its scar {d['scar_id']} was retired." if d["orphan"]
            else "A skill was drafted. It does nothing until you bless it.",
            "choices": ["dismiss"] if d["orphan"] else ["bless", "dismiss"]})

    standing = scars.list_scars()
    seen = _reviews(data_root)
    skilled = {s["scar_id"] for s in scar_ladder.blessed()}
    ev = {r["id"]: r for r in evidence.scar_evidence(data_root, today)}
    tel = {r["id"]: r for r in scars.scar_telemetry(Path(data_root), today=today)["scars"]}
    for s in standing:
        sid = s["id"]
        if sid in drafted:
            continue                             # the draft is judged first
        e = ev.get(sid) or {}
        found = _why(s, seen.get(sid), e, dict(tel.get(sid) or {}, skill=sid in skilled), today)
        if found is None:
            continue
        kind, why, do, because = found
        choices = ["keep"] + ([] if sid in skilled else ["draft"]) + ([] if e.get("checked") else ["check"])
        out.append({
            "key": sid, "kind": kind, "scar_id": sid, "scar": s, "draft": None,
            "was": seen[sid]["text"] if kind == "amended" else None, "why": why,
            "evidence": e.get("line") or "", "remedy": {"do": do, "why": because},
            "choices": choices + ["sharpen", "retire"]})
    out.sort(key=lambda i: (_ORDER.index(i["kind"]), i["scar_id"]))
    return out


def record(data_root, scar_id: str, decision: str, text: str, *, by: str,
           today: date | None = None) -> dict:
    """Keep the person's verdict on a scar as it reads now: {"ok": True}, or
    {"ok": False, "error", "status"}. `text` is what they were shown."""
    from . import evidence, scars

    if decision not in DECISIONS:
        return {"ok": False, "status": 400, "error": f"unknown decision {decision!r}"}
    with _lock:
        standing = {s["id"]: s for s in scars.list_scars()}
        scar = standing.get(scar_id)
        if scar is None:
            return {"ok": False, "status": 404, "error": f"no scar {scar_id!r}"}
        if scar["text"] != text:
            return {"ok": False, "status": 409, "error": f"{scar_id} changed since you opened it. Read it again."}
        day = today or date.today()
        ev = {r["id"]: r for r in evidence.scar_evidence(data_root, day)}
        kept = {k: v for k, v in _reviews(data_root).items() if k in standing}
        kept[scar_id] = {"text": text, "decision": decision, "at": day.isoformat(),
                         "after": (ev.get(scar_id) or {}).get("after") or 0}
        path = _path(data_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, json.dumps(kept, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    scars._append_daily_log(f"SCAR REVIEWED [{scar_id}]: {decision} by {by}")
    return {"ok": True}
