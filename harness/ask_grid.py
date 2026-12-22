r"""THE ANSWER GRID — plain statements the operator answers row by row.

A reply may carry one grid block:

    [[ask: Release plan @ release]]
    - We ship 1.31 on Friday
    - The changelog stays short
    [[/ask]]

The title and the ``@ heading`` are optional (``[[ask]]`` alone opens a grid).
Each non-empty line inside is one statement; list markers (``-``, ``*``,
``•``, ``1.``, ``1)``) are dropped. A missing ``[[/ask]]`` is forgiven: the
rows then end at the first blank line after a row, or at the end of the reply.
One to twelve rows; a block inside a ``` fence is never a grid. The last valid
grid wins; every valid block is removed from the prose. The JS mirror in
``tower/static/signal-ask-grid.js`` (``parseAskGrid``) matches this exactly;
``tests/fixtures/ask_grid_cases.json`` is the shared truth.

Each row is answered yes, no, explain or later. On submit the HARNESS, with no
model call, seals the yes/no answers as one decision document and the "later"
rows as one proposed note in the Notarized Vault (harness/notarize.py), under
the grid's heading (the mind's ``@ heading``, else the active Compass heading).
It then composes one message for the mind. When the mind's reply to that
message finishes, :func:`after_turn` seals the reply as the follow-up under the
same heading, again with no model call.

If ANY row asks to explain, nothing is sealed and nothing is acted on: the
message asks the mind to explain those rows only and ask the grid again.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("aedelgard.ask_grid")

MAX_ROWS = 12
ANSWERS = ("yes", "no", "explain", "later")
STATE_NAME = "ask_grid.json"
_KEEP_GRIDS = 200

_OPEN = re.compile(r"^\[\[\s*ask\s*(?::\s*(?P<head>[^\[\]]*?))?\s*\]\]$", re.IGNORECASE)
_CLOSE = re.compile(r"^\[\[\s*/\s*ask\s*\]\]$", re.IGNORECASE)
_MARKER = re.compile(r"^(?:[-*\u2022]|[0-9]{1,2}[.)])\s+")
_GRID_REF = re.compile(r"\(grid ([0-9a-f]{10})\)")


def _row_text(line: str) -> str:
    return _MARKER.sub("", line.strip(), count=1).strip()


def _head(raw: str):
    """``(title, heading)`` from the opener's ``Title @ heading``."""
    raw = (raw or "").strip()
    if "@" in raw:
        title, heading = raw.rsplit("@", 1)
        return title.strip(), heading.strip()
    return raw, ""


