"""EVIDENCE ON EVERY SELF-MADE CHANGE: did the scar or skill the mind made help?

A self-improving mind notices, changes, checks that the change helped, and drops
what did not. The body already does the first two (scars, skills). This module
is the check, read from what the body already keeps:

  * THE OUTSIDE JUDGE, for every scar: the person's corrections. A scar was
    promoted because the same correction kept coming. If corrections near its
    text stop after the promotion date, it is holding; if they keep coming, the
    rule alone is not enough. Matched the way the Rule of Three matches a wound
    class (harness/scars.py::scan_wound_class: same distance, same origin), so
    no model is asked. Counted at goodnight and by the CLI, cached in
    memory/scar_corrections.json, because a palace query is too slow for a page.
  * a scar with a check (config/scar_predicates.json) counts its catches in
    memory/adjudicator/*.jsonl (harness/scars.py::scar_telemetry). A scar with
    no check can never fire, so its silence is not evidence.
  * a skill in skills/ counts its opens and runs in skills/.usage.json
    (harness/skill_usage.py).

What has gone unused past its threshold is *offered*: the mind puts it to the
person in a line at goodnight, the person decides, and the mind or the person retires.
Nothing here retires, moves or edits a scar or a skill. The writes are the two
small files above and memory/evidence_offers.json, so an offer is not repeated
every night.

    python -m harness.evidence      count again, then print the evidence
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

__all__ = ["SKILL_IDLE_DAYS", "REOFFER_DAYS", "count_corrections", "scar_evidence",
           "skill_evidence", "goodnight_note"]

_CORRECTIONS_FILE = "scar_corrections.json"
_NEAR = 30             # nearest drawers read per scar
SKILL_IDLE_DAYS = 30   # matches skill_usage.curate_inactive_skills(archive_days)
REOFFER_DAYS = 14      # an offer the person let pass comes back after this long
_OFFERS_FILE = "evidence_offers.json"


def _day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


_FILED_RE = re.compile(r"^- filed: (\d{4}-\d{2}-\d{2})", re.M)   # palace.add_drawer's header
# palace.add_drawer's header line, anchored to whole lines: prose that merely says
# "origin: correction" mid-sentence is a discussion of corrections, not one.
_ORIGIN_HEADER_RE = re.compile(r"^- origin:\s*correction\b", re.M)


def _is_correction(doc, meta: dict) -> bool:
    """A drawer is a correction if it says so in metadata, or in its own header."""
    if (meta or {}).get("origin") == "correction":
        return True
    return bool(_ORIGIN_HEADER_RE.search(doc or ""))


def _filed_day(doc: str, meta: dict) -> date | None:
    """The day a drawer was filed: its filed_at, else the drawer's own header."""
    day = _day(meta.get("filed_at"))
    if day is None:
        m = _FILED_RE.search(doc or "")
        day = _day(m.group(1)) if m else None
    return day


def count_corrections(data_root, col=None, today: date | None = None) -> dict:
    """For each standing scar, the corrections near its text filed on or before
    the day it was promoted and after it. Writes memory/scar_corrections.json
    and returns {"as_of", "scars": {id: {"before", "after"}}}, or {} when there
    is no palace to read. Never raises."""
    from . import scars
    try:
        rows = scars._parse_telemetry_scars(scars._read_file(Path(data_root) / "config" / "SCARS.md"))
        if col is None:
            from . import palace
            col = palace._drawers_collection()
        if col is None or not rows:
            return {}
        raw = getattr(col, "_collection", col)
        counts = {}
        for scar in rows:
            promoted = _day(scar["promoted"])
            # The unfiltered nearest-_NEAR read is the primary one: if the collection
            # itself is unreadable, no count is better than a broken goodnight.
            results = [raw.query(query_texts=[scar["text"]], n_results=_NEAR)]
            # On a crowded palace, drawers merely quoting the scar can fill all _NEAR
            # slots. A second, metadata-filtered read recovers tagged corrections the
            # cutoff hid; a stub query without `where`, or Chroma with no metadata
            # match, simply contributes nothing.
            try:
                results.append(raw.query(query_texts=[scar["text"]], n_results=_NEAR,
                                         where={"origin": "correction"}))
            except Exception:  # noqa: BLE001 - an extra read is a bonus, never a failure
                pass
            seen, before, after = set(), 0, 0
            for res in results:
                docs, dists, metas = ((res.get(k) or [[]])[0] for k in ("documents", "distances", "metadatas"))
                for i, doc in enumerate(docs):
                    meta = (metas[i] if i < len(metas) else None) or {}
                    dist = dists[i] if i < len(dists) else None
                    if dist is None or dist > scars.SCAN_THRESHOLD:
                        continue
                    if not _is_correction(doc, meta):
                        continue
                    src = meta.get("source_file") or meta.get("source") or f"doc{i}"
                    filed = _filed_day(doc, meta)
                    if src in seen or filed is None or promoted is None:
                        continue
                    seen.add(src)
                    if filed <= promoted:
                        before += 1
                    else:
                        after += 1
            counts[scar["id"]] = {"before": before, "after": after}
    except Exception:  # noqa: BLE001 - no count is better than a broken goodnight
        return {}
    out = {"as_of": (today or date.today()).isoformat(), "scars": counts}
    try:
        path = Path(data_root) / "memory" / _CORRECTIONS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass
    return out


