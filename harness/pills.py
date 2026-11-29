r"""THE PILLS — ready-to-click options (docs/SPEC_pills.md P1).

One truth for every surface: a reply may end with a pill line

    [[options: Release | Fix | Go UI-2]]

Every surface removes that line and shows the labels as buttons; a tap sends
the label back as the user's own words. :func:`split` is the Python reference
grammar (the JS ``parsePills`` mirrors it exactly — the fixture
``tests/fixtures/pills_cases.json`` is the shared truth).

The grammar is deliberately forgiving about the seams a model and a delivery
platform introduce (docs/SPEC_pills_resilience.md §2): a pill block may sit on
its own line OR trailing at the end of a prose line, the ``options`` keyword is
case-insensitive, whitespace may pad the brackets and the colon, markdown
``*``/``_`` emphasis and a stray trailing ``.`` are tolerated, fullwidth CJK
delimiters (``［ ］ ： ｜``) and markdown-escaped pipes ``\|`` are accepted, and
invisible characters (zero-width joiners, BOM, NBSP) plus Unicode line breaks
are normalized before matching. What it never forgives is the invariant: 1–4
labels, each 1–120 code points, no ``[``, ``]`` or newline inside a label, and
never inside a code fence or an inline-backtick span — such text stays dead
text, exactly as written.
"""
from __future__ import annotations

import os
import re

_MAX_LABELS = 4
_MAX_LABEL_LEN = 120
_BAD_IN_LABEL = ("[", "]", "\n")

# Characters a streaming layer sprinkles into a reply and that a reader never
# sees: zero-width space / non-joiner / joiner and the BOM. They are dropped
# from every character we MATCH against; the prose we hand back is untouched
# (apart from the removed pill block itself).
_INVISIBLE = "\u200b\u200c\u200d\ufeff"
_NBSP = "\u00a0"
# What counts as "nothing at all" for a line that is only padding.
_BLANK = " \t\r\n\v\f\u00a0" + _INVISIBLE

# Bracket / delimiter variants: plain ASCII, markdown-escaped (``\[``) and the
# fullwidth CJK forms a non-English keyboard or model may emit.
_OPEN = r"\\?[\[［]\\?[\[［]"
_CLOSE = r"\\?[\]］]\\?[\]］]"
_COLON = r"[:：]"
# ``|`` (also escaped as ``\|`` and fullwidth ``｜``) separates labels.
_SEP = r"\\?[|｜]"
# A label may never contain a bracket, so the body cannot cross one. That keeps
# two tags on one line from being read as a single broken tag — and it keeps a
# malformed tag from swallowing the prose after it.
_BODY = r"([^\[\]［］]*?)"
_KEYWORD = r"\s*options\s*"

# A pill block on its own line (the candidate has already been stripped).
_STANDALONE = re.compile(
    "^" + _OPEN + _KEYWORD + _COLON + r"\s*" + _BODY + r"\s*" + _CLOSE + r"$",
    re.IGNORECASE,
)
# A pill block trailing at the END of a line: prose may precede it, and a stray
# trailing period is swallowed with it. The ``$`` anchor is what keeps
# mid-sentence documentation ("write [[options: A | B]] like this") intact.
_TRAILING = re.compile(
    _OPEN + _KEYWORD + _COLON + r"\s*" + _BODY + r"\s*" + _CLOSE + r"\s*\.?\s*$",
    re.IGNORECASE,
)
# Markdown emphasis (``*`` / ``_``, up to three of them) wrapping a whole line.
_EMPHASIS = re.compile(r"^([*_]{1,3})(.+?)([*_]{1,3})$")


def enabled() -> bool:
    """The kill switch: ``AEDELGARD_PILLS=0`` disables pills everywhere."""
    value = os.environ.get("AEDELGARD_PILLS", "").strip().lower()
    return value not in ("0", "false", "off")


