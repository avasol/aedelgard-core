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

import os
import re
from datetime import datetime
from pathlib import Path

MAX_SCARS = 12
BEGIN = "<!-- scars:begin -->"
END = "<!-- scars:end -->"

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


def _read() -> str:
    p = _scars_path()
    if not p.exists():
        return ""
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raw = p.read_bytes()
        try:
            return raw.decode("cp1252")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")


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
    text = _read()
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


# ── Write side (CLI only — audible by construction) ──────────────────


def promote(text: str) -> str:
    """Append a scar, stamped with the open corridor. Refuses at cap."""
    text = (text or "").strip()
    if not text:
        return "REFUSED: empty scar text."
    scars = list_scars()
    if len(scars) >= MAX_SCARS:
        return (
            f"REFUSED: at cap ({MAX_SCARS}/{MAX_SCARS}). The equilibrium law: "
            "retire one first (python -m harness.scars retire S### \"reason\") — "
            "scarcity is the discipline that keeps the tissue from becoming a "
            "bureaucracy."
        )
    content = _read()
    if not content:
        _scars_path().parent.mkdir(parents=True, exist_ok=True)
        content = _SEED
    if BEGIN not in content or END not in content:
        return f"FAILED: {_scars_path()} missing scar markers ({BEGIN} / {END})."
    nums = [int(s["id"][1:]) for s in scars]
    sid = f"S{(max(nums) + 1 if nums else 1):03d}"
    corridor = _current_corridor()
    stamp = f"{sid} | promoted {datetime.now().strftime('%Y-%m-%d')}"
    if corridor:
        stamp += f" | corridor: {corridor}"
    line = f"- [{stamp}] {text}"
    head, tail = content.split(END, 1)
    new = head + line + "\n" + END + tail
    _scars_path().write_text(new, encoding="utf-8")
    _append_daily_log(f"SCAR PROMOTED [{sid}]: {text}")
    return (
        f"Promoted {sid} ({len(scars) + 1}/{MAX_SCARS}). It rides the stable "
        "block from the next call. NOW: (1) file the decision drawer "
        "(palace_add_drawer, origin=decision) recording the wound cluster that "
        "earned it — a scar without provenance on record is folklore; "
        f"(2) graft the companion skill — python -m harness.graft {sid} — "
        "a gate says 'don't', the skill says 'here is how'."
    )


def retire(scar_id: str, reason: str = "") -> str:
    """Remove a scar by exact id. The retired text is returned so the mind
    can file it to the palace with history kept (forgetting with a trace)."""
    scar_id = (scar_id or "").strip()
    scars = list_scars()
    match = next((s for s in scars if s["id"] == scar_id), None)
    if not match:
        have = ", ".join(s["id"] for s in scars) or "none"
        return f"FAILED: no scar {scar_id!r}. Present: {have}."
    content = _read()
    kept = []
    for line in content.splitlines():
        m = _LINE_RE.match(line.strip())
        if m and m.group(1) == scar_id:
            continue
        kept.append(line)
    _scars_path().write_text(
        "\n".join(kept) + ("\n" if content.endswith("\n") else ""),
        encoding="utf-8",
    )
    _append_daily_log(
        f"SCAR RETIRED [{scar_id}] ({reason or 'no reason given'}): {match['text']}"
    )
    return (
        f"Retired {scar_id} ({len(scars) - 1}/{MAX_SCARS}). Retired text: "
        f"{match['text']!r}. NOW file it to the palace (palace_add_drawer, "
        "origin=decision) with the reason — history is kept, never lost."
    )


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
                      f"run bin/graft {sid} manually.")
        return 0
    if cmd == "retire" and len(argv) >= 2:
        out = retire(argv[1], " ".join(argv[2:]))
        print(out)
        return 0 if out.startswith("Retired") else 1
    print("usage: python -m harness.scars [list | promote \"<text>\" | retire S### \"reason\"]")
    return 1


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