def _cached_corrections(data_root) -> dict:
    try:
        data = json.loads((Path(data_root) / "memory" / _CORRECTIONS_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def scar_evidence(data_root, today: date | None = None, corrections: dict | None = None) -> list[dict]:
    """One row per standing scar: {id, text, checked, caught, last_caught,
    days_idle, before, after, corrections_as_of, verdict, offer, line}.

    `verdict` is "returning" (corrections near it kept coming after it was
    promoted), "holding" (they came before and stopped), or None (no near
    corrections either way, or never counted). `offer` is "retire" only for a
    checked scar whose check caught nothing for 90 days. Never raises."""
    try:
        from . import scars
        tel = scars.scar_telemetry(Path(data_root), today=today)
    except Exception:  # noqa: BLE001
        return []
    corr = corrections if corrections is not None else _cached_corrections(data_root)
    counted = corr.get("scars") if isinstance(corr.get("scars"), dict) else {}
    out = []
    for s in tel.get("scars") or []:
        caught, days = int(s.get("fires_total") or 0), int(s.get("days_since_activity") or 0)
        offer = "retire" if s.get("proposal") == "retire" else None
        c = counted.get(s.get("id")) or {}
        before, after = c.get("before"), c.get("after")
        parts = []
        if after:
            verdict = "returning"
            parts.append(f"The mistake came back: {after} correction{'s' if after != 1 else ''} like it since it "
                         "was promoted. The rule alone is not holding; a check would.")
        elif before:
            verdict = "holding"
            parts.append(f"Holding: {before} correction{'s' if before != 1 else ''} like it before it was promoted, "
                         "none since.")
        else:
            verdict = None
            parts.append("No corrections like it found, before or since." if c
                         else "Corrections not counted yet (they are counted at goodnight).")
        if not s.get("checked"):
            parts.append("No check is attached, so nothing counts its catches.")
        elif caught and not offer:
            parts.append(f"Its check caught the mistake {_times(caught)}, last on {s.get('last_fired')}.")
        else:
            parts.append(f"Its check has caught nothing for {days} days.")
        if offer:
            parts.append("Offered for retirement.")
        out.append({"id": s.get("id"), "text": s.get("text") or "", "checked": bool(s.get("checked")),
                    "caught": caught, "last_caught": s.get("last_fired"), "days_idle": days,
                    "before": before, "after": after, "corrections_as_of": corr.get("as_of"),
                    "verdict": verdict, "offer": offer, "line": " ".join(parts)})
    return out


def skill_evidence(skills_dir, today: date | None = None) -> list[dict]:
    """One row per skill the mind keeps in skills/: {slug, opened, ran, edited,
    last_used, days_idle, kept, offer, line}. `kept` names why a skill is
    exempt from offers (pinned, scar graft, rare procedure). Never raises."""
    from . import skill_usage as su
    ref = today or date.today()
    sdir = Path(skills_dir)
    try:
        files = sorted(p for p in sdir.glob("*.md") if su.is_tracked_skill_file(p))
        usage = su.load_usage(sdir)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for p in files:
        e = usage.get(p.stem) if isinstance(usage.get(p.stem), dict) else {}
        opened, ran = int(e.get("view_count") or 0), int(e.get("use_count") or 0)
        used = max(filter(None, (_day(e.get("last_viewed_at")), _day(e.get("last_used_at")))), default=None)
        since = used or _day(e.get("first_seen_at"))
        if since is None:
            try:
                since = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).date()
            except OSError:
                since = ref
        days = max(0, (ref - since).days)
        try:
            exempt, reason = su.is_exempt_operational_skill(p, e)
        except Exception:  # noqa: BLE001
            exempt, reason = False, None
        offer = "retire" if days >= SKILL_IDLE_DAYS and not exempt else None
        if used:
            line = f"Opened {_times(opened)}" + (f", run {_times(ran)}" if ran else "") + f", last on {used}."
        else:
            line = "Never opened since use was first counted."
        if offer:
            line += f" Unused for {days} days. Offered for retirement."
        elif exempt and days >= SKILL_IDLE_DAYS:
            line += f" Unused for {days} days, kept on purpose ({reason})."
        out.append({"slug": p.stem, "opened": opened, "ran": ran, "edited": int(e.get("patch_count") or 0),
                    "last_used": used.isoformat() if used else None, "days_idle": days,
                    "kept": reason if exempt else None, "offer": offer, "line": line})
    return out


def goodnight_note(data_root, skills_dir, today: date | None = None) -> str:
    """The line the goodnight turn carries when something is up for retirement,
    else "". An item offered in the last REOFFER_DAYS days is left out, and the
    ones named are stamped in memory/evidence_offers.json. Never raises."""
    ref = today or date.today()
    path = Path(data_root) / "memory" / _OFFERS_FILE
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
        seen = seen if isinstance(seen, dict) else {}
    except (OSError, ValueError):
        seen = {}

    def fresh(key):
        last = _day(seen.get(key))
        return last is None or (ref - last).days >= REOFFER_DAYS

    corr = count_corrections(data_root, today=ref) or None
    named, returning = [], []
    for s in scar_evidence(data_root, ref, corrections=corr):
        if s["verdict"] == "returning" and fresh("back:" + s["id"]):
            returning.append(("back:" + s["id"], f"scar {s['id']} ({s['after']} since it was promoted)"))
        if s["offer"] and fresh(s["id"]):
            named.append((s["id"], f"scar {s['id']} (its check has caught nothing in {s['days_idle']} days)"))
    for k in skill_evidence(skills_dir, ref) if skills_dir else []:
        if k["offer"] and fresh("skill:" + k["slug"]):
            named.append(("skill:" + k["slug"], f"skill {k['slug']} (not opened in {k['days_idle']} days)"))
    if not named and not returning:
        return ""
    try:
        seen.update({key: ref.isoformat() for key, _ in named + returning})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(seen, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass
    lines = ["Evidence on your own changes (python -m harness.evidence):"]
    if returning:
        lines.append("The person's corrections came back despite " + "; ".join(t for _, t in returning) +
                     ". Tell them in a line, and offer a stronger form: a check, or a sharper rule.")
    if named:
        lines.append("Nothing has used " + "; ".join(t for _, t in named) +
                     ". If you judge one no longer earns its place, offer the person its retirement "
                     "in a line, and retire it only if they agree.")
    return " ".join(lines)


def main() -> int:
    import os
    memory = os.environ.get("AEDELGARD_MEMORY_DIR")
    root = Path(os.environ.get("AEDELGARD_DATA_DIR") or (Path(memory).parent if memory else "."))
    skills = root / "skills"   # harness/memory.py: memory_dir.parent / "skills"
    corr = count_corrections(root) or None
    scars, skills_rows = scar_evidence(root, corrections=corr), skill_evidence(skills)
    print("SCARS")
    for s in scars:
        print(f"  {s['id']}  {s['line']}")
    if not scars:
        print("  none standing")
    print(f"SKILLS (offered after {SKILL_IDLE_DAYS} days unused)")
    for k in skills_rows:
        print(f"  {k['slug']}  {k['line']}")
    if not skills_rows:
        print("  none in skills/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
