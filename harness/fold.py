"""THE FOLD CARD (docs/SPEC_fold_card.md) — the Lean Daily's fold, made visible.

The Lean Daily trims the daily logs before they ride the prompt. This pure
module measures that fold: how much was cut, which *checkable facts* survived,
and which were lost. The check is exact, deterministic text matching — no model
is involved (SPEC, "Honest deviation from the roadmap").

Everything here is pure and NEVER raises: bad input yields empty results.
"""

import datetime as _dt
import re

from harness import daily_digest

# A version string: an optional leading "v", three dotted numeric parts, and an
# optional lowercase word suffix (e.g. ``v1.28.26-mind``).
_VERSION_RE = re.compile(r"\bv?\d+\.\d+\.\d+(?:-[a-z]+)?\b")

# A hex id (commit hash, job id, short checksum): 7–12 hex digits.
_HEX_RE = re.compile(r"\b[0-9a-f]{7,12}\b")


def facts(text):
    """Unique checkable facts in order of first appearance.

    Versions (``v1.28.26-mind``, ``1.2.3``) and hex ids that contain at least
    one digit. A hex match inside a version is not counted separately. Bad
    input -> ``[]``.
    """
    if not isinstance(text, str):
        return []
    try:
        found = []
        version_spans = []
        for m in _VERSION_RE.finditer(text):
            found.append((m.start(), m.end(), m.group(0)))
            version_spans.append((m.start(), m.end()))
        for m in _HEX_RE.finditer(text):
            chunk = m.group(0)
            if not any(c.isdigit() for c in chunk):
                continue
            if any(m.start() >= s and m.end() <= e for s, e in version_spans):
                continue
            found.append((m.start(), m.end(), chunk))
        found.sort()
        out = []
        seen = set()
        for _start, _end, value in found:
            if value not in seen:
                seen.add(value)
                out.append(value)
        return out
    except Exception:
        return []


def _empty_report():
    return {"original_chars": 0, "folded_chars": 0, "cut_pct": 0,
            "facts_total": 0, "facts_kept": 0, "lost": []}


def report(original, folded):
    """The fold report for ``original`` -> ``folded``. Never raises."""
    try:
        orig = original if isinstance(original, str) else ""
        fold = folded if isinstance(folded, str) else ""
        orig_chars = len(orig)
        fold_chars = len(fold)
        if orig_chars:
            cut_pct = round(100 * (1 - fold_chars / orig_chars))
        else:
            cut_pct = 0
        all_facts = facts(orig)
        kept = [f for f in all_facts if f in fold]
        lost = [f for f in all_facts if f not in fold]
        return {"original_chars": orig_chars, "folded_chars": fold_chars,
                "cut_pct": cut_pct, "facts_total": len(all_facts),
                "facts_kept": len(kept), "lost": lost}
    except Exception:
        return _empty_report()


def daily_folds(memory_dir, today=None, caps=None):
    """Yesterday's digest then today's lean fold, under ``caps`` (the mind's
    harness/prompt_budget.load_caps; None keeps the defaults). Never raises
    (bad dir -> [])."""
    try:
        if today is None:
            today = _dt.date.today()
        if not isinstance(today, _dt.date):
            return []
        wanted = [("digest", today - _dt.timedelta(days=1)),
                  ("lean", today)]
        out = []
        for kind, day in wanted:
            name = f"{day.isoformat()}.md"
            path = _path(memory_dir) / name
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            if kind == "digest":
                folded = (daily_digest.digest_yesterday(text, name)
                          if caps is None else
                          daily_digest.digest_yesterday(text, name, max_chars=caps.get("daily_yesterday")))
            else:
                folded = (daily_digest.lean_today(text, filename=name)
                          if caps is None else
                          daily_digest.lean_today(text, max_chars=caps.get("daily_today"), filename=name))
            item = {"date": day.isoformat(), "kind": kind, "file": name}
            item.update(report(text, folded))
            out.append(item)
        return out
    except Exception:
        return []


def _path(memory_dir):
    from pathlib import Path
    return Path(memory_dir)
