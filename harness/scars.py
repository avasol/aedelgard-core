"""THE SCAR TISSUE — gates earned by compound failure (v0.21.15).

A mind that files corrections into its palace still repeats a wound when the
lesson lies buried in recall. A SCAR is the promotion of a repeated wound into
a standing gate that rides the cached stable block on every call: one line,
trigger → mandatory check, provenance attached. The escalation ladder:

    incident → correction drawer → SCAR (prose gate in the stable block)
             → GRAFT: a companion SKILL (see harness/graft.py)
             → if still recurring → CODE GUARD (graduation into a release)

Mechanics:
- DETECTION (the Rule of Three, inverted): when a drawer is filed with
  origin=correction, palace.add_drawer calls scan_wound_class() BEFORE the
  mine — a semantic scan for PRIOR correction drawers near the new one. Two
  or more priors = third strike = a notice rides the tool result. The MIND
  judges and promotes; code never writes prompt doctrine on its own.
- FILED UNDER THE HEADING: every scar is stamped with the open compass
  corridor at promotion time. Wounds are navigational — they belong on the
  map, beside the bearing they were earned on (THE CHART shows them there).
- PROMOTION / RETIREMENT: via the CLI only (`python -m harness.scars ...`),
  audible by construction — every mutation writes a daily-log line, and the
  mind files the decision drawer after. Hard cap MAX_SCARS: at cap, promote
  refuses until a retirement frees the slot. The equilibrium law: promotion
  rate ≈ retirement + graduation rate, or the tissue compounds negative
  (sclerosis, superstition, timidity drift).
- Storage: SCARS.md inside the mind's config dir — earned biography, so it
  travels in the mind zip and sealed sync like the rest of the self. Every
  body is born with clean tissue (seed, not statue); the DOCTRINE of scarring
  is code-owned (constitution Article: The Scar Doctrine), never seeded.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime
from pathlib import Path

from .atomic_write import write_text_atomic

MAX_SCARS = 12
BEGIN = "<!-- scars:begin -->"
END = "<!-- scars:end -->"

# ── Repo-portable tissue (E4) ─────────────────────────────────────────
# A mind's SCARS.md is its own biography; a REPO's `.aedelgard/scars.md` is the
# biography of the ground every drone dispatched into it walks on. That file
# travels with the repository, not with the mind — so a Worker Drone inherits
# the fences the project itself earned, whichever body dispatched it.
REPO_SCARS_RELPATH = Path(".aedelgard") / "scars.md"

# ── Telemetry thresholds (E3) ────────────────────────────────────────
# The equilibrium law made audible: a gate that keeps firing wants a
# companion SKILL (graft); a gate that has stopped firing for a season
# wants retirement. Neither happens on its own — code only proposes.
GRAFT_PROPOSAL_WEEKLY_FIRES = 5
RETIRE_PROPOSAL_UNFIRED_DAYS = 90
HALF_LIFE_DAYS = 90.0

_SEED = (
    "# SCARS — gates earned by compound failure\n\n"
    "*Earned, never seeded. Mutated only via the scars CLI — audible by\n"
    "construction. Doctrine lives in the constitution (The Scar Doctrine).*\n\n"
    + BEGIN + "\n" + END + "\n"
)

# Semantic threshold for "same wound class". Deliberately permissive: a false
# positive costs one sentence in a tool result judged by the mind; a false
# negative costs the whole feature.
SCAN_THRESHOLD = 0.45
SCAN_NEED = 2  # prior corrections required to call it a third strike

_LINE_RE = re.compile(
    r"^- \[(S\d{3}) \| promoted (\d{4}-\d{2}-\d{2})(?: \| (?:corridor|bearing): ([^\]]+))?\] (.+)$"
)


def _scars_path() -> Path:
    explicit = os.environ.get("AEDELGARD_SCARS_FILE")
    if explicit:
        return Path(explicit)
    return Path(os.environ.get("AEDELGARD_CONFIG_DIR", "config")) / "SCARS.md"


def _memory_dir() -> Path:
    return Path(os.environ.get("AEDELGARD_MEMORY_DIR", "memory"))


def _read_file(path: Path) -> str:
    """Read a scars file without ever raising: a missing, unreadable or
    undecodable file simply yields ''. A drone asking for its gates must never
    be killed by the tissue it is asking about."""
    try:
        if not path.exists():
            return ""
    except OSError:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            raw = path.read_bytes()
        except OSError:
            return ""
        try:
            return raw.decode("cp1252")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _read() -> str:
    return _read_file(_scars_path())


def _parse_scar_text(text: str) -> list[dict]:
    """Parse the scar lines between the markers: [{id, date, corridor, text}]."""
    if BEGIN not in text or END not in text:
        return []
    body = text.split(BEGIN, 1)[1].split(END, 1)[0]
    out = []
    for line in body.splitlines():
        m = _LINE_RE.match(line.strip())
        if m:
            out.append({"id": m.group(1), "date": m.group(2),
                        "corridor": m.group(3) or "", "text": m.group(4)})
    return out


def _current_corridor() -> str:
    """The compass heading a scar is earned under. Wounds are navigational:
    they belong on the map, beside the bearing that was set when the hull tore."""
    try:
        from . import compass
        c = compass.current()
        return (c.get("name") or "").strip() if c else ""
    except Exception:
        return ""


def _append_daily_log(entry: str) -> None:
    """Audibility: every mutation leaves a line in today's daily log."""
    try:
        d = _memory_dir()
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{datetime.now().strftime('%Y-%m-%d')}.md"
        stamp = datetime.now().strftime("%H:%M")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n- **{stamp}:** {entry}\n")
    except Exception:
        pass  # audibility must never block the mutation itself


