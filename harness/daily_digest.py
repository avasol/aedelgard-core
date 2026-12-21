"""The Lean Daily (docs/SPEC_lean_daily.md) — pure prompt-side trimming of the
daily logs.

The files on disk are NEVER changed: other code reads them (e.g.
``mind_sync._daily_log_has_life``) and they are the record. Only the copy put
into the prompt is made lean:

* :func:`lean_today` drops chat-echo entries (they duplicate the verbatim
  journal) and says how many it dropped. When the surviving log still exceeds
  the budget it is *capped*: the newest few entries stay verbatim, the older
  ones are compacted (:func:`_compact_entry`), and whatever still does not fit
  is dropped from the oldest end with a pointer to the file on disk.
* :func:`digest_yesterday` keeps yesterday's milestones but drops chat echoes
  and rollovers, cuts a THE CRIER entry to its bold title, and caps every other
  entry at 240 characters. The digest itself is bounded too: the newest entries
  are kept in chronological order up to ``max_chars``.

The caps matter because ``daily_context`` is uncached: a marathon day must not
be able to smuggle tens of thousands of characters into every single turn.

Both public functions are pure and NEVER raise: on any internal error they
return the input unchanged.
"""

import re

# An entry starts at a line matching ``- **HH:MM:** `` and runs (continuation
# lines included) up to the next such line.
_ENTRY_RE = re.compile(r"^- \*\*(\d{2}:\d{2}):\*\* ", re.M)

# One omitted-chat-echo note, appended when anything was dropped.
_OMIT_NOTE = "_({n} chat echo lines omitted — verbatim in memory/journal/)_"

# Inserted when older *non-chat* entries were dropped from today's log.
_TODAY_OMIT_NOTE = "_({n} earlier entries omitted — verbatim in {where})_"

# Inserted when older entries were dropped from yesterday's digest.
_YESTERDAY_OMIT_NOTE = "_({n} earlier entries omitted — full text in memory/{filename})_"

# The cap on an other-entry body (after the timestamp), excluding the ellipsis.
_BODY_CAP = 240

# Hard budget for each part of the uncached ``daily_context`` layer. A mind
# sets its own in config/prompt_budget.json "caps" (harness/prompt_budget.py);
# ``max_chars=None`` lifts the cap.
_YESTERDAY_MAX_CHARS = 8000
_TODAY_MAX_CHARS = 8000

# How many of today's newest non-chat entries stay verbatim under a cap.
_TODAY_VERBATIM_TAIL = 6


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


def _compact_entry(stamp, body):
    """Compact one entry into a single ``- **HH:MM:** body`` line.

    The shared Fact-Keep compaction used by both the digest and the capped
    today log: whitespace is collapsed, a THE CRIER entry is cut to its bold
    title, and every other body is capped at :data:`_BODY_CAP` characters with
    the checkable facts it would lose (``fold.facts``) appended as ids.

    Returns ``""`` when nothing is left after collapsing whitespace.
    """
    body = " ".join(body.split())
    if not body:
        return ""
    if body.startswith("**THE CRIER"):
        title = re.match(r"\*\*.*?\*\*", body)
        body = title.group(0) if title else body
    elif len(body) > _BODY_CAP:
        # THE FACT KEEP: keep the checkable facts the cap would cut
        # (spec, docs/SPEC_lean_daily.md). ``fold`` imports this module, so it
        # is imported here, lazily — and a fold failure must never cost us the
        # cap itself.
        kept, cut = body[:_BODY_CAP], body[_BODY_CAP:]
        try:
            from harness import fold
            lost = [f for f in fold.facts(cut) if f not in kept]
        except Exception:
            lost = []
        body = kept + "…"
        if lost:
            body += " (ids: " + ", ".join(lost) + ")"
    return f"- **{stamp}:** {body}"


def _assemble_today(head, compacted, tail, chat_dropped, omitted, where):
    """Assemble a capped today log: head, compacted older, verbatim tail, notes."""
    out = head + "".join(compacted) + "".join(tail)
    if out and not out.endswith("\n"):
        out += "\n"
    if omitted:
        out += _TODAY_OMIT_NOTE.format(n=omitted, where=where) + "\n"
    if chat_dropped:
        out += _OMIT_NOTE.format(n=chat_dropped) + "\n"
    return out


