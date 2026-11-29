"""THE MANIFEST, VIEWED (docs/SPEC_manifest_view.md) — the build ledger as code.

The mind keeps its build ledger in ``memory/MANIFEST.md``: one line per item,
written as ``key=value`` pairs. This pure module reads that file and turns it
into sections of items the Tower can show. Slice 1 reads and shows; Depart/Hold
pills and editing come later.

Everything here is pure and NEVER raises: bad input yields empty results.
"""

import re
from pathlib import Path

# A field: ``key=value`` where the key starts with a letter or underscore and
# the value is either a quoted string (quotes removed, spaces allowed) or a run
# of non-space characters.
_FIELD_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_-]*)=("[^"]*"|\S+)')


def parse(text):
    """Sections in file order, each ``{"title": str, "items": [dict]}``.

    A section starts at a line ``## <title>`` (title stripped). An item is a
    line that starts with ``- `` and contains ``id=``; its fields are every
    ``key=value`` pair. Other lines (prose, git lines, blanks) are ignored.
    Items before any section go to a section titled ``""``. Sections with no
    items are kept. Non-str input -> ``[]``. Never raises.
    """
    if not isinstance(text, str):
        return []
    try:
        sections = []
        current = None
        for line in text.splitlines():
            if line.startswith("## "):
                current = {"title": line[3:].strip(), "items": []}
                sections.append(current)
                continue
            if line.startswith("- ") and "id=" in line:
                if current is None:
                    current = {"title": "", "items": []}
                    sections.append(current)
                item = {}
                for m in _FIELD_RE.finditer(line):
                    key = m.group(1)
                    raw = m.group(2)
                    if raw.startswith('"') and raw.endswith('"'):
                        raw = raw[1:-1]
                    item[key] = raw
                current["items"].append(item)
        return sections
    except Exception:
        return []


def load(memory_dir):
    """Parse of ``<memory_dir>/MANIFEST.md``; missing or unreadable -> ``[]``."""
    try:
        path = Path(memory_dir) / "MANIFEST.md"
        text = path.read_text(encoding="utf-8")
        return parse(text)
    except Exception:
        return []


_EMPTY_LEDGER = "The build ledger is empty."
_MORE_TRAILER = "\u2026 more in the Tower: /manifest"
_WHAT_MAX = 80


def _cut_what(what):
    """A one-line ``what``: at most 80 chars, ellipsised when longer."""
    text = "" if what is None else str(what)
    if len(text) > _WHAT_MAX:
        return text[:_WHAT_MAX] + "\u2026"
    return text


def summary_text(sections, limit=1800):
    """The build ledger as a short, door-friendly text (never raises).

    Empty sections are skipped. A section whose lowercased title starts with
    ``done`` becomes ``Done: N``; every other section is ``**<title>**`` then
    one ``- <id> · <status or —> · <what>`` line per item. When everything does
    not fit in ``limit`` the tail is dropped and the text ends with the pointer
    line ``… more in the Tower: /manifest``. No items -> the empty ledger line.
    """
    try:
        if not isinstance(sections, list):
            return _EMPTY_LEDGER
        lines = []
        any_items = False
        for section in sections:
            if not isinstance(section, dict):
                continue
            items = section.get("items")
            if not isinstance(items, list) or not items:
                continue
            any_items = True
            title = section.get("title")
            title = "" if title is None else str(title)
            if title.strip().lower().startswith("done"):
                lines.append(f"Done: {len(items)}")
                continue
            lines.append(f"**{title}**")
            for item in items:
                if not isinstance(item, dict):
                    item = {}
                iid = item.get("id")
                iid = "?" if iid in (None, "") else str(iid)
                status = item.get("status")
                status = "\u2014" if status in (None, "") else str(status)
                lines.append(f"- {iid} \u00b7 {status} \u00b7 {_cut_what(item.get('what'))}")
        if not any_items:
            return _EMPTY_LEDGER
        text = "\n".join(lines)
        if len(text) <= limit:
            return text
        while lines and len("\n".join(lines + [_MORE_TRAILER])) > limit:
            lines.pop()
        return "\n".join(lines + [_MORE_TRAILER])
    except Exception:
        return _EMPTY_LEDGER
