"""The Lean Daily (docs/SPEC_lean_daily.md) — pure prompt-side trimming of the
daily logs.

The files on disk are NEVER changed: other code reads them (e.g.
``mind_sync._daily_log_has_life``) and they are the record. Only the copy put
into the prompt is made lean:

* :func:`lean_today` drops chat-echo entries (they duplicate the verbatim
  journal) and says how many it dropped.
* :func:`digest_yesterday` keeps yesterday's milestones but drops chat echoes
  and rollovers, cuts a THE CRIER entry to its bold title, and caps every other
  entry at 240 characters.

Both are pure and NEVER raise: on any internal error they return the input
unchanged.
"""

import re

# An entry starts at a line matching ``- **HH:MM:** `` and runs (continuation
# lines included) up to the next such line.
_ENTRY_RE = re.compile(r"^- \*\*(\d{2}:\d{2}):\*\* ", re.M)

# One omitted-chat-echo note, appended when anything was dropped.
_OMIT_NOTE = "_({n} chat echo lines omitted — verbatim in memory/journal/)_"

# The cap on an other-entry body (after the timestamp), excluding the ellipsis.
_BODY_CAP = 240


def split_entries(text):
    """``(head, [entry, ...])``.

    ``head`` is everything before the first entry; each entry is the raw text
    from its ``- **HH:MM:** `` line up to (but not including) the next such
    line. Continuation lines stay with their entry.
    """
    matches = list(_ENTRY_RE.finditer(text))
    if not matches:
        return text, []
    head = text[:matches[0].start()]
    entries = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        entries.append(text[m.start():end])
    return head, entries


def _entry_body(entry):
    """``(HH:MM, body)`` for a single entry, or ``None`` if it does not parse."""
    m = _ENTRY_RE.match(entry)
    if not m:
        return None
    return m.group(1), entry[m.end():]


def _is_chat_echo(body):
    return body.lstrip().startswith("[chat:")


def lean_today(text):
    """Drop every chat-echo entry, keep the rest byte-for-byte, in order."""
    try:
        head, entries = split_entries(text)
        kept = []
        dropped = 0
        for entry in entries:
            parsed = _entry_body(entry)
            if parsed is not None and _is_chat_echo(parsed[1]):
                dropped += 1
                continue
            kept.append(entry)
        out = head + "".join(kept)
        if dropped:
            if out and not out.endswith("\n"):
                out += "\n"
            out += _OMIT_NOTE.format(n=dropped) + "\n"
        return out
    except Exception:
        return text


def digest_yesterday(text, filename):
    """A compact digest of yesterday: milestones kept, chatter dropped."""
    try:
        _head, entries = split_entries(text)
        lines = [f"_Digest — full text: memory/{filename}_"]
        for entry in entries:
            parsed = _entry_body(entry)
            if parsed is None:
                continue
            stamp, body = parsed
            body = " ".join(body.split())
            if not body:
                continue
            if _is_chat_echo(body):
                continue
            if body.startswith("rollover on"):
                continue
            if body.startswith("**THE CRIER"):
                title = re.match(r"\*\*.*?\*\*", body)
                body = title.group(0) if title else body
            elif len(body) > _BODY_CAP:
                # THE FACT KEEP: keep the checkable facts the cap would cut
                # (spec, docs/SPEC_lean_daily.md). ``fold`` imports this module,
                # so it is imported here, lazily.
                from harness import fold
                kept, cut = body[:_BODY_CAP], body[_BODY_CAP:]
                lost = [f for f in fold.facts(cut) if f not in kept]
                body = kept + "…"
                if lost:
                    body += " (ids: " + ", ".join(lost) + ")"
            lines.append(f"- **{stamp}:** {body}")
        if len(lines) == 1:
            return lines[0] + "\n"
        return lines[0] + "\n\n" + "\n".join(lines[1:]) + "\n"
    except Exception:
        return text