# ── Read side ────────────────────────────────────────────────────────


def list_scars() -> list[dict]:
    """Parse scars between the markers. Returns [{id, date, corridor, text}]."""
    return _parse_scar_text(_read())


def render_list() -> str:
    scars = list_scars()
    if not scars:
        return f"No scars. 0/{MAX_SCARS} — the tissue is clean."
    lines = [
        f"{s['id']}  ({s['date']}"
        + (f" | 🧭 {s['corridor']}" if s["corridor"] else "")
        + f")  {s['text']}"
        for s in scars
    ]
    return "\n".join(lines) + f"\n{len(scars)}/{MAX_SCARS} slots used."


def stable_block_text() -> str | None:
    """The scars article for the cached stable block, or None when the tissue
    is clean — a newborn body's prompt stays byte-identical to pre-scar builds."""
    scars = list_scars()
    if not scars:
        return None
    lines = [
        f"- [{s['id']} | {s['date']}"
        + (f" | 🧭 {s['corridor']}" if s["corridor"] else "")
        + f"] {s['text']}"
        for s in scars
    ]
    return "\n".join(lines)


# ── Telemetry (E3): activations, decay, proposals — pure read ────────
#
# Read-only by construction: this section is served to the Tower
# (/api/economy) and to nothing that may mutate the tissue. It never writes,
# never raises, and never judges — proposals are whispers, not retirements.

# Lenient where `_LINE_RE` is strict: telemetry must survive hand-edited and
# older scar lines, so the date is accepted with or without the "promoted"
# word, and the corridor segment is optional.
_TELEMETRY_LINE_RE = re.compile(
    r"^\s*[-*]\s*\[(S\d{3})\s*\|\s*(?:promoted\s+)?(\d{4}-\d{2}-\d{2})"
    r"(?:\s*\|([^\]]*))?\]\s*(.*)$"
)
_CORRIDOR_PREFIXES = ("corridor:", "bearing:")


def _clean_corridor(raw: str | None) -> str:
    text = (raw or "").strip().replace("🧭", " ").strip()
    low = text.lower()
    for prefix in _CORRIDOR_PREFIXES:
        if low.startswith(prefix):
            return text[len(prefix):].strip()
    return text


def _parse_telemetry_scars(text: str) -> list[dict]:
    """Every scar line in a SCARS.md body: [{id, promoted, corridor, text}].

    Marker-independent on purpose: a hand-written or legacy file without the
    begin/end markers is still biography worth measuring."""
    out: list[dict] = []
    for line in (text or "").splitlines():
        m = _TELEMETRY_LINE_RE.match(line.strip())
        if not m:
            continue
        out.append({"id": m.group(1), "promoted": m.group(2),
                    "corridor": _clean_corridor(m.group(3)), "text": (m.group(4) or "").strip()})
    return out


