r"""THE PILLS — ready-to-click options (docs/SPEC_pills.md P1).

One truth for every surface: a reply may end with a pill line

    [[options: Release | Fix | Go UI-2]]

Every surface removes that line and shows the labels as buttons; a tap sends
the label back as the user's own words. :func:`split` is the Python reference
grammar (the JS ``parsePills`` mirrors it exactly — the fixture
``tests/fixtures/pills_cases.json`` is the shared truth).

The grammar is deliberately forgiving about the seams a model and a delivery
platform introduce (docs/SPEC_pills_resilience.md §2): a pill block may sit on
its own line OR trailing at the end of a prose line, the keyword is
case-insensitive and may be written in any of the languages the mind answers in
(``options``, ``alternativ``, ``optionen``, ``選択肢``…), whitespace may pad the
brackets and the colon, markdown ``*``/``_`` emphasis (up to three markers)
around the tag and runs of sentence-ending punctuation (``. ! ? 。 ！ ？``) before or
after that emphasis are tolerated, fullwidth CJK delimiters (``［ ］ ： ｜``) and
markdown-escaped pipes ``\|`` are accepted, and invisible characters
(zero-width joiners, BOM, NBSP) plus Unicode line breaks are normalized before
matching. What it never forgives is the invariant: 1–4 non-empty labels, no
``[``, ``]`` or newline inside a label, and never inside a code fence or an
inline-backtick span — such text stays dead text, exactly as written.

Label LENGTH is not part of that invariant (2026-12-15). The mind is asked to
keep labels under ``_MAX_LABEL_LEN`` code points, but a longer one is still a
pill: a 121-character label had killed a whole line as dead text, the third
time a length cap did (40, 80, 120). What a button SHOWS is capped by
:func:`label_max` (``AEDELGARD_PILL_LABEL_MAX``, default 500), cut with an
ellipsis by :func:`shown`; Tower and Edge read the same number from the body.
Surfaces with a tighter limit of their own trim further (Discord: 79 + …).
A tap always sends the full label.
"""
from __future__ import annotations

import os
import re

_MAX_LABELS = 4
_MAX_LABEL_LEN = 120  # what the mind is ASKED to keep under; not enforced
_SHOWN_DEFAULT = 500  # what a button shows at most (AEDELGARD_PILL_LABEL_MAX)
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
_BODY = r"(?P<body>[^\[\]［］]*?)"
# The keyword, in the languages the mind answers in; the surrounding patterns
# compile this with ``re.IGNORECASE``. Longest form first so that ``valinnat``
# and ``valg`` are tried before their bare ``val`` prefix.
_KEYWORDS = (
    "options", "alternativ", "optionen", "opciones", "opzioni", "opções",
    "opties", "valinnat", "valg", "val", "選択肢", "选项", "選項", "선택지",
)
_KEYWORD = r"\s*(?:" + "|".join(sorted(_KEYWORDS, key=len, reverse=True)) + r")\s*"

# Sentence-ending marks, in any of the scripts a reply may close in. A run of
# them (``...``, ``!!``, ``?!``) is tolerated after the closing brackets and
# after a wrapping emphasis marker —
# and BEFORE a closing marker, because a model that emphasises the pill line
# often puts the period inside it (``*[[options: A | B]].*``).
_PUNCT = r"[.!?。！？]"
# Markdown emphasis (``*`` / ``_``, up to three markers).
_EMPHASIS_MARK = r"[*_]{1,3}"

# The tag itself: ``[[keyword: label | label]]`` with all its delimiter variants.
_TAG = _OPEN + _KEYWORD + _COLON + r"\s*" + _BODY + r"\s*" + _CLOSE

# A pill block on its own line (the candidate has already been stripped). It may
# be wrapped in emphasis and may carry trailing sentence punctuation.
_STANDALONE = re.compile(
    "^(?P<open>" + _EMPHASIS_MARK + r")?" + _TAG
    + r"\s*" + _PUNCT + r"*(?P<close>" + _EMPHASIS_MARK + r")?" + _PUNCT + r"*$",
    re.IGNORECASE,
)
# A pill block trailing at the END of a line: prose may precede it, and stray
# trailing punctuation is swallowed with it. The ``$`` anchor is what keeps
# mid-sentence documentation ("write [[options: A | B]] like this") intact.
_TRAILING = re.compile(_TAG + r"\s*" + _PUNCT + r"*\s*$", re.IGNORECASE)
# The same, wrapped in emphasis — the marker must touch the bracket (so prose
# bold such as ``**Done.** [[options: A]]`` is left alone) and the closing
# marker must be the one that opened it.
_TRAILING_EMPHASIZED = re.compile(
    r"(?P<emph>" + _EMPHASIS_MARK + r")" + _TAG
    + r"\s*" + _PUNCT + r"*(?P=emph)" + r"\s*" + _PUNCT + r"*\s*$",
    re.IGNORECASE,
)
# Markdown emphasis (``*`` / ``_``, up to three of them) wrapping a whole line,
# used only for the fallback unwrap of markers the tag patterns cannot balance
# (e.g. ``**_[[options: A]]_**``).
_EMPHASIS = re.compile(r"^([*_]{1,3})(.+?)([*_]{1,3})$")


def enabled() -> bool:
    """The kill switch: ``AEDELGARD_PILLS=0`` disables pills everywhere."""
    value = os.environ.get("AEDELGARD_PILLS", "").strip().lower()
    return value not in ("0", "false", "off")


def label_max() -> int:
    """Most code points a pill button SHOWS; ``AEDELGARD_PILL_LABEL_MAX``
    (a whole number >= 2) overrides the default of 500."""
    try:
        value = int(os.environ.get("AEDELGARD_PILL_LABEL_MAX", "").strip())
    except ValueError:
        return _SHOWN_DEFAULT
    return value if value >= 2 else _SHOWN_DEFAULT


def shown(label: str, limit: int | None = None) -> str:
    """The label as a button shows it: cut to ``limit`` code points with an
    ellipsis when longer. Display only; a tap sends the full label."""
    limit = label_max() if limit is None else limit
    return label if len(label) <= limit else label[: limit - 1] + "\u2026"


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

    A label over ``_MAX_LABEL_LEN`` is kept: length never makes a line dead.
    """
    labels = [part.strip() for part in re.split(_SEP, body)]
    if not 1 <= len(labels) <= _MAX_LABELS:
        return None
    kept: list[str] = []
    for label in labels:
        if not label:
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
    for _ in range(3):  # a bare tag, or one wrapped in ``**``/``__``/``***``
        match = _STANDALONE.match(candidate)
        if match is not None:
            opener, closer = match.group("open"), match.group("close")
            if opener and closer and opener != closer:
                return None  # ``*…_`` is not emphasis, it is a typo
            return _labels(match.group("body"))
        unwrapped = _strip_emphasis(candidate)
        if unwrapped == candidate:
            return None
        candidate = unwrapped.strip()
    return None


def _trailing_labels(line: str):
    """``(labels, start)`` for a pill tag at the end of a line; ``None`` else.

    ``start`` is the index in ``line`` (the cleaned line) where the tag begins
    (or where its wrapping emphasis marker begins), so the caller can keep the
    prose before it. A tag that sits inside an unbalanced inline-backtick span
    is never a pill.
    """
    match = _TRAILING.search(line)
    if match is None:  # a bare tag cannot end the line — try an emphasised one
        match = _TRAILING_EMPHASIZED.search(line)
    if match is None:
        return None
    prefix = line[: match.start()]
    if prefix.count("`") % 2 == 1:  # inside `inline code` — never a pill
        return None
    labels = _labels(match.group("body"))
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
