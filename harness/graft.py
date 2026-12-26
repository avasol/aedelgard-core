"""THE GRAFT — scars lead autonomously to skills (v0.21.15).

The escalation ladder's constructive rung: a SCAR is a gate ("don't run
aground here again"); the GRAFT turns it into a SKILL ("here is the route
around the reef"). One command:

    python -m harness.graft S###

It gathers the scar (with its corridor) plus the verbatim correction drawers
that earned it, and asks a NAKED prompt — no soul, no memory, no cached
prefix, just the evidence — to set up the best possible skill for <this>.
Fresh eyes, uncontaminated by the narrative that produced the failure. It is
also cheap by construction (a few thousand tokens, no cache involvement).

Eyes-open discipline holds: the draft NEVER self-installs. It lands as
skills/DRAFT_<slug>.md with a provenance header; the mind reviews, amends,
and blesses it (rename away the DRAFT_ prefix) — and files the decision
drawer. Every graft writes a daily-log line.
"""

from __future__ import annotations

import asyncio
import os
import re
from datetime import datetime
from pathlib import Path

from . import scars as _scars

MAX_EVIDENCE = 6           # verbatim incident records fed to the naked prompt
EVIDENCE_THRESHOLD = 0.55  # slightly looser than scar-scan: context, not proof
DRAFT_MAX_TOKENS = 3000

# THE AGING WATCH (I-016, 2026-11-04). A draft is drafted automatically and
# blessed never automatically — by design. The design had no floor: a draft
# could age forever because nothing watched it. I-001 closed this same class
# on 2026-09-09 with a one-off hand review and it recurred three weeks later
# (three drafts aged 33-40 days). This window is the trigger the 2026-11-02
# rule demands. 0 disables the check entirely (eyes open).
DEFAULT_DRAFT_MAX_AGE_DAYS = 14


def _skills_dir() -> Path:
    explicit = os.environ.get("AEDELGARD_SKILLS_DIR")
    if explicit:
        return Path(explicit)
    return _scars._memory_dir().parent / "skills"


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:48].rstrip("-") or "unnamed-wound"