def _iso_day(value, fallback: date | None = None) -> date | None:
    """The date a timestamp or file stem names, or `fallback`. Never raises."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except (ValueError, TypeError):
        return fallback


def _predicate_events(data_root) -> list[dict]:
    """Every `kind == "scar_predicate"` row in memory/adjudicator/*.jsonl.

    Preflight/answer rows are somebody else's breadcrumb; a corrupt line is
    simply skipped. A row without a ts borrows the day from its file's name."""
    folder = Path(data_root) / "memory" / "adjudicator"
    try:
        paths = sorted(folder.glob("*.jsonl"))
    except (OSError, ValueError):
        return []
    events: list[dict] = []
    for path in paths:
        stem_day = _iso_day(path.stem)
        text = _read_file(path)
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("kind") != "scar_predicate":
                continue
            events.append({"scar_id": str(row.get("scar_id") or "").strip(),
                           "day": _iso_day(row.get("ts"), stem_day),
                           "denied": bool(row.get("denied")),
                           "would_deny": bool(row.get("would_deny"))})
    return events


def predicate_fires_since(data_root, since: str | None = None, *, days: int = 2) -> list[dict]:
    """The scar predicates that fired after `since` (an ISO timestamp), oldest
    first: what Tower shows as a remembrance in the chat.

    Reads only the last `days` daily files of memory/adjudicator/*.jsonl, the
    rows the adjudicator already wrote (command and reason are redacted there).
    Pure read, never raises: an unreadable trail yields nothing."""
    folder = Path(data_root) / "memory" / "adjudicator"
    try:
        paths = sorted(folder.glob("*.jsonl"))[-max(1, days):]
    except (OSError, ValueError):
        return []
    try:
        floor = datetime.fromisoformat(str(since)) if since else None
    except ValueError:
        floor = None
    out: list[dict] = []
    for path in paths:
        for line in _read_file(path).splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("kind") != "scar_predicate":
                continue
            try:
                at = datetime.fromisoformat(str(row.get("ts")))
            except ValueError:
                continue
            try:
                if floor is not None and at <= floor:
                    continue
            except TypeError:  # one side naive, the other aware: keep the row
                pass
            out.append({"ts": at.isoformat(), "scar_id": str(row.get("scar_id") or "").strip(),
                        "name": str(row.get("name") or ""), "reason": str(row.get("reason") or ""),
                        "command": str(row.get("command") or ""),
                        "denied": bool(row.get("denied")), "would_deny": bool(row.get("would_deny"))})
    out.sort(key=lambda r: r["ts"])
    return out


def _checked_scar_ids(data_root) -> set[str]:
    """The scar ids an enabled predicate can fire for. Never raises."""
    try:
        from .scar_predicates import load_predicates
        rows = load_predicates(data_root)
    except Exception:  # noqa: BLE001 - no predicates, no checked scars
        return set()
    return {str(r.get("scar_id") or "").strip() for r in rows
            if r.get("enabled", True) is not False and r.get("scar_id")}


def scar_telemetry(data_root, *, today=None, config_dir=None) -> dict:
    """The tissue's vitals: activations, 90-day half-life weight, proposals.

    Reads `(config_dir or data_root/config)/SCARS.md` and
    `data_root/memory/adjudicator/*.jsonl` (kind == "scar_predicate"). Pure
    read: nothing is written or created, and no failure escapes — a source
    that cannot be read simply contributes nothing.

    Per scar: fires_total / fires_7d / fires_30d / denied_total /
    would_deny_total / last_fired, days_since_activity (from last_fired, else
    the promoted date), half_life_weight = 0.5 ** (days / 90), `checked`
    (an enabled predicate in config/scar_predicates.json can fire for it), and
    a proposal ("graft" at >= 5 fires in 7 days, "retire" at >= 90 days
    unfired) or None. Only a checked scar can fire, so only a checked scar is
    proposed for retirement: an unchecked one's silence is not evidence.
    """
    ref = _iso_day(today) or date.today()

    parsed: list[dict] = []
    try:
        base = Path(config_dir) if config_dir is not None else Path(data_root) / "config"
        parsed = _parse_telemetry_scars(_read_file(base / "SCARS.md"))
    except Exception:  # noqa: BLE001 - a missing/broken file yields no scars
        parsed = []

    try:
        events = _predicate_events(data_root)
    except Exception:  # noqa: BLE001 - an unreadable trail yields no fires
        events = []

    checked = _checked_scar_ids(data_root)

    totals = {"fires_total": 0, "fires_7d": 0, "denied_total": 0, "would_deny_total": 0}
    per: dict[str, dict] = {}
    for ev in events:
        day = ev["day"]
        age = (ref - day).days if day is not None else None
        fresh7 = age is not None and 0 <= age < 7
        fresh30 = age is not None and 0 <= age < 30
        totals["fires_total"] += 1
        totals["fires_7d"] += 1 if fresh7 else 0
        totals["denied_total"] += 1 if ev["denied"] else 0
        totals["would_deny_total"] += 1 if ev["would_deny"] else 0
        slot = per.setdefault(ev["scar_id"], {
            "fires_total": 0, "fires_7d": 0, "fires_30d": 0,
            "denied_total": 0, "would_deny_total": 0, "last_fired": None,
        })
        slot["fires_total"] += 1
        slot["fires_7d"] += 1 if fresh7 else 0
        slot["fires_30d"] += 1 if fresh30 else 0
        slot["denied_total"] += 1 if ev["denied"] else 0
        slot["would_deny_total"] += 1 if ev["would_deny"] else 0
        if day is not None and (slot["last_fired"] is None or day.isoformat() > slot["last_fired"]):
            slot["last_fired"] = day.isoformat()

    empty = {"fires_total": 0, "fires_7d": 0, "fires_30d": 0,
             "denied_total": 0, "would_deny_total": 0, "last_fired": None}

    rows: list[dict] = []
    graft, retire = [], []
    for scar in sorted(parsed, key=lambda s: s["id"]):
        stats = per.get(scar["id"]) or dict(empty)
        fired = _iso_day(stats["last_fired"])
        activity = fired or _iso_day(scar.get("promoted"))
        days = max(0, (ref - activity).days) if activity is not None else 0
        if stats["fires_7d"] >= GRAFT_PROPOSAL_WEEKLY_FIRES:
            proposal = "graft"
        elif days >= RETIRE_PROPOSAL_UNFIRED_DAYS and scar["id"] in checked:
            proposal = "retire"
        else:
            proposal = None
        if proposal == "graft":
            graft.append(scar["id"])
        elif proposal == "retire":
            retire.append(scar["id"])
        rows.append({
            "id": scar["id"], "promoted": scar["promoted"], "corridor": scar["corridor"],
            "text": scar["text"], "fires_total": stats["fires_total"],
            "fires_7d": stats["fires_7d"], "fires_30d": stats["fires_30d"],
            "denied_total": stats["denied_total"], "would_deny_total": stats["would_deny_total"],
            "last_fired": stats["last_fired"], "days_since_activity": days,
            "half_life_weight": round(0.5 ** (days / HALF_LIFE_DAYS), 3),
            "checked": scar["id"] in checked,
            "proposal": proposal,
        })

    return {
        "active_count": len(rows),
        "cap": MAX_SCARS,
        "half_life_days": HALF_LIFE_DAYS,
        "graft_threshold_7d": GRAFT_PROPOSAL_WEEKLY_FIRES,
        "retire_threshold_days": RETIRE_PROPOSAL_UNFIRED_DAYS,
        "fires_total": totals["fires_total"],
        "fires_7d": totals["fires_7d"],
        "denied_total": totals["denied_total"],
        "would_deny_total": totals["would_deny_total"],
        "proposals": {"graft": graft, "retire": retire},
        "scars": rows,
    }


# ── Drone side: sanitized extraction (v0.21.17) ──────────────────────
#
# A Worker Drone inherits the mind's gates but NOT its biography. What rides a
# drone's prompt is the trigger → check only: one line, no newlines, no
# incident parentheticals, no commit hashes, no secrets. Provenance stays home
# with the mind that earned it — the drone needs the fence, not the story of
# how the fence got built.

_WS_RE = re.compile(r"\s+")

# Provenance noise: parentheticals carrying incident counts / commit hashes /
# explicit provenance notes. Stripped anywhere in the text, not just trailing,
# so a mid-sentence "(3 incidents: abc)" cannot smuggle hashes to a drone.
_NOISE_PAREN_RE = re.compile(
    r"\s*\([^()]*\b(?:incidents?|provenance|commit|commits|hash)\b[^()]*\)",
    re.I,
)
# A bare parenthetical hash — "(e720a25)" — is provenance by shape alone.
_BARE_HASH_PAREN_RE = re.compile(r"\s*\([^()]*\b[0-9a-f]{7,40}\b[^()]*\)")

# End of the first sentence: a period followed by whitespace or end of text.
# Periods inside numbers/URLs ("1.2", "a.b/c") do not end a sentence.
_SENTENCE_END_RE = re.compile(r"\.(?=\s|$)")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([.,;:!?])")


def _collapse_ws(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


# "[", "]" and "|" delimit a scar's stamp: left in a corridor name, they would
# make the line unreadable and the scar invisible.
_STAMP_SAFE = str.maketrans("[]|", "()/")


def _stamp_corridor(name: str | None) -> str:
    return _collapse_ws(name).translate(_STAMP_SAFE)


def _normalize_corridor(name: str | None) -> str:
    """Corridors are navigational names: case-insensitive, '_' == '-'."""
    return _stamp_corridor(name).lower().replace("_", "-")


def sanitize_for_drone(scar: dict, *, max_len: int = 220) -> str:
    """One scar as a drone may see it: a single sanitized line.

    Collapses whitespace/newlines, strips incident/provenance parentheticals,
    keeps only the first sentence (the trigger → check gate), scrubs secrets
    through harness.redact.redact_text, prefixes "[S###]" when an id is known,
    and caps the result at `max_len` with an ellipsis. Empty text → "".
    """
    text = (scar or {}).get("text") or ""
    if not isinstance(text, str):
        text = str(text)

    text = _collapse_ws(text)
    text = _NOISE_PAREN_RE.sub(" ", text)
    text = _BARE_HASH_PAREN_RE.sub(" ", text)
    text = _collapse_ws(text)

    end = _SENTENCE_END_RE.search(text)
    if end:
        text = text[:end.end()]
    text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", _collapse_ws(text)).strip()
    if not text:
        return ""

    # THE VEIL: a scar may quote a wound that contained a key. Fail CLOSED —
    # if redaction itself cannot be trusted, the gate is dropped, never leaked.
    try:
        from .redact import redact_text
        text, _hits = redact_text(text)
    except Exception:
        return ""
    text = _collapse_ws(text)
    if not text:
        return ""

    if max_len is not None and max_len <= 0:
        return ""

    sid = str((scar or {}).get("id") or "").strip()
    line = f"[{sid}] {text}" if sid else text

    if max_len is not None and len(line) > max_len:
        if max_len == 1:
            return "…"
        line = line[: max_len - 1].rstrip() + "…"
    return line


# ── Repo-portable tissue (E4): `.aedelgard/scars.md` ──────────────────
#
# The repo's own scars are earned on the ground the drone will walk: same
# trigger → check shape, same sanctions (sanitize, redact, dedupe, cap), but a
# separate file so the project's wounds travel with the project. IDs are `R###`
# by convention (`S###` is accepted too — a repo may inherit a mind's lines).
#
# Read-only and failure-tolerant throughout: a missing repo, a boundary, an
# unreadable or undecodable file all mean "no repo scars", never an exception.


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def find_repo_scars_file(start_dir) -> Path | None:
    """The `.aedelgard/scars.md` of the repo containing `start_dir`, or None.

    Walks upward from `start_dir` to the repo root (the directory holding
    `.git`) and returns `<root>/.aedelgard/scars.md` when it exists. The walk
    STOPS at the `.git` boundary: an inner repo with no scars file yields None
    rather than borrowing its parent repo's fence. Outside any repo (no `.git`
    anywhere above), the nearest scars file found on the way up is returned.
    Never raises.
    """
    try:
        cur = Path(start_dir).resolve()
    except (OSError, ValueError, TypeError):
        return None
    try:
        if not cur.is_dir():
            cur = cur.parent
    except OSError:
        return None

    fallback: Path | None = None
    while True:
        candidate = cur / REPO_SCARS_RELPATH
        found = _safe_is_file(candidate)
        if found and fallback is None:
            fallback = candidate
        if _safe_exists(cur / ".git"):
            # The repository boundary: this root's file, or nothing at all.
            try:
                return candidate.resolve() if found else None
            except OSError:
                return candidate if found else None
        parent = cur.parent
        if parent == cur:  # filesystem root
            try:
                return fallback.resolve() if fallback is not None else None
            except OSError:
                return fallback
        cur = parent


_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Lenient where `_LINE_RE` is strict: a repo file may be hand-written, may omit
# the "promoted" word, may carry `R###` or `S###` ids, and may live inside or
# outside the begin/end markers. Bullets `-` or `*` both read.
_REPO_SCAR_LINE_RE = re.compile(
    r"^\s*[-*]\s*\[((?:S|R)\d{3})(?:\s*\|([^\]]*))?\]\s*(.*\S)\s*$"
)


def _repo_scar_from_line(line: str) -> dict | None:
    """One repo scar as {id, date, corridor, text}, or None for prose/blanks."""
    m = _REPO_SCAR_LINE_RE.match(line or "")
    if not m:
        return None
    sid = m.group(1)
    meta = m.group(2) or ""
    text = (m.group(3) or "").strip()
    if not text:
        return None
    day, corridor = "", ""
    for part in (p.strip() for p in meta.split("|")):
        if not part:
            continue
        bare = re.sub(r"(?i)^promoted\s+", "", part).strip()
        if not day and _DATE_ONLY_RE.match(bare):
            day = bare
        else:
            corridor = _clean_corridor(part) or corridor
    return {"id": sid, "date": day, "corridor": corridor, "text": text}


def _parse_scar_lines(text: str, *, require_markers: bool = False) -> list[dict]:
    """Scar lines read leniently, marker-bounded when the file has markers.

    `require_markers` is the mind's rule (its SCARS.md is marker-governed: only
    what lies between BEGIN and END may ride a drone); a repo file may also be a
    plain list, in which case the whole body is read.
    """
    if not text:
        return []
    if BEGIN in text and END in text:
        body = text.split(BEGIN, 1)[1].split(END, 1)[0]
    elif require_markers:
        return []
    else:
        body = text
    out: list[dict] = []
    for line in body.splitlines():
        scar = _repo_scar_from_line(line)
        if scar is not None:
            out.append(scar)
    return out


def _parse_repo_scars(text: str) -> list[dict]:
    """Every scar line of a repo scars file, marker-bounded when markers exist.

    A file with `BEGIN`/`END` is authoritative inside them; a plain list without
    markers is read whole (`R###` ids, `S###` accepted).
    """
    return _parse_scar_lines(text)


def load_repo_scars(repo_dir, *, max_scars: int = MAX_SCARS) -> list[dict]:
    """Parse `<repo>/.aedelgard/scars.md` → [{id, date, corridor, text}].

    Supports both marker-bounded and plain scar lists (`S###` / `R###` ids),
    hard-caps at `min(max_scars, MAX_SCARS)`, and never raises: a missing repo,
    a missing file or an unreadable one simply yields no repo scars.
    """
    cap = MAX_SCARS
    try:
        if max_scars is not None:
            cap = min(int(max_scars), MAX_SCARS)
    except (TypeError, ValueError):
        cap = MAX_SCARS
    if cap <= 0:
        return []
    try:
        path = find_repo_scars_file(repo_dir)
    except Exception:
        return []
    if path is None:
        return []
    try:
        parsed = _parse_repo_scars(_read_file(path))
    except Exception:
        return []
    return parsed[:cap]


_SCAR_ID_PREFIX_RE = re.compile(r"^\[(?:S|R)\d{3}\]\s*")


def _scar_body_key(line: str) -> str:
    """The dedupe key of a sanitized scar line: its body, without the id.

    The same gate earned by the mind (`[S001] …`) and by the repo (`[R001] …`)
    is still one gate — a fence does not need to be built twice.
    """
    return _SCAR_ID_PREFIX_RE.sub("", line or "").strip().lower()


def repo_scars_for_drone(repo_dir, *, max_scars: int = MAX_SCARS) -> list[str]:
    """The repo's gates as a drone may carry them: sanitized, redacted, deduped.

    Same sanctions as the mind's tissue — one line each, no provenance, secrets
    veiled, bodies deduplicated — capped at `min(max_scars, MAX_SCARS)`.
    Never raises.
    """
    try:
        if max_scars is not None and max_scars <= 0:
            return []
        parsed = load_repo_scars(repo_dir)
    except Exception:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for scar in parsed:
        line = sanitize_for_drone(scar)
        if not line:
            continue
        key = _scar_body_key(line)
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
        if max_scars is not None and len(out) >= max_scars:
            break
    return out


def scars_for_drone(*, config_dir: Path | str | None = None,
                    corridor: str | None = None,
                    max_scars: int = MAX_SCARS,
                    repo_dir: Path | str | None = None) -> list[str]:
    """The gates a drone may carry: sanitized, corridor-scoped, deduped.

    Reads `config_dir/SCARS.md` (or `_scars_path()` when config_dir is None),
    keeps scars filed under the active corridor (normalized: case-insensitive,
    '_' == '-') plus unscoped scars — or unscoped-only when no corridor is
    active — deduplicates by body preserving order, and never raises on a
    missing/unreadable file.

    With `repo_dir`, the target project's `.aedelgard/scars.md` is merged after
    the mind's gates (repo scars are corridor-independent: they were earned on
    this ground), deduplicated by body ignoring the `[S###]`/`[R###]` prefix and
    capped at `max_scars`.
    """
    try:
        if max_scars is not None and max_scars <= 0:
            return []
        path = (Path(config_dir) / "SCARS.md" if config_dir is not None
                else _scars_path())
        scars = _parse_scar_lines(_read_file(path), require_markers=True)
    except Exception:
        scars = []

    if corridor is None:
        try:
            corridor = _current_corridor()
        except Exception:
            corridor = ""
    active = _normalize_corridor(corridor)

    out: list[str] = []
    seen: set[str] = set()
    for scar in scars:
        scoped = _normalize_corridor(scar.get("corridor") or "")
        if active:
            if scoped and scoped != active:
                continue
        elif scoped:
            continue  # no open corridor: only the unscoped gates are portable
        line = sanitize_for_drone(scar)
        if not line:
            continue
        key = _scar_body_key(line)
        if key in seen:
            continue  # the same gate earned twice is still one gate
        seen.add(key)
        out.append(line)
        if max_scars is not None and len(out) >= max_scars:
            break

    if repo_dir is not None and (max_scars is None or len(out) < max_scars):
        try:
            repo_lines = repo_scars_for_drone(repo_dir)
        except Exception:
            repo_lines = []
        for line in repo_lines:
            key = _scar_body_key(line)
            if not key or key in seen:
                continue  # already carried: the fence stands once
            seen.add(key)
            out.append(line)
            if max_scars is not None and len(out) >= max_scars:
                break
    return out


# ── Write side (CLI only — audible by construction) ──────────────────


_FLAG_TEXT = ("REFUSED: scar text starts with '--'. The CLI takes ONE quoted line, "
              "not flags: promote \"Before <trigger> -> <check>. (<incidents>)\"")


# The highest id ever retired, kept after END. An id names one wound for ever:
# drafts, skills and predicate fires point at it long after the scar is gone.
_LAST_ID_RE = re.compile(r"<!-- scars:last S(\d{3}) -->\n?")


def _last_id(content: str) -> int:
    """The highest id in the file, active or retired. 0 when there is none."""
    nums = [int(s["id"][1:]) for s in _parse_telemetry_scars(content)]
    nums += [int(n) for n in _LAST_ID_RE.findall(content)]
    return max(nums, default=0)


def _refuse_text(text: str) -> str | None:
    """Why this (already one-line) text cannot be a scar, or None."""
    if not text:
        return "REFUSED: empty scar text."
    if text.startswith("--"):
        return _FLAG_TEXT
    if BEGIN in text or END in text:
        return "REFUSED: scar text contains a scars:begin/end marker."
    return None


def _file_has_content() -> bool:
    """True unless SCARS.md is known to be missing or empty: `_read` answers ''
    for an unreadable file too, and that one must never be written over."""
    try:
        return _scars_path().stat().st_size > 0
    except FileNotFoundError:
        return False
    except OSError:
        return True


def promote(text: str) -> str:
    """Append a scar, stamped with the open corridor. Refuses at cap."""
    text = _collapse_ws(text)
    refusal = _refuse_text(text)
    if refusal:
        return refusal
    content = _read()
    if not content and _file_has_content():
        return f"FAILED: {_scars_path()} could not be read. Nothing written; try again."
    scars = _parse_scar_text(content)
    if len(scars) >= MAX_SCARS:
        return (
            f"REFUSED: at cap ({MAX_SCARS}/{MAX_SCARS}). The equilibrium law: "
            "retire one first (python -m harness.scars retire S### \"reason\") — "
            "scarcity is the discipline that keeps the tissue from becoming a "
            "bureaucracy."
        )
    if not content:
        _scars_path().parent.mkdir(parents=True, exist_ok=True)
        content = _SEED
    if BEGIN not in content or END not in content:
        return f"FAILED: {_scars_path()} missing scar markers ({BEGIN} / {END})."
    sid = f"S{_last_id(content) + 1:03d}"
    corridor = _stamp_corridor(_current_corridor())
    stamp = f"{sid} | promoted {datetime.now().strftime('%Y-%m-%d')}"
    if corridor:
        stamp += f" | corridor: {corridor}"
    line = f"- [{stamp}] {text}"
    head, tail = content.split(END, 1)
    new = head + line + "\n" + END + tail
    write_text_atomic(_scars_path(), new)
    _append_daily_log(f"SCAR PROMOTED [{sid}]: {text}")
    return (
        f"Promoted {sid} ({len(scars) + 1}/{MAX_SCARS}). It rides the stable "
        "block from the next call. NOW: (1) file the decision drawer "
        "(palace_add_drawer, origin=decision) recording the wound cluster that "
        "earned it — a scar without provenance on record is folklore; "
        f"(2) graft the companion skill — python -m harness.graft {sid} — "
        "a gate says 'don't', the skill says 'here is how'."
    )


# The machine-enforced sibling of a prose gate. When a wound is consciously let
# go, its predicate must fall silent with it: a retired scar whose check still
# fires would keep gating the body from beyond the grave. Every other row is
# left exactly as written — retirement silences one gate, not the tissue.
_PREDICATES_FILENAME = "scar_predicates.json"


def _disable_scar_predicates(scar_id: str) -> None:
    """Set `enabled = False` on the sibling predicates of a retired scar.

    Reads `<SCARS.md dir>/scar_predicates.json` (rows under a "predicates"
    list) and rewrites it atomically, touching only the rows whose `scar_id`
    matches `scar_id` and whose `enabled` is not already False. FAIL OPEN
    throughout: a missing, unreadable, undecodable or unshaped file, or a
    failed write, changes nothing and never raises — the retirement stands.
    """
    scar_id = (scar_id or "").strip()
    if not scar_id:
        return
    try:
        path = _scars_path().parent / _PREDICATES_FILENAME
        if not path.exists():
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        rows = data.get("predicates")
        if not isinstance(rows, list):
            return
        touched = False
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                row_id = (row.get("scar_id") or "").strip()
            except AttributeError:  # a non-string id names no scar we know
                continue
            if row_id != scar_id or row.get("enabled") is False:
                continue
            row["enabled"] = False
            touched = True
        if not touched:
            return
        write_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - fail open: retirement never hangs on it
        return


def retire(scar_id: str, reason: str = "") -> str:
    """Remove a scar by exact id. The retired text is returned so the mind
    can file it to the palace with history kept (forgetting with a trace)."""
    scar_id = (scar_id or "").strip()
    content = _read()
    scars = _parse_scar_text(content)
    match = next((s for s in scars if s["id"] == scar_id), None)
    if not match:
        have = ", ".join(s["id"] for s in scars) or "none"
        return f"FAILED: no scar {scar_id!r}. Present: {have}."
    last = _last_id(content)
    kept = []
    for line in content.splitlines():
        m = _LINE_RE.match(line.strip())
        if m and m.group(1) == scar_id:
            continue
        kept.append(line)
    new = "\n".join(kept) + ("\n" if content.endswith("\n") else "")
    head, tail = _LAST_ID_RE.sub("", new).split(END, 1)
    tail = tail.removeprefix("\n")
    write_text_atomic(
        _scars_path(), f"{head}{END}\n<!-- scars:last S{last:03d} -->\n{tail}")
    _disable_scar_predicates(scar_id)
    _append_daily_log(
        f"SCAR RETIRED [{scar_id}] ({reason or 'no reason given'}): {match['text']}"
    )
    return (
        f"Retired {scar_id} ({len(scars) - 1}/{MAX_SCARS}). Retired text: "
        f"{match['text']!r}. NOW file it to the palace (palace_add_drawer, "
        "origin=decision) with the reason — history is kept, never lost."
    )


def amend(scar_id: str, text: str) -> str:
    """Rewrite a scar's text in place: same id, promoted date and corridor, so
    grafts that point at it stay true. The old text goes to the daily log."""
    scar_id, text = (scar_id or "").strip(), _collapse_ws(text)
    refusal = _refuse_text(text)
    if refusal:
        return refusal
    content = _read()
    scars = _parse_scar_text(content)
    match = next((s for s in scars if s["id"] == scar_id), None)
    if not match:
        have = ", ".join(s["id"] for s in scars) or "none"
        return f"FAILED: no scar {scar_id!r}. Present: {have}."
    lines = []
    for line in content.splitlines():
        m = _LINE_RE.match(line.strip())
        if m and m.group(1) == scar_id:
            line = line[: line.index("] ") + 2] + text
        lines.append(line)
    write_text_atomic(
        _scars_path(), "\n".join(lines) + ("\n" if content.endswith("\n") else ""))
    _append_daily_log(f"SCAR AMENDED [{scar_id}]: {match['text']} -> {text}")
    return (f"Amended {scar_id} (id, date and corridor kept). Old text: "
            f"{match['text']!r}. It rides the stable block from the next call.")


# ── Detection (called by palace.add_drawer on origin=correction) ─────


def scan_wound_class(content: str, *, threshold: float = SCAN_THRESHOLD,
                     need: int = SCAN_NEED) -> str | None:
    """The Rule of Three, inverted. Count PRIOR correction-origin drawers
    semantically near `content`. Returns a notice string when the count
    crosses `need` (third strike), else None. Never raises — detection is
    a whisper, not a gate on filing."""
    try:
        from . import palace as _palace
        col = _palace._drawers_collection()
        if col is None:
            return None
        raw = getattr(col, "_collection", col)
        res = raw.query(query_texts=[content], n_results=12)
        docs = (res.get("documents") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        seen_sources = set()
        hits = 0
        for i, doc in enumerate(docs):
            dist = dists[i] if i < len(dists) else None
            meta = (metas[i] if i < len(metas) else {}) or {}
            if dist is None or dist > threshold:
                continue
            if "origin: correction" not in doc and meta.get("origin") != "correction":
                continue
            src = meta.get("source_file") or meta.get("source") or f"doc{i}"
            if src in seen_sources:
                continue
            seen_sources.add(src)
            hits += 1
        if hits >= need:
            return (
                f"⚡ WOUND CLASS DETECTED: {hits} prior correction(s) lie near "
                "this one — a third strike. If the pattern is real, promote a "
                "scar (python -m harness.scars promote \"Before <trigger> → "
                "<check>. (N incidents: <dates>)\") — it will ride your stable "
                "prompt on every call, stamped with the open corridor. "
                f"Cap {MAX_SCARS}; at cap, retire one first."
            )
        return None
    except Exception:
        return None


# ── CLI ──────────────────────────────────────────────────────────────


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "list"
    if cmd == "list":
        print(render_list())
        return 0
    if cmd == "promote" and len(argv) >= 2:
        out = promote(" ".join(argv[1:]))
        print(out)
        if not out.startswith("Promoted"):
            return 2 if out.startswith("REFUSED") else 1
        # THE AUTOMATIC GRAFT: every promotion drafts its companion skill in
        # the same stroke. Drafting is automatic; BLESSING never is — the
        # DRAFT_ file still awaits review. A graft failure must never
        # un-promote the scar. Opt out: AEDELGARD_AUTO_GRAFT=0.
        sid = out.split()[1]
        if os.environ.get("AEDELGARD_AUTO_GRAFT", "1") != "0":
            try:
                from . import graft as _graft
                print(_graft.graft(sid))
            except Exception as e:
                print(f"GRAFT DEFERRED (auto-graft failed: {e}) — "
                      f"run python -m harness.graft {sid} manually.")
        return 0
    if cmd == "retire" and len(argv) >= 2:
        out = retire(argv[1], " ".join(argv[2:]))
        print(out)
        return 0 if out.startswith("Retired") else 1
    if cmd == "amend" and len(argv) >= 3:
        out = amend(argv[1], " ".join(argv[2:]))
        print(out)
        return 0 if out.startswith("Amended") else (2 if out.startswith("REFUSED") else 1)
    print("usage: python -m harness.scars [list | promote \"<text>\" | "
          "amend S### \"<new text>\" | retire S### \"reason\"]")
    return 1


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