def _clean(line: str):
    """Return ``(cleaned, origin)`` for one line.

    ``cleaned`` is the line with invisible characters dropped and NBSP turned
    into a plain space; ``origin[i]`` is the index in ``line`` of
    ``cleaned[i]`` (plus a sentinel at the end). The mapping lets a trailing
    pill be cut from the ORIGINAL line, so prose survives byte-for-byte.
    """
    out: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(line):
        if ch in _INVISIBLE:
            continue
        out.append(" " if ch == _NBSP else ch)
        origin.append(i)
    origin.append(len(line))
    return "".join(out), origin


def _labels(body: str):
    """Parse the body of a pill tag; ``None`` when invalid.

    The cap is counted in Unicode code points (``len`` on a Python ``str``), so
    astral-plane characters (emoji, CJK Extension B) agree with the JS mirrors.
    """
    labels = [part.strip() for part in re.split(_SEP, body)]
    if not 1 <= len(labels) <= _MAX_LABELS:
        return None
    kept: list[str] = []
    for label in labels:
        if not 1 <= len(label) <= _MAX_LABEL_LEN:
            return None
        if any(ch in label for ch in _BAD_IN_LABEL):
            return None
        if label not in kept:  # case-sensitive duplicates: first kept
            kept.append(label)
    return kept


def _strip_emphasis(line: str) -> str:
    """Remove one balanced ``*``/``_`` wrapper, or return ``line`` unchanged."""
    match = _EMPHASIS.match(line)
    if match is not None and match.group(1) == match.group(3):
        return match.group(2)
    return line


def _standalone_labels(line: str):
    """Labels of a whole-line pill (bare or markdown-wrapped); ``None`` else."""
    candidate = line.strip()
    for _ in range(2):  # a bare tag, or one wrapped in ``**``/``__``
        match = _STANDALONE.match(candidate)
        if match is not None:
            return _labels(match.group(1))
        unwrapped = _strip_emphasis(candidate)
        if unwrapped == candidate:
            return None
        candidate = unwrapped.strip()
    return None


def _trailing_labels(line: str):
    """``(labels, start)`` for a pill tag at the end of a line; ``None`` else.

    ``start`` is the index in ``line`` (the cleaned line) where the tag begins,
    so the caller can keep the prose before it. A tag that sits inside an
    unbalanced inline-backtick span is never a pill.
    """
    match = _TRAILING.search(line)
    if match is None:
        return None
    prefix = line[: match.start()]
    if prefix.count("`") % 2 == 1:  # inside `inline code` — never a pill
        return None
    labels = _labels(match.group(1))
    if labels is None:
        return None
    return labels, match.start()


def split(text):
    """Return ``(clean_text, options)``; never raises.

    Every valid pill tag is removed; options come from the LAST valid one.
    Lines inside ``` fences are never pill lines. A tag on its own line is
    dropped whole; a tag trailing a prose line is cut off and the prose kept
    (right-stripped). No valid pill tag → the ORIGINAL ``text`` is returned
    unchanged with no options (line-ending normalization included). Non-str
    input is returned as-is (``(text, [])``).
    """
    if not isinstance(text, str):
        return text, []

    # Unicode line breaks first: a platform may hand us any of them.
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.replace("\u2028", "\n").replace("\u2029", "\n")

    kept: list[str] = []
    options: list[str] = []
    found = False
    fenced = False
    for line in normalized.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            kept.append(line)
            continue
        if fenced:
            kept.append(line)
            continue

        cleaned, origin = _clean(line)

        labels = _standalone_labels(cleaned)
        if labels is not None:
            found = True
            options = labels
            continue  # a valid pill line is removed whole

        trailing = _trailing_labels(cleaned)
        if trailing is not None:
            labels, start = trailing
            found = True
            options = labels
            prose = line[: origin[start]].rstrip(_BLANK)
            if prose.strip(_BLANK):
                kept.append(prose)
            continue  # the tag — and a stray trailing period — is removed

        kept.append(line)

    if not found:
        return text, []
    clean = "\n".join(kept)
    clean = re.sub(r"\n{3,}", "\n\n", clean)
    return clean.rstrip(), options