def _gather_evidence(scar_text: str) -> list[str]:
    """Verbatim correction drawers near the scar. Empty list on any failure —
    the graft still runs; the prompt just says so honestly."""
    try:
        from . import palace as _palace
        col = _palace._drawers_collection()
        if col is None:
            return []
        raw = getattr(col, "_collection", col)
        res = raw.query(query_texts=[scar_text], n_results=12)
        docs = (res.get("documents") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        out = []
        for i, doc in enumerate(docs):
            dist = dists[i] if i < len(dists) else None
            meta = (metas[i] if i < len(metas) else {}) or {}
            if dist is None or dist > EVIDENCE_THRESHOLD:
                continue
            if "origin: correction" not in doc and meta.get("origin") != "correction":
                continue
            out.append(doc.strip())
            if len(out) >= MAX_EVIDENCE:
                break
        return out
    except Exception:
        return []


NAKED_SYSTEM = (
    "You are a senior operations engineer writing a procedural playbook "
    "(a 'skill') for an autonomous AI agent that operates real infrastructure. "
    "You receive a SCAR — a one-line gate the agent earned through repeated "
    "failure — plus verbatim incident evidence. Draft the best possible skill "
    "to prevent this wound class permanently.\n\n"
    "Requirements for the playbook:\n"
    "- Markdown. Title line: '# Skill: <short name> — v0.1 (GRAFT DRAFT)'.\n"
    "- Sections, in order: 'When to use', 'Steps' (numbered, exact commands "
    "where the evidence provides them), 'Success criteria' (verified by the "
    "artifact's own substance — never by an exit code or a process's say-so), "
    "'Forbidden actions', 'Rollback'.\n"
    "- Be concrete and terse. No motivation essays. Every step must be "
    "checkable. Where the evidence is too thin to be sure, write "
    "'UNVERIFIED — confirm before blessing' rather than inventing detail.\n"
    "- Output ONLY the markdown playbook. No preamble, no closing remarks."
)


def _naked_user_prompt(scar: dict, evidence: list[str]) -> str:
    parts = [
        "Set up the best possible skill for <this>:",
        "",
        f"SCAR {scar['id']} (promoted {scar['date']}"
        + (f", earned under corridor '{scar['corridor']}'" if scar.get("corridor") else "")
        + f"): {scar['text']}",
        "",
    ]
    if evidence:
        parts.append(f"VERBATIM INCIDENT EVIDENCE ({len(evidence)} records):")
        for i, e in enumerate(evidence, 1):
            parts.append(f"--- incident {i} ---")
            parts.append(e[:2000])
    else:
        parts.append(
            "NO INCIDENT RECORDS RETRIEVABLE — draft from the scar line alone "
            "and mark thin sections 'UNVERIFIED — confirm before blessing'."
        )
    return "\n".join(parts)


async def _draft(system: str, user: str) -> str:
    from .providers import make_provider
    provider = make_provider()
    model = os.environ.get("AGENT_MODEL", "claude-opus-4-6")
    resp = await provider.complete(
        model=model,
        max_tokens=DRAFT_MAX_TOKENS,
        system=[{"type": "text", "text": system}],
        tools=[],
        messages=[{"role": "user", "content": user}],
    )
    from . import cost_ledger
    cost_ledger.record_response(
        _scars._memory_dir(), model,
        getattr(provider, "serving_provider_name", None) or getattr(provider, "name", ""),
        resp, "graft")
    return "".join(
        b.text for b in resp.content if getattr(b, "type", "") == "text"
    ).strip()


def graft(scar_id: str, *, _draft_fn=None) -> str:
    """Draft a companion skill for a scar via the naked prompt. Returns a
    status message. `_draft_fn` is a test seam (sync fn: (system, user)->str)."""
    scar_id = (scar_id or "").strip()
    scar = next((s for s in _scars.list_scars() if s["id"] == scar_id), None)
    if not scar:
        have = ", ".join(s["id"] for s in _scars.list_scars()) or "none"
        return f"FAILED: no scar {scar_id!r}. Present: {have}."

    # THE AGING GATE: refuse to grow the pile while an older draft's decision
    # is still unmade. Drafting is automatic; so is the accounting for it.
    aged = audit_drafts()
    if aged:
        names = ", ".join(f"{a['slug']} ({a['age_days']}d)" for a in aged)
        _scars._append_daily_log(
            f"GRAFT REFUSED for scar {scar['id']}: {len(aged)} draft(s) already "
            f"await a bless-or-retire decision — {names}."
        )
        return (f"REFUSED: {len(aged)} skill draft(s) have been waiting past the "
                f"aging window — {names}. Bless or dismiss them first "
                "(Tower > Scars, or `python -m harness.graft --audit`). "
                "Waive with AEDELGARD_DRAFT_MAX_AGE_DAYS=0 if you mean to.")

    d = _skills_dir()
    path = d / f"DRAFT_{_slug(scar['text'])}.md"
    if path.exists():
        return (f"REFUSED: {path.stem} already awaits review and may carry edits. "
                "Bless or dismiss it first (Tower > Scars).")

    evidence = _gather_evidence(scar["text"])
    user = _naked_user_prompt(scar, evidence)

    if _draft_fn is not None:
        body = _draft_fn(NAKED_SYSTEM, user)
    else:
        body = asyncio.run(_draft(NAKED_SYSTEM, user))
    if not body or not body.lstrip().startswith("#"):
        return "FAILED: naked draft came back empty or malformed — nothing written."

    d.mkdir(parents=True, exist_ok=True)
    header = (
        f"<!-- GRAFT provenance: scar {scar['id']} ({scar['date']}"
        + (f", corridor: {scar['corridor']}" if scar.get("corridor") else "")
        + f") | drafted {datetime.now().strftime('%Y-%m-%d %H:%M')} by naked prompt"
        + f" | evidence: {len(evidence)} correction record(s) -->\n\n"
    )
    path.write_text(header + body + "\n", encoding="utf-8")
    _scars._append_daily_log(
        f"GRAFT: scar {scar['id']} → {path.name} ({len(evidence)} incidents fed "
        "to the naked prompt). Draft awaits review + blessing (rename away DRAFT_)."
    )
    return (
        f"Grafted {scar['id']} → {path} (evidence: {len(evidence)} records). "
        "It is a DRAFT — review it, amend what the naked eyes got wrong, then "
        "bless it by renaming away the DRAFT_ prefix and file the decision drawer."
    )


# ── THE AGING WATCH (I-016) ────────────────────────────────────────────

def _max_age_days(explicit=None) -> int:
    """The window, from the argument, else AEDELGARD_DRAFT_MAX_AGE_DAYS, else 14.

    A malformed or negative value falls back to the default rather than
    silently disabling the gate — a typo must not become an exemption.
    """
    if explicit is not None:
        try:
            return max(0, int(explicit))
        except (TypeError, ValueError):
            return DEFAULT_DRAFT_MAX_AGE_DAYS
    raw = os.environ.get("AEDELGARD_DRAFT_MAX_AGE_DAYS", "")
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return DEFAULT_DRAFT_MAX_AGE_DAYS


def _drafted_at(path: Path, text: str):
    """When this draft was drafted — the provenance header, else the file mtime.

    The header is the honest source (`drafted %Y-%m-%d %H:%M`). A draft with
    no header is not exempt from aging: a hand-copied or truncated file falls
    back to its mtime, so nothing escapes the check by losing its provenance.
    """
    m = _PROV_RE.search(text)
    if m:
        try:
            return datetime.strptime(m.group("drafted").strip(), "%Y-%m-%d %H:%M")
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return datetime.now()


def audit_drafts(max_age_days=None) -> list[dict]:
    """Pending DRAFT_ skills older than the window, oldest first.

    Pure: reads the skills dir, mutates nothing, never raises on a bad dir
    (returns [] — an audit that cannot read is silent, not fatal).
    """
    window = _max_age_days(max_age_days)
    if window <= 0:
        return []
    d = _skills_dir()
    if not d.is_dir():
        return []
    now = datetime.now()
    out = []
    try:
        candidates = sorted(d.glob("DRAFT_*.md"))
    except OSError:
        return []
    for f in candidates:
        if not _DRAFT_SLUG_RE.match(f.stem):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        drafted = _drafted_at(f, text)
        age = (now - drafted).days
        if age > window:
            out.append({"slug": f.stem, "age_days": age,
                        "drafted": drafted.strftime("%Y-%m-%d %H:%M")})
    out.sort(key=lambda a: a["age_days"], reverse=True)
    return out


def boot_draft_audit(max_age_days=None) -> str:
    """THE BOOT TRIGGER: say it out loud when a draft has aged past the window.

    Returns "" when clean (a clean boot leaves no trace — the same discipline
    as the rest of the boot path). Writes one daily-log line so the mind reads
    it back on its own morning even if stderr is gone. NEVER raises: a failed
    audit must not block a boot.
    """
    try:
        aged = audit_drafts(max_age_days)
        if not aged:
            return ""
        names = ", ".join(f"{a['slug']} ({a['age_days']}d)" for a in aged)
        msg = (f"DRAFT AGING: {len(aged)} skill draft(s) past the "
               f"{_max_age_days(max_age_days)}-day window — bless or dismiss: {names}")
        try:
            _scars._append_daily_log(
                msg + " The pile cannot grow while the decision is unmade: "
                      "graft refuses a new draft until it is. Decide in Tower > Scars."
            )
        except Exception:
            pass
        return msg
    except Exception:
        return ""


# -- THE BLESSING: drafts surfaced for a human click (Tower > Scars) --------
# A draft is DRAFT_<slug>.md in skills/. Bless = rename away the prefix (the
# file becomes an active skill and its index line joins the prompt on the
# next call). Dismiss = move it to skills/_dismissed/ (forgotten with a
# trace, never deleted). Both speak into the daily log. A draft whose scar
# was retired is shown as an ORPHAN so it cannot silently outlive its reason.

_PROV_RE = re.compile(
    r"<!-- GRAFT provenance: scar (?P<scar>S\d+) \((?P<date>[0-9-]+)"
    r"(?:, corridor: (?P<corridor>[^)]*))?\) \| drafted (?P<drafted>[^|]+?) "
    r"by naked prompt \| evidence: (?P<evidence>\d+)"
)
_DRAFT_SLUG_RE = re.compile(r"^DRAFT_[a-z0-9][a-z0-9-]*$")


def _draft_path(slug: str) -> Path | None:
    """Resolve a draft slug to its file, or None. Only DRAFT_<a-z0-9-> names
    directly inside skills/ - no separators, no traversal."""
    slug = (slug or "").strip()
    if not _DRAFT_SLUG_RE.match(slug):
        return None
    p = _skills_dir() / f"{slug}.md"
    return p if p.is_file() else None


def list_drafts() -> list[dict]:
    """Every pending DRAFT_ skill with its motivating scar (or orphan flag)."""
    d = _skills_dir()
    if not d.is_dir():
        return []
    scars = {s["id"]: s for s in _scars.list_scars()}
    out = []
    for f in sorted(d.glob("DRAFT_*.md")):
        if not _DRAFT_SLUG_RE.match(f.stem):
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        m = _PROV_RE.search(text)
        scar_id = m.group("scar") if m else ""
        out.append({
            "slug": f.stem,
            "target": f.stem[len("DRAFT_"):],
            "scar_id": scar_id,
            "scar": scars.get(scar_id),
            "orphan": bool(scar_id) and scar_id not in scars,
            "drafted": (m.group("drafted").strip() if m else ""),
            "evidence": int(m.group("evidence")) if m else 0,
            "content": text,
        })
    return out


def bless(slug: str, *, by: str = "") -> str:
    """Promote a draft to an active skill. Refuses to overwrite."""
    p = _draft_path(slug)
    if p is None:
        return f"FAILED: no draft {slug!r}."
    target = p.with_name(p.name[len("DRAFT_"):])
    if target.exists():
        return f"FAILED: {target.name} already exists - nothing overwritten."
    text = p.read_text(encoding="utf-8", errors="replace")
    pm = _PROV_RE.search(text)
    if pm and pm.group("scar") not in {s["id"] for s in _scars.list_scars()}:
        return (f"FAILED: {p.stem} is an orphan - scar {pm.group('scar')} was "
                "retired, so its reason no longer stands. Dismiss it instead.")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    text = text.replace("(GRAFT DRAFT)", f"(blessed {stamp[:10]})", 1)
    target.write_text(text, encoding="utf-8")
    p.unlink()
    m = _PROV_RE.search(text)
    scar_id = m.group("scar") if m else "?"
    _scars._append_daily_log(
        f"GRAFT BLESSED: {p.name} -> {target.name} (scar {scar_id})"
        + (f" by {by}" if by else "")
        + ". It is now an active skill - its index line rides the prompt."
    )
    return f"Blessed {target.stem} (scar {scar_id})."


def dismiss(slug: str, *, by: str = "", reason: str = "") -> str:
    """Set a draft aside into skills/_dismissed/ - kept, never deleted."""
    p = _draft_path(slug)
    if p is None:
        return f"FAILED: no draft {slug!r}."
    dest_dir = p.parent / "_dismissed"
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / f"{p.stem}_{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    p.replace(dest)
    _scars._append_daily_log(
        f"GRAFT DISMISSED: {p.name} -> _dismissed/{dest.name}"
        + (f" by {by}" if by else "")
        + (f" ({reason})" if reason else "") + "."
    )
    return f"Dismissed {p.stem} (kept in skills/_dismissed/)."


def main(argv: list[str]) -> int:
    if len(argv) < 1 or argv[0] in ("-h", "--help"):
        print("usage: python -m harness.graft S### | --audit [max_age_days]")
        return 1
    if argv[0] == "--audit":
        aged = audit_drafts(argv[1] if len(argv) > 1 else None)
        if not aged:
            print("No draft has aged past the window.")
            return 0
        for a in aged:
            print(f"AGED {a['slug']} — drafted {a['drafted']} ({a['age_days']}d)")
        return 1
    out = graft(argv[0])
    print(out)
    return 0 if out.startswith("Grafted") else 1


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