def _cap(max_chars, default):
    """The cap as a number: ``None`` is no cap; a bad value is the default."""
    if max_chars is None:
        return float("inf")
    try:
        return int(max_chars)
    except Exception:
        return default


def lean_today(text, max_chars=_TODAY_MAX_CHARS, keep_recent=_TODAY_VERBATIM_TAIL,
               filename=None):
    """Drop every chat-echo entry, keep the rest byte-for-byte, in order.

    When the result fits in ``max_chars`` it is returned exactly as the lean
    daily always returned it. Otherwise the newest ``keep_recent`` non-chat
    entries stay verbatim, the older ones are compacted, and if that is still
    too long the oldest compacted entries (then, if need be, the oldest
    verbatim ones) are dropped with a pointer to today's file on disk
    (``memory/<filename>`` when given). ``max_chars=None`` is no cap.
    """
    try:
        cap = _cap(max_chars, _TODAY_MAX_CHARS)
        where = f"memory/{filename}" if filename else "today's daily log"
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
        if len(out) <= cap or not kept:
            return out

        try:
            keep = max(1, int(keep_recent))
        except Exception:
            keep = _TODAY_VERBATIM_TAIL
        if keep >= len(kept):
            older, tail = [], list(kept)
        else:
            older, tail = kept[:-keep], list(kept[-keep:])

        compacted = []
        for entry in older:
            parsed = _entry_body(entry)
            if parsed is None:
                compacted.append(entry)
                continue
            stamp, body = parsed
            if " ".join(body.split()).startswith("rollover on"):
                continue
            line = _compact_entry(stamp, body)
            if line:
                compacted.append(line + "\n")

        omitted = 0
        out = _assemble_today(head, compacted, tail, dropped, omitted, where)
        # Still too long: drop the oldest compacted entries from the front.
        while len(out) > cap and compacted:
            compacted.pop(0)
            omitted += 1
            out = _assemble_today(head, compacted, tail, dropped, omitted, where)
        # Even the verbatim tail is too long: keep as many newest as fit (>= 1).
        while len(out) > cap and len(tail) > 1:
            tail.pop(0)
            omitted += 1
            out = _assemble_today(head, compacted, tail, dropped, omitted, where)
        return out
    except Exception:
        return text


def digest_yesterday(text, filename, max_chars=_YESTERDAY_MAX_CHARS):
    """A compact digest of yesterday: milestones kept, chatter dropped.

    The digest is bounded: the newest compacted entries are kept in
    chronological order, and when older ones had to be dropped an omitted note
    points at the full file.
    """
    try:
        _head, entries = split_entries(text)
        header = f"_Digest — full text: memory/{filename}_"
        lines = []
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
            line = _compact_entry(stamp, body)
            if line:
                lines.append(line)
        cap = _cap(max_chars, _YESTERDAY_MAX_CHARS)

        def assemble(selected, omitted):
            parts = [header]
            if omitted:
                parts.append(
                    _YESTERDAY_OMIT_NOTE.format(n=omitted, filename=filename)
                )
            out = "\n\n".join(parts) + "\n"
            if selected:
                out += "\n" + "\n".join(selected) + "\n"
            return out

        total_entries = len(lines)
        # The note always names the true count of dropped entries, so budget
        # with its longest form (the full count) and stay under the cap.
        worst_overhead = len(assemble([], total_entries))
        selected = []
        used = 0
        for line in reversed(lines):
            cost = len(line) + 1  # the line plus its newline
            if not selected or used + cost + worst_overhead <= cap:
                selected.append(line)
                used += cost
            else:
                break
        selected.reverse()

        out = assemble(selected, total_entries - len(selected))
        # Belt and braces: never exceed the cap unless one entry cannot fit.
        while len(out) > cap and len(selected) > 1:
            selected.pop(0)
            out = assemble(selected, total_entries - len(selected))
        return out
    except Exception:
        return text