def grid_id(rows: list) -> str:
    """Stable id for a grid: the same statements always give the same id.

    FNV-1a 64 over the UTF-8 rows, first ten hex digits: the page computes the
    same id synchronously (no WebCrypto on a plain-HTTP LAN page).
    """
    h = 0xcbf29ce484222325
    for byte in "\n".join(rows).encode("utf-8"):
        h = ((h ^ byte) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"[:10]


def split(text):
    """Return ``(clean_text, grid)``; never raises.

    ``grid`` is ``None`` or ``{"id", "title", "heading", "rows"}``. Without a
    valid grid the ORIGINAL text comes back unchanged.
    """
    if not isinstance(text, str):
        return text, None
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kept, grid, found, fenced = [], None, False, False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
        opener = None if fenced else _OPEN.match(stripped)
        if opener is None:
            kept.append(line)
            i += 1
            continue
        rows, j, closed = [], i + 1, False
        while j < len(lines):
            inner = lines[j].strip()
            if _CLOSE.match(inner):
                closed = True
                break
            if not inner:
                if rows and not _peek_close(lines, j):
                    break
                j += 1
                continue
            if inner.startswith("```") or _OPEN.match(inner):
                break
            row = _row_text(inner)
            if row and row not in rows:
                rows.append(row)
            j += 1
        if not 1 <= len(rows) <= MAX_ROWS:
            kept.append(line)
            i += 1
            continue
        title, heading = _head(opener.group("head"))
        grid = {"id": grid_id(rows), "title": title, "heading": heading, "rows": rows}
        found = True
        i = j + 1 if closed else j
    if not found:
        return text, None
    clean = re.sub(r"\n{3,}", "\n\n", "\n".join(kept))
    return clean.strip("\n").rstrip(), grid


def _peek_close(lines: list, j: int) -> bool:
    """A blank line inside a block that DOES close later is not its end."""
    for k in range(j + 1, len(lines)):
        inner = lines[k].strip()
        if _CLOSE.match(inner):
            return True
        if inner.startswith("```") or _OPEN.match(inner):
            return False
    return False


def as_plain(text):
    """For a surface with no grid (Discord): the block as a numbered list."""
    clean, grid = split(text)
    if grid is None:
        return text
    rows = "\n".join(f"{n}. {row}" for n, row in enumerate(grid["rows"], 1))
    head = f"**{grid['title']}**\n" if grid["title"] else ""
    note = "_Answer each: yes, no, explain or later (the grid is in the Tower)._"
    return f"{clean}\n\n{head}{rows}\n{note}".lstrip()


# ── answering ──────────────────────────────────────────────────────────────

def _state_path(data_root) -> Path:
    return Path(data_root) / "config" / STATE_NAME


def load_state(data_root) -> dict:
    try:
        data = json.loads(_state_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("grids", {})
    return data


def _save_state(data_root, state: dict) -> None:
    from harness.atomic_write import write_text_atomic
    grids = state.get("grids", {})
    if len(grids) > _KEEP_GRIDS:
        newest = sorted(grids, key=lambda g: grids[g].get("at", 0))[-_KEEP_GRIDS:]
        state["grids"] = {g: grids[g] for g in newest}
    path = _state_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(state, ensure_ascii=False, indent=1))


_MARK = {"yes": "\u2713 Yes", "no": "\u2717 No", "explain": "? Explain", "later": "\u23f8 Later"}


def compose(gid: str, title: str, answered: list, note: str, held: bool, heading: str) -> str:
    """The one message the mind receives for a submitted grid."""
    name = f"\u201c{title}\u201d" if title else "your grid"
    lines = [f"My answers to {name} (grid {gid}):"]
    lines += [f"{_MARK[a['answer']]} \u2014 {a['text']}" for a in answered]
    if held:
        lines.append("")
        lines.append("Explain the rows marked Explain, and only those. Do not act on "
                     "the other rows yet; ask the grid again once you have explained.")
    else:
        lines.append("")
        lines.append(f"The harness has notarized these answers under \u201c{heading}\u201d. "
                     "Go ahead with the Yes rows; leave the No rows; the Later rows are "
                     "parked in the vault.")
    if note.strip():
        lines += ["", note.strip()]
    return "\n".join(lines)


def _seal(data_root, title, heading, kind, status, body, tags,
          by="operator", source="answer grid"):
    """Seal one vault document. The answers are the operator's words; a
    follow-up is the mind's reply, sealed by the harness, not by a tool call."""
    from harness import notarize
    doc = notarize.notarize_document(data_root, title, heading=heading, kind=kind, body=body,
                                     tags=tags, status=status, by=by, source=source)
    return doc.get("id") if isinstance(doc, dict) else None


def answer(data_root, gid: str, title: str, heading: str, rows: list, note: str = "") -> dict:
    """Record one submitted grid; seal it unless a row asks to explain.

    ``rows`` is ``[{"text", "answer"}]``; rows without a valid answer are left
    out. Returns ``{"message", "sealed", "held", "heading"}``.
    """
    from harness import notarize
    answered = [{"text": str(r.get("text", "")).strip(), "answer": r.get("answer")}
                for r in rows or [] if isinstance(r, dict)]
    answered = [a for a in answered if a["text"] and a["answer"] in ANSWERS]
    if not answered:
        raise ValueError("answer at least one row")
    corridor = notarize.normalize_heading(heading or None, data_root)
    label = title or f"Grid {gid}"
    held = any(a["answer"] == "explain" for a in answered)
    sealed = []
    if not held:
        decided = [a for a in answered if a["answer"] in ("yes", "no")]
        later = [a for a in answered if a["answer"] == "later"]
        if decided:
            body = "\n".join(f"- **{a['answer'].capitalize()}** \u2014 {a['text']}" for a in decided)
            sealed.append(_seal(data_root, f"{label} \u2014 answers", corridor, "decision",
                                "active", body, ["answer-grid"]))
        if later:
            body = "\n".join(f"- {a['text']}" for a in later)
            sealed.append(_seal(data_root, f"{label} \u2014 for later", corridor, "note",
                                "proposed", body, ["answer-grid", "later"]))
    state = load_state(data_root)
    state["grids"][gid] = {"at": time.time(), "title": title, "heading": corridor,
                           "answers": {a["text"]: a["answer"] for a in answered},
                           "held": held, "sealed": [s for s in sealed if s],
                           "follow_up": "" if held else "pending"}
    _save_state(data_root, state)
    return {"message": compose(gid, title, answered, note, held, corridor),
            "sealed": [s for s in sealed if s], "held": held, "heading": corridor}


def after_turn(data_root, user_text, reply_text) -> str:
    """Seal the mind's reply to a submitted grid as its follow-up; '' if none.

    Called from the end of every owner turn. No model call: the reply text is
    sealed as written, minus its own grid and pill lines.
    """
    match = _GRID_REF.search(str(user_text or ""))
    if data_root is None or match is None:
        return ""
    gid = match.group(1)
    state = load_state(data_root)
    record = state["grids"].get(gid)
    if not record or record.get("follow_up") != "pending":
        return ""
    from harness import pills
    body, _ = split(str(reply_text or ""))
    body, _ = pills.split(body)
    if not body.strip():
        return ""
    label = record.get("title") or f"Grid {gid}"
    answers_doc = (record.get("sealed") or [""])[0]
    if answers_doc:
        body = f"Follows [[{answers_doc}]].\n\n{body}"
    try:
        doc_id = _seal(data_root, f"{label} \u2014 follow-up", record.get("heading"), "note",
                       "active", body, ["answer-grid", "follow-up"],
                       by="mind", source="answer grid follow-up, sealed by the harness")
    except ValueError as exc:
        log.warning("answer grid: follow-up not sealed (%s)", exc)
        return ""
    record["follow_up"] = doc_id or ""
    _save_state(data_root, state)
    return doc_id or ""
