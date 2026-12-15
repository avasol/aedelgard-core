"""The Notarized Vault — Obsidian Markdown storage, SHA-256 seals, re-grapher.

Design (docs/SPEC_notarize_vault.md): a notarized document is a portable
Obsidian Markdown file at ``<data_root>/notarized/<heading_slug>/<doc_slug>.md``
holding three layers:

* **YAML frontmatter** — identity and lifecycle (`id`, `title`, `heading`,
  `slug`, `kind`, `status`, `notarized_at`, `sha256`, `tags`, `supersedes`,
  `superseded_by`, `related`, `backlinks`, `outgoing_links`).
* **Canonical body** — an Obsidian callout seal header plus the author's
  markdown. Its `sha256` seal covers exactly ``body.strip().encode("utf-8")``,
  so re-graphing the frontmatter or the footer can never break a seal, while
  any edit to the prose invalidates it (`verified: False`).
* **Managed graph footer** — the region between
  ``<!-- aedelgard:graph:start -->`` and ``<!-- aedelgard:graph:end -->``,
  rebuilt from the vault on every re-graph: outgoing links, backlinks,
  cross-corridor bridges and supersession lineage.

`regraph_vault` is deterministic and idempotent. It runs at the end of every
`notarize_document` call, rewrites only files whose bytes changed, keeps a
`<heading>/_index.md` Map of Content per corridor and `<vault>/_graph.json` in
sync — and never mutates a canonical body.

Alongside the vault lives a **detached seal registry** at
`<data_root>/config/.notarize_seals.json`, a plain `{document_id: sha256}` map
written on every notarize. A document only reads `verified: True` when its body,
its in-file frontmatter seal *and* that detached registry all agree, so
recomputing the frontmatter hash after editing the prose cannot forge a seal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path

log = logging.getLogger("aedelgard.notarize")

VAULT_DIR = "notarized"
CONFIG_DIR = "config"
SEAL_REGISTRY_NAME = ".notarize_seals.json"
DEFAULT_HEADING = "general"
LIFECYCLE_STATES = ("active", "proposed", "draft", "superseded")
GRAPH_START = "<!-- aedelgard:graph:start -->"
GRAPH_END = "<!-- aedelgard:graph:end -->"
MIN_MENTION_LEN = 4
MAX_SLUG_LEN = 80

FRONTMATTER_KEYS = (
    "id", "title", "heading", "slug", "kind", "status", "notarized_at",
    "sha256", "tags", "supersedes", "superseded_by", "related",
    "backlinks", "outgoing_links",
)

NOTARIZE_TOOL_DEFINITION = {
    "name": "notarize",
    "description": (
        "Seal a Mission document into the Obsidian notarization vault. The full "
        "canonical Markdown body is written to notarized/<heading>/<slug>.md "
        "with a SHA-256 seal, YAML frontmatter, a managed graph footer and a "
        "corridor Map of Content; the conversation tip is compacted to a vault "
        "pointer, so use read_file when you need the sealed text again."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "Document title (also the source of the slug).",
            },
            "body": {
                "type": "string",
                "description": ("Canonical Markdown body: Obsidian callouts, "
                                "[[wikilinks]], tables and code blocks."),
            },
            "heading": {
                "type": "string",
                "description": ("Compass corridor for the vault folder; defaults "
                                "to the active heading, then general."),
            },
            "kind": {
                "type": "string",
                "enum": ["note", "decision", "spec", "audit", "milestone", "brief"],
                "description": "Document kind (default note).",
            },
            "status": {
                "type": "string",
                "enum": ["active", "proposed", "draft"],
                "description": "Lifecycle state (default active).",
            },
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional extra tags.",
            },
            "supersedes": {
                "type": "string",
                "description": "Optional document id, slug, title or [[wikilink]] this one supersedes.",
            },
            "overwrite": {
                "type": "boolean",
                "description": ("Update a same-title document in place instead "
                                "of minting the next -vN version."),
            },
        },
        "required": ["title", "body"],
    },
}

_WIKILINK_RE = re.compile(r"\[\[([^\[\]|]+?)(?:\|([^\[\]]*))?\]\]")
_BARE_RE = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_. /-]*[A-Za-z0-9_-])?")
_NOT_BARE = frozenset(
    {"true", "false", "null", "yes", "no", "on", "off", "~", "none"}
)


# --------------------------------------------------------------------------
# Identity helpers
# --------------------------------------------------------------------------
def slugify(title) -> str:
    """Normalise a title into a stable document slug ("Triad Shell" -> "triad-shell")."""
    text = re.sub(r"[^a-z0-9]+", "-", str(title or "").strip().lower()).strip("-")
    text = text[:MAX_SLUG_LEN].strip("-")
    return text or "untitled"


def normalize_heading(heading=None, data_root=None) -> str:
    """Normalise a Compass heading to its corridor slug ("next-ui" -> "next_ui").

    Without an explicit heading the active corridor under ``data_root`` wins;
    when the compass carries no open corridor the heading is ``"general"``.
    """
    raw = str(heading or "").strip()
    if not raw and data_root is not None:
        raw = CompassStore(data_root).heading()
    if not raw:
        return DEFAULT_HEADING
    slug = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
    return slug or DEFAULT_HEADING


class CompassStore:
    """Read-only view of the corridors that live under one data root.

    The compass registry is `corridors.json` beside the palace dir; this class
    reads it without touching process globals so a vault operation always means
    the same heading for the same ``data_root``.
    """

    _CANDIDATES = (
        ("palace", "corridors.json"),
        ("corridors.json",),
        ("config", "corridors.json"),
    )

    def __init__(self, data_root):
        self.data_root = Path(data_root)

    def _paths(self):
        return [self.data_root.joinpath(*parts) for parts in self._CANDIDATES]

    def corridors(self) -> list:
        """Every corridor ever opened under this data root (newest last)."""
        for path in self._paths():
            try:
                if not path.is_file():
                    continue
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                log.warning("notarize: corridors unreadable at %s (%s)", path, exc)
                continue
            if isinstance(data, list):
                return [c for c in data if isinstance(c, dict)]
        return []

    def current(self):
        """The open corridor, or None when the compass is drifting."""
        for corridor in reversed(self.corridors()):
            if not corridor.get("closed_at"):
                return corridor
        return None

    def heading(self) -> str:
        """The active heading name (empty string when the compass is unset)."""
        corridor = self.current() or {}
        return str(corridor.get("name") or corridor.get("slug") or "")


# --------------------------------------------------------------------------
# Vault paths
# --------------------------------------------------------------------------
def vault_root(data_root) -> Path:
    """`<data_root>/notarized` — the Obsidian vault root."""
    return Path(data_root) / VAULT_DIR


def document_path(data_root, heading, slug) -> Path:
    """`<data_root>/notarized/<heading_slug>/<slug>.md`."""
    return vault_root(data_root) / normalize_heading(heading) / f"{slugify(slug)}.md"


# --------------------------------------------------------------------------
# Detached seal registry (seals live outside the vault the author can edit)
# --------------------------------------------------------------------------
def seal_registry_path(data_root) -> Path:
    """`<data_root>/config/.notarize_seals.json` — the detached `{id: sha256}` map."""
    return Path(data_root) / CONFIG_DIR / SEAL_REGISTRY_NAME


def load_seal_registry(data_root) -> dict:
    """The detached seal registry, empty when it is absent or unreadable."""
    path = seal_registry_path(data_root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("notarize: seal registry unreadable at %s (%s)", path, exc)
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): str(value) for key, value in data.items()}


def record_seal(data_root, doc_id, sha256) -> None:
    """Persist one `document_id -> sha256` binding in the detached seal registry."""
    registry = load_seal_registry(data_root)
    registry[str(doc_id)] = str(sha256)
    _write_if_changed(
        seal_registry_path(data_root),
        json.dumps(registry, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
    )


#: Pointers emitted by conversation-tip compaction. They are harness bookkeeping,
#: never canonical prose: a body that holds one is a stub, not a document.
COMPACTION_SENTINEL_MARKERS = (
    "[NOTARIZED ->",
    "[SCHEMATIC WRITTEN ->",
    "[SCHEMATIC ->",
    "[FILE WRITTEN ->",
    "[EDIT_FILE ",
)


def compaction_sentinel_in(text) -> str:
    """The first compaction sentinel marker found in `text` (``""`` when clean).

    I-062 — a body that *is* a bare pointer stub is rejected first, verbatim.
    Otherwise fenced code blocks and inline ``code spans`` are documentation,
    not prose: a doc may quote a sentinel between backticks or inside a fence
    and still pass, while an unquoted prose sentinel is still rejected.
    """
    haystack = "" if text is None else str(text)
    if _is_compaction_pointer(haystack):
        head = haystack.lstrip()
        for marker in COMPACTION_SENTINEL_MARKERS:
            if head.startswith(marker):
                return marker
    prose = strip_code_spans(haystack)
    for marker in COMPACTION_SENTINEL_MARKERS:
        if marker in prose:
            return marker
    return ""


def _is_compaction_pointer(value) -> bool:
    """True when `value` is already a compaction pointer rather than literal text."""
    return isinstance(value, str) and value.lstrip().startswith(COMPACTION_SENTINEL_MARKERS)


def seal_verdict(doc: dict) -> bool:
    """True only when body, in-file frontmatter seal and detached registry agree.

    F3 — the verdict fails CLOSED: a missing/empty detached registry binding
    reads `verified: False` (an absent registry can never vouch for a seal), and
    a body that is itself a compaction pointer is a stub whose canonical text
    lives on disk, so it is never a verified document.
    """
    body = doc.get("body") or ""
    if compaction_sentinel_in(body):
        return False
    in_file = _meta_text(doc.get("meta") or {}, "sha256")
    if not in_file or body_seal(body) != in_file:
        return False
    registered = str(doc.get("registered_seal") or "")
    return bool(registered) and registered == in_file


# --------------------------------------------------------------------------
# Frontmatter serialisation (deterministic, JSON-compatible scalars)
# --------------------------------------------------------------------------
def _dump_value(value) -> str:
    if isinstance(value, (list, tuple, set)):
        return json.dumps([str(v) for v in value], ensure_ascii=False)
    text = "" if value is None else str(value)
    if text and _BARE_RE.fullmatch(text) and text.lower() not in _NOT_BARE:
        return text
    return json.dumps(text, ensure_ascii=False)


def dump_frontmatter(meta: dict) -> str:
    """Serialise `meta` as a YAML frontmatter block (stable key order)."""
    lines = ["---"]
    seen = set()
    for key in FRONTMATTER_KEYS:
        if key in meta:
            lines.append(f"{key}: {_dump_value(meta[key])}")
            seen.add(key)
    for key in sorted(meta):
        if key not in seen:
            lines.append(f"{key}: {_dump_value(meta[key])}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def _parse_value(raw: str):
    text = raw.strip()
    if not text:
        return ""
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return text


def parse_frontmatter(text: str) -> dict:
    """Parse the simple `key: value` frontmatter this module writes."""
    meta = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, raw = line.partition(":")
        if not sep:
            continue
        meta[key.strip()] = _parse_value(raw)
    return meta


def _as_list(value) -> list:
    if isinstance(value, (list, tuple, set)):
        return [str(v) for v in value if str(v)]
    text = str(value or "").strip()
    return [text] if text else []


def _meta_text(meta: dict, key: str, default: str = "") -> str:
    value = meta.get(key)
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    if value is None:
        return default
    return str(value)


# --------------------------------------------------------------------------
# Document composition / parsing
# --------------------------------------------------------------------------
def body_seal(body: str) -> str:
    """SHA-256 over the normalised canonical body text (UTF-8)."""
    return hashlib.sha256((body or "").strip().encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def canonical_body(title: str, heading: str, kind: str, body: str, by: str = "") -> str:
    """The text the seal covers: a callout seal header plus the author's markdown.

    The header carries no hash of its own (that would be circular) — the seal is
    written into the frontmatter instead.
    """
    header = (
        f"> [!abstract] Notarized {kind or 'note'}: {title}\n"
        f"> Corridor `{heading}`{f' · {by}' if by else ''} · this canonical body is sealed by SHA-256.\n"
    )
    prose = (body or "").strip()
    return (f"{header}\n{prose}" if prose else header).strip() + "\n"


def provenance_line(by: str = "", source: str = "") -> str:
    """The sealed header's provenance clause ("by upload of `a.md`"), or ""."""
    return f"by {by}" + (f" of `{source}`" if source else "") if by else ""


_GRAPH_MARKER_LINES = frozenset({GRAPH_START, GRAPH_END})


def _standalone_marker_rows(lines: list, fenced_ok: bool = False) -> list:
    """`(index, marker)` for every standalone graph-marker line of `lines`.

    A marker must fill its whole line (`^...$`, no indent) and — unless
    `fenced_ok` — sit outside fenced code blocks (``` / ~~~).
    """
    rows, fenced = [], False
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fenced = not fenced
            continue
        if fenced and not fenced_ok:
            continue
        clean = line.rstrip()
        if clean in _GRAPH_MARKER_LINES:
            rows.append((index, clean))
    return rows


def _anchored_pair_start(lines: list, markers: list) -> int:
    """Index of the marker opening the trailing start/end pair, else -1."""
    if not markers or markers[-1][1] != GRAPH_END:
        return -1
    if any(line.strip() for line in lines[markers[-1][0] + 1:]):
        return -1
    depth = 0
    for index, marker in reversed(markers[:-1]):
        if marker == GRAPH_END:
            depth += 1
        elif depth:
            depth -= 1
        else:
            return index
    return -1


def _trailing_footer_line(lines: list) -> int:
    """Index of the standalone GRAPH_START opening the trailing graph footer.

    Only an *anchored* pair counts: a standalone ``<!-- aedelgard:graph:start -->``
    line matched by `^...$` (no indent, nothing else on the line) paired with a
    standalone end marker, with nothing but blank lines after it, and both outside
    fenced code blocks. An inline mention in prose or a sample inside a fence can
    therefore never split — let alone truncate — the canonical body. The
    fence-blind retry only matters when a body leaves a fence open: the managed
    footer then still splits off, so the seal can never die of an unbalanced fence.
    """
    for fenced_ok in (False, True):
        start = _anchored_pair_start(lines, _standalone_marker_rows(lines, fenced_ok))
        if start >= 0:
            return start
    return -1


def split_document(raw: str):
    """Return `(meta, canonical_body, footer)` or None when not a vault file.

    I-062 — the managed footer is split off only when it is the anchored trailing
    graph-marker pair, so prose that mentions the markers (inline, or inside a
    fenced example) survives every re-graph and keeps the body seal intact.
    """
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 3)
    if end < 0:
        return None
    meta = parse_frontmatter(text[4:end])
    rest = text[end + 5:]
    lines = rest.split("\n")
    start = _trailing_footer_line(lines)
    if start < 0:
        return meta, rest.strip(), ""
    return meta, "\n".join(lines[:start]).strip(), "\n".join(lines[start:]).strip()


def compose_document(meta: dict, body: str, footer: str = "") -> str:
    """Frontmatter + untouched canonical body + managed graph footer."""
    parts = [dump_frontmatter(meta), "", (body or "").strip(), ""]
    if (footer or "").strip():
        parts += [(footer or "").strip(), ""]
    return "\n".join(parts)


def _write_if_changed(path: Path, text: str) -> bool:
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def read_document(path: Path, registry=None):
    """Parse one vault file into a document record, or None when unreadable.

    `registry` is the detached `{id: sha256}` seal map, so a record's `verified`
    flag already covers both the in-file seal and the registry binding.
    """
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log.warning("notarize: cannot read %s (%s)", path, exc)
        return None
    parsed = split_document(raw)
    if parsed is None:
        return None
    meta, body, footer = parsed
    heading = normalize_heading(_meta_text(meta, "heading") or path.parent.name)
    slug = slugify(_meta_text(meta, "slug") or path.stem)
    title = _meta_text(meta, "title") or slug.replace("-", " ").title()
    meta.update({
        "id": _meta_text(meta, "id") or f"{heading}/{slug}",
        "title": title,
        "heading": heading,
        "slug": slug,
        "kind": _meta_text(meta, "kind") or "note",
        "status": _meta_text(meta, "status") or "active",
        "tags": _as_list(meta.get("tags")),
    })
    doc = {
        "id": meta["id"],
        "heading": heading,
        "slug": slug,
        "title": title,
        "meta": meta,
        "body": body,
        "footer": footer,
        "path": path,
        "registered_seal": str((registry or {}).get(meta["id"], "")),
    }
    doc["verified"] = seal_verdict(doc)
    return doc


def load_documents(data_root) -> dict:
    """Every notarized document in the vault, keyed by stable document id."""
    docs = {}
    root = vault_root(data_root)
    if not root.is_dir():
        return docs
    registry = load_seal_registry(data_root)
    for path in sorted(root.rglob("*.md")):
        if path.name.startswith("_"):
            continue
        doc = read_document(path, registry)
        if doc is not None:
            docs[doc["id"]] = doc
    return docs


# --------------------------------------------------------------------------
# Link discovery (explicit wikilinks + retroactive title/slug mentions)
# --------------------------------------------------------------------------
def strip_code_fences(markdown: str) -> str:
    """Drop fenced code blocks so prose scans never match sample snippets."""
    kept, fenced = [], False
    for line in (markdown or "").splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fenced = not fenced
            continue
        if not fenced:
            kept.append(line)
    return "\n".join(kept)


_INLINE_CODE_RE = re.compile(r"`+[^`\n]*`+")


def strip_inline_code(markdown: str) -> str:
    """Drop `inline code spans` so prose scans never match a quoted sample."""
    return _INLINE_CODE_RE.sub("", markdown or "")


def strip_code_spans(markdown: str) -> str:
    """The prose-only view of `markdown`: no fenced blocks, no inline code spans."""
    return strip_inline_code(strip_code_fences(markdown))


def wikilink_targets(markdown: str) -> list:
    """Every `[[target]]` / `[[target|alias]]` target in `markdown`, in order."""
    return [
        match.group(1).strip()
        for match in _WIKILINK_RE.finditer(markdown or "")
        if match.group(1).strip()
    ]


def link_index(docs: dict) -> dict:
    """Case-folded lookup: id, slug, title and heading/slug -> document id."""
    index = {}
    for doc_id in sorted(docs):
        doc = docs[doc_id]
        index.setdefault(doc_id.lower(), doc_id)
        index.setdefault(f"{doc['heading']}/{doc['slug']}".lower(), doc_id)
        index.setdefault(str(doc["slug"]).lower(), doc_id)
        index.setdefault(str(doc["title"]).lower(), doc_id)
    return index


def resolve_doc(target, index: dict):
    """Resolve a link target (id, slug, title or `[[wikilink]]`) to a doc id."""
    key = str(target or "").strip().strip("[]").split("|")[0].strip().lower()
    if not key:
        return None
    return index.get(key)


def mentions_title(body: str, other: dict) -> bool:
    """True when `body` names `other` by title or slug (whole word, 4+ chars)."""
    plain = strip_code_fences(body).lower()
    if not plain:
        return False
    for term in (str(other["title"]).lower(), str(other["slug"]).lower()):
        if len(term) < MIN_MENTION_LEN:
            continue
        pattern = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])"
        if re.search(pattern, plain):
            return True
    return False


def _edge_kind(source: dict, target: dict, explicit: bool) -> str:
    if source["heading"] != target["heading"]:
        return "cross_corridor"
    return "explicit" if explicit else "concept"


def supersedes_target(doc: dict, index: dict):
    """The doc id this document declares it supersedes (or None)."""
    raw = doc["meta"].get("supersedes")
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    target = resolve_doc(raw, index)
    return None if target == doc["id"] else target


def _explicit_targets(body: str, index: dict) -> set:
    found = set()
    for target in wikilink_targets(body):
        resolved = resolve_doc(target, index)
        if resolved:
            found.add(resolved)
    return found


def build_edges(docs: dict) -> list:
    """Every directed vault edge: prose links, mentions and supersession."""
    index = link_index(docs)
    edges, seen = [], set()

    def _add(source: str, target: str, kind: str) -> None:
        if source == target or target not in docs or (source, target) in seen:
            return
        seen.add((source, target))
        edges.append({"source": source, "target": target, "kind": kind})

    for source_id in sorted(docs):
        doc = docs[source_id]
        explicit = _explicit_targets(doc["body"], index)
        for target_id in sorted(docs):
            if target_id == source_id:
                continue
            if target_id not in explicit and not mentions_title(doc["body"], docs[target_id]):
                continue
            _add(source_id, target_id, _edge_kind(doc, docs[target_id], target_id in explicit))
    for source_id in sorted(docs):
        target_id = supersedes_target(docs[source_id], index)
        if target_id:
            _add(source_id, target_id, "supersedes")
    return sorted(edges, key=lambda e: (e["source"], e["target"], e["kind"]))


def doc_links(docs: dict, edges: list) -> dict:
    """Per-document outgoing/backlink id sets derived from the edge list."""
    links = {doc_id: {"outgoing": set(), "backlinks": set()} for doc_id in docs}
    for edge in edges:
        links[edge["source"]]["outgoing"].add(edge["target"])
        links[edge["target"]]["backlinks"].add(edge["source"])
    return links


def edge_kinds(edges: list) -> dict:
    """Map `(source, target)` to its edge kind (first writer wins)."""
    kinds = {}
    for edge in edges:
        kinds.setdefault((edge["source"], edge["target"]), edge["kind"])
    return kinds


# --------------------------------------------------------------------------
# Supersession propagation
# --------------------------------------------------------------------------
def wikilink(doc: dict) -> str:
    """The Obsidian link a vault reference always uses: `[[id|Title]]`."""
    return f"[[{doc['id']}|{doc['title']}]]"


def apply_supersession(docs: dict) -> set:
    """Mark superseded documents and point them forward to their successor."""
    index = link_index(docs)
    claimed = {}
    for doc_id in sorted(docs):
        target = supersedes_target(docs[doc_id], index)
        if target:
            claimed.setdefault(target, doc_id)
    changed = set()
    for doc_id, doc in docs.items():
        meta = doc["meta"]
        status = _meta_text(meta, "status") or "active"
        if doc_id in claimed:
            wanted = ("superseded", wikilink(docs[claimed[doc_id]]))
        elif status == "superseded":
            wanted = ("active", "")
        else:
            continue
        if status != wanted[0] or _meta_text(meta, "superseded_by") != wanted[1]:
            meta["status"], meta["superseded_by"] = wanted
            changed.add(doc_id)
    return changed


# --------------------------------------------------------------------------
# Managed graph footer + per-heading Map of Content
# --------------------------------------------------------------------------
def _lineage_lines(doc: dict, docs: dict, kinds: dict) -> list:
    lines = []
    superseded_by = _meta_text(doc["meta"], "superseded_by")
    if superseded_by:
        lines.append(f"- Superseded by {superseded_by}")
    for source, target in sorted(kinds):
        if kinds[(source, target)] == "supersedes" and source == doc["id"] and target in docs:
            lines.append(f"- Supersedes {wikilink(docs[target])}")
    return lines


def _link_lines(doc: dict, docs: dict, target_ids: list, kinds: dict, keyed_by_source: bool) -> list:
    lines = []
    for target_id in target_ids:
        kind = kinds.get((doc["id"], target_id) if keyed_by_source else (target_id, doc["id"]))
        lines.append(f"- {wikilink(docs[target_id])} · `{kind or 'concept'}`")
    return lines


def render_footer(doc: dict, docs: dict, links: dict, kinds: dict) -> str:
    """Rebuild the managed `## Graph & Backlinks` footer for one document."""
    doc_id = doc["id"]
    outgoing = sorted(t for t in links[doc_id]["outgoing"] if t in docs)
    backlinks = sorted(t for t in links[doc_id]["backlinks"] if t in docs)
    bridges = [t for t in outgoing if docs[t]["heading"] != doc["heading"]]
    lines = [GRAPH_START, "## Graph & Backlinks", ""]
    if outgoing:
        lines += ["**Links out**", ""] + _link_lines(doc, docs, outgoing, kinds, True) + [""]
    if backlinks:
        lines += ["**Referenced by**", ""] + _link_lines(doc, docs, backlinks, kinds, False) + [""]
    if bridges:
        lines += ["**Cross-corridor bridges**", ""]
        lines += [f"- {wikilink(docs[t])} · corridor `{docs[t]['heading']}`" for t in bridges]
        lines.append("")
    lineage = _lineage_lines(doc, docs, kinds)
    if lineage:
        lines += ["**Lineage**", ""] + lineage + [""]
    lines += ["_Auto-maintained by the vault re-grapher — rebuilt on every notarize._", GRAPH_END]
    return "\n".join(lines) + "\n"


def _index_entries(group: list, links: dict) -> list:
    lines = []
    for doc in group:
        seal = _meta_text(doc["meta"], "sha256")[:12]
        haystack = links.get(doc["id"], {"outgoing": set(), "backlinks": set()})
        degree = len(haystack["outgoing"]) + len(haystack["backlinks"])
        kind = _meta_text(doc["meta"], "kind") or "note"
        lines.append(f"- {wikilink(doc)} · kind `{kind}` · seal `{seal}` · links {degree}")
    return lines


def render_index(heading: str, group: list, links: dict) -> str:
    """The corridor Map of Content: no notarized document is an orphan node."""
    active = [d for d in group if (_meta_text(d["meta"], "status") or "active") != "superseded"]
    retired = [d for d in group if (_meta_text(d["meta"], "status") or "active") == "superseded"]
    lines = [
        f"# {heading.replace('_', ' ').title()} — Map of Content",
        "",
        f"_{len(group)} notarized document(s) in corridor `{heading}`._",
        "",
    ]
    for label, section in (("Active", active), ("Superseded", retired)):
        if section:
            lines += [f"## {label}", ""] + _index_entries(section, links) + [""]
    return "\n".join(lines).rstrip() + "\n"


def write_indexes(data_root, docs: dict, links: dict) -> int:
    """Regenerate `<heading>/_index.md` for every corridor that holds documents."""
    by_heading = {}
    for doc in docs.values():
        by_heading.setdefault(doc["heading"], []).append(doc)
    written = 0
    for heading in sorted(by_heading):
        group = sorted(by_heading[heading], key=lambda d: d["id"])
        path = vault_root(data_root) / heading / "_index.md"
        if _write_if_changed(path, render_index(heading, group, links)):
            written += 1
    return written


def write_documents(docs: dict, links: dict, kinds: dict) -> int:
    """Rewrite frontmatter (related/backlink metadata) and footers in place."""
    written = 0
    for doc_id in sorted(docs):
        doc = docs[doc_id]
        doc["meta"]["related"] = sorted(links[doc_id]["outgoing"] | links[doc_id]["backlinks"])
        doc["meta"]["backlinks"] = sorted(links[doc_id]["backlinks"])
        doc["meta"]["outgoing_links"] = sorted(links[doc_id]["outgoing"])
        footer = render_footer(doc, docs, links, kinds)
        if _write_if_changed(doc["path"], compose_document(doc["meta"], doc["body"], footer)):
            doc["footer"] = footer
            written += 1
    return written


# --------------------------------------------------------------------------
# Vault payload (graph cache, list filters, stats)
# --------------------------------------------------------------------------
def doc_summary(doc: dict, links: dict) -> dict:
    """The reader-facing view of one document, including live seal verification."""
    doc_id = doc["id"]
    meta = doc["meta"]
    ids = links.get(doc_id) or {"outgoing": set(), "backlinks": set()}
    return {
        "ok": True,
        "id": doc_id,
        "title": _meta_text(meta, "title") or doc["title"],
        "heading": doc["heading"],
        "slug": doc["slug"],
        "kind": _meta_text(meta, "kind") or "note",
        "status": _meta_text(meta, "status") or "active",
        "notarized_at": _meta_text(meta, "notarized_at") or None,
        "by": _meta_text(meta, "by") or None,
        "source": _meta_text(meta, "source") or None,
        "sha256": _meta_text(meta, "sha256"),
        "verified": seal_verdict(doc),
        "tags": _as_list(meta.get("tags")),
        "supersedes": _meta_text(meta, "supersedes") or None,
        "superseded_by": _meta_text(meta, "superseded_by") or None,
        "related": sorted(ids["outgoing"] | ids["backlinks"]),
        "backlinks": sorted(ids["backlinks"]),
        "outgoing_links": sorted(ids["outgoing"]),
        "body_markdown": doc["body"],
    }


def heading_folders(docs: dict, active: str) -> list:
    """Corridor folders with document counts, flagging the active heading."""
    counts = {}
    for doc in docs.values():
        counts[doc["heading"]] = counts.get(doc["heading"], 0) + 1
    return [{"slug": h, "count": counts[h], "active": h == active} for h in sorted(counts)]


def selected_heading(heading, active: str, docs: dict) -> str:
    """Resolve the corridor filter; `"all"` means every corridor at once."""
    requested = str(heading or "").strip().lower()
    known = {doc["heading"] for doc in docs.values()}
    if requested == "all":
        return "all"
    if requested:
        corridor = normalize_heading(requested)
        return corridor if corridor in known else "all"
    return active if active in known else "all"


def vault_payload(docs: dict, edges: list, links: dict, active: str,
                  selected: str, regraphed: int = 0) -> dict:
    """The deterministic vault payload shared by list_vault and regraph_vault."""
    ordered = sorted(docs, key=lambda d: (docs[d]["heading"], docs[d]["slug"]))
    nodes = [doc_summary(docs[d], links) for d in ordered]
    documents = nodes if selected in ("", "all") else [n for n in nodes if n["heading"] == selected]
    stats = {
        "total_docs": len(nodes),
        "total_edges": len(edges),
        "cross_corridor_edges": sum(1 for e in edges if e["kind"] == "cross_corridor"),
        "superseded_count": sum(1 for n in nodes if n["status"] == "superseded"),
        "regraphed_files": regraphed,
    }
    return {
        "ok": True,
        "active_heading": active,
        "selected_heading": selected,
        "heading": selected,
        "fallback": selected == "all",
        "headings": heading_folders(docs, active),
        "nodes": nodes,
        "documents": documents,
        "edges": edges,
        "stats": stats,
    }


def active_heading(data_root) -> str:
    """The corridor slug of the currently open Compass heading."""
    return normalize_heading(None, data_root)


def write_graph_cache(data_root, payload: dict) -> None:
    """Persist `<vault>/_graph.json` (bodies stripped — the cache is a map)."""
    nodes = [{k: v for k, v in node.items() if k != "body_markdown"} for node in payload["nodes"]]
    cache = {
        "nodes": nodes,
        "edges": payload["edges"],
        "headings": payload["headings"],
        "active_heading": payload["active_heading"],
        "selected_heading": payload["selected_heading"],
        "stats": payload["stats"],
    }
    text = json.dumps(cache, indent=2, ensure_ascii=False) + "\n"
    _write_if_changed(vault_root(data_root) / "_graph.json", text)


def _cached_regraphed(data_root) -> int:
    path = vault_root(data_root) / "_graph.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int((data.get("stats") or {}).get("regraphed_files") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
def regraph_vault(data_root) -> dict:
    """Re-graph the whole vault deterministically and refresh the MOC + cache."""
    root = vault_root(data_root)
    root.mkdir(parents=True, exist_ok=True)
    docs = load_documents(data_root)
    apply_supersession(docs)
    edges = build_edges(docs)
    links = doc_links(docs, edges)
    kinds = edge_kinds(edges)
    written = write_documents(docs, links, kinds)
    written += write_indexes(data_root, docs, links)
    payload = vault_payload(docs, edges, links, active_heading(data_root), "all", written)
    write_graph_cache(data_root, payload)
    return payload


def merged_tags(tags, heading: str, kind: str) -> list:
    """Default vault tags (corridor and kind) followed by the author's tags."""
    out = ["notarized", f"heading/{heading}", f"kind/{kind or 'note'}"]
    for tag in tags or []:
        text = str(tag).strip()
        if text and text not in out:
            out.append(text)
    return out


def lifecycle_status(status) -> str:
    """Normalise a requested lifecycle state; anything unknown reads `active`."""
    text = str(status or "").strip().lower()
    return text if text in LIFECYCLE_STATES else "active"


def next_version_slug(data_root, corridor, base_slug) -> tuple:
    """`(next_slug, previous_slug)` for a same-title write that must not clobber.

    A corridor's versions are `base_slug`, `base_slug-v2`, `base_slug-v3`, ...;
    a new same-title document mints the next free `-vN` slug and points its
    lineage at the highest version already on disk.
    """
    previous, n = base_slug, 2
    while document_path(data_root, corridor, f"{base_slug}-v{n}").exists():
        previous = f"{base_slug}-v{n}"
        n += 1
    return f"{base_slug}-v{n}", previous


def notarize_document(data_root, title, heading=None, kind="note", body="",
                      tags=None, supersedes=None, status="active",
                      overwrite=False, by="", source="", regraph=True) -> dict:
    """Seal a document into the vault, then re-graph every corridor.

    A same-title write never clobbers an existing file: unless `overwrite` is
    explicitly set, the next free `-vN` slug is minted and it supersedes the
    previous version automatically. `status` records the lifecycle state
    (`active`, `proposed`, `draft`), every write refreshes the detached seal
    registry, and `by`/`source` (who wrote it, which file) sit under the seal.
    `regraph=False` lets a batch (uploads) re-graph once at the end.

    A body carrying a compaction sentinel (I-060) raises `ValueError` before
    anything touches disk: a pointer is harness bookkeeping, never prose.
    """
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("a notarized document needs a title")
    sentinel = compaction_sentinel_in(body)
    if sentinel:
        # I-060: never seal a compaction pointer as if it were prose — the model
        # imitating its own sentinel would otherwise brick the canonical text.
        raise ValueError(
            f"refusing to notarize: the body contains the compaction sentinel "
            f"{sentinel!r}, which is a harness pointer, not document text. Re-read "
            "the source and supply the full literal body."
        )
    corridor = normalize_heading(heading, data_root)
    base_slug = slugify(clean_title)
    declared = str(supersedes or "").strip()
    slug, versioned_from = base_slug, ""
    if not overwrite and document_path(data_root, corridor, base_slug).exists():
        slug, versioned_from = next_version_slug(data_root, corridor, base_slug)
    kind_slug = str(kind or "note").strip() or "note"
    canonical = canonical_body(clean_title, corridor, kind_slug, body, provenance_line(by, source))
    meta = {
        "id": f"{corridor}/{slug}",
        "title": clean_title,
        "heading": corridor,
        "slug": slug,
        "kind": kind_slug,
        "status": lifecycle_status(status),
        "notarized_at": _now(),
        "sha256": body_seal(canonical),
        "tags": merged_tags(tags, corridor, kind_slug),
        "supersedes": declared or (f"{corridor}/{versioned_from}" if versioned_from else ""),
        "superseded_by": "",
        "related": [],
        "backlinks": [],
        "outgoing_links": [],
        **{k: v for k, v in (("by", by), ("source", source)) if v},
    }
    path = document_path(data_root, corridor, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(compose_document(meta, canonical, ""), encoding="utf-8")
    record_seal(data_root, meta["id"], meta["sha256"])
    payload = regraph_vault(data_root) if regraph else None
    return {
        "ok": True,
        "id": meta["id"],
        "path": str(path),
        "document": get_notarized_document(data_root, corridor, slug),
        "vault": payload,
    }


def _split_reference(heading, slug) -> tuple:
    """Accept either `(heading, slug)` or a single `heading/slug` reference."""
    if slug:
        return normalize_heading(heading), slugify(slug)
    text = str(heading or "").strip()
    if "/" in text:
        corridor, _, name = text.partition("/")
        return normalize_heading(corridor), slugify(name)
    return normalize_heading(heading), ""


def _find_document(docs: dict, corridor: str, name: str):
    if name:
        found = docs.get(f"{corridor}/{name}")
        if found is not None:
            return found
        for doc in docs.values():
            if doc["slug"] == name:
                return doc
    return None


def get_notarized_document(data_root, heading=None, slug=None):
    """Read one document with a live SHA-256 verdict and its graph neighbours."""
    corridor, name = _split_reference(heading, slug)
    docs = load_documents(data_root)
    edges = build_edges(docs)
    links = doc_links(docs, edges)
    doc = _find_document(docs, corridor, name)
    if doc is None:
        return None
    summary = doc_summary(doc, links)
    summary["graph"] = {
        "footer": doc["footer"],
        "outgoing": summary["outgoing_links"],
        "backlinks": summary["backlinks"],
    }
    summary["path"] = str(doc["path"])
    # `body` is the canonical text alias the tool result and tower reader use;
    # it lives only on this single-document view, never in the graph cache.
    summary["body"] = doc["body"]
    return summary


def list_vault(data_root, heading=None) -> dict:
    """The vault graph, corridor folders, documents and stats for one filter."""
    docs = load_documents(data_root)
    edges = build_edges(docs)
    links = doc_links(docs, edges)
    active = active_heading(data_root)
    return vault_payload(
        docs, edges, links, active,
        selected_heading(heading, active, docs), _cached_regraphed(data_root),
    )


# --------------------------------------------------------------------------
# First-class `notarize` tool + immediate tip compaction
# --------------------------------------------------------------------------
_PATH_IN_RESULT_RE = re.compile(r"(notarized/[^\s·|]+?\.md)")
_SEAL_IN_RESULT_RE = re.compile(r"sha256[=:]\s*([0-9a-f]{64})")


def _tool_data_root(data_root) -> Path:
    """The data root for a tool call: explicit argument, env, then cwd."""
    return Path(data_root or os.environ.get("AEDELGARD_DATA_DIR") or ".").expanduser()


def _tool_tags(tags) -> list:
    """Normalise tool tags from a list or a comma-separated string."""
    if isinstance(tags, str):
        return [t.strip() for t in tags.split(",") if t.strip()]
    return [str(t).strip() for t in (tags or []) if str(t).strip()]


def _notarize_summary(doc: dict, regraphed: int) -> str:
    """The deterministic single-line result of one successful `notarize` call."""
    path = f"{VAULT_DIR}/{doc['heading']}/{doc['slug']}.md"
    parts = [
        f"Sealed Mission document {doc['id']} -> {path}",
        f"kind `{doc['kind']}`",
        f"status `{doc['status']}`",
        f"sha256={doc['sha256']}",
    ]
    if doc.get("supersedes"):
        parts.append(f"supersedes {doc['supersedes']}")
    parts.append(f"regraphed {regraphed} file(s)")
    return " · ".join(parts)


def execute_notarize_tool(inputs, data_root=None) -> str:
    """Execute the `notarize` tool in-process; ValueError becomes an Error string."""
    data = inputs if isinstance(inputs, dict) else {}
    try:
        result = notarize_document(
            _tool_data_root(data_root),
            data.get("title", ""),
            heading=data.get("heading") or None,
            kind=data.get("kind") or "note",
            body=data.get("body", ""),
            tags=_tool_tags(data.get("tags")),
            supersedes=data.get("supersedes") or None,
            status=data.get("status") or "active",
            overwrite=bool(data.get("overwrite")), by="mind",
        )
    except ValueError as exc:
        return f"Error: {exc}"
    stats = (result.get("vault") or {}).get("stats") or {}
    return _notarize_summary(result.get("document") or {}, int(stats.get("regraphed_files") or 0))


def _is_schematic_path(path) -> bool:
    """True for an embedded vector schematic: .svg, *schematic*.html, *diagram*.html."""
    name = str(path or "").strip().lower()
    if name.endswith(".svg"):
        return True
    return name.endswith(".html") and ("schematic" in name or "diagram" in name)


def _notarized_pointer(result) -> str:
    """The compact vault pointer for a successfully sealed document."""
    text = str(result or "")
    path = _PATH_IN_RESULT_RE.search(text)
    seal = _SEAL_IN_RESULT_RE.search(text)
    if not path or not seal:
        return ""
    return (f"[NOTARIZED -> {path.group(1)} | sha256: {seal.group(1)} — "
            "canonical text sealed in vault; use read_file to inspect]")


def _schematic_pointer(path, content) -> str:
    """The compact on-disk pointer for a successfully written schematic."""
    size = len(str(content or "").encode("utf-8"))
    return (f"[SCHEMATIC WRITTEN -> {path} ({size} bytes) — canonical schematic "
            "on disk; use read_file to inspect]")


def _compaction_block(assistant_content, tool_id):
    """The assistant `tool_use` dict matching `tool_id`, or None."""
    if not isinstance(assistant_content, list):
        return None
    for block in assistant_content:
        if isinstance(block, dict) and block.get("type") == "tool_use" \
                and block.get("id") == tool_id:
            return block
    return None


EDIT_FILE_COMPACT_THRESHOLD = 1024


def _edit_file_pointer(path: str, field: str, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return f"[EDIT_FILE {field} -> {path} ({len(text)} chars, sha256:{digest}) — use read_file]"


def _is_edit_file_pointer(value) -> bool:
    """True when `value` is already a compaction pointer, not literal file text."""
    return _is_compaction_pointer(value)


def _compact_edit_file_inputs(inputs: dict) -> bool:
    """Rewrite a large `edit_file` input pair into read_file pointers; True if mutated."""
    old_s, new_s = inputs.get("old_str"), inputs.get("new_str")
    if not (isinstance(old_s, str) and isinstance(new_s, str)):
        return False
    if _is_edit_file_pointer(old_s) or _is_edit_file_pointer(new_s):
        return False
    if len(old_s) + len(new_s) < EDIT_FILE_COMPACT_THRESHOLD:
        return False
    path = str(inputs.get("path") or "")
    inputs["old_str"] = _edit_file_pointer(path, "old_str", old_s)
    inputs["new_str"] = _edit_file_pointer(path, "new_str", new_s)
    return True


def _compact_notarize_inputs(inputs: dict, result) -> bool:
    """Rewrite a sealed `notarize` body into its vault pointer; True if mutated."""
    if _is_compaction_pointer(inputs.get("body")):
        return False
    pointer = _notarized_pointer(result)
    if not pointer:
        return False
    inputs["body"] = pointer
    return True


def _compact_schematic_inputs(inputs: dict) -> bool:
    """Rewrite a written schematic's content into its on-disk pointer; True if mutated."""
    content = inputs.get("content")
    if not isinstance(content, str) or not content.strip():
        return False
    if _is_compaction_pointer(content):
        return False
    inputs["content"] = _schematic_pointer(inputs.get("path"), content)
    return True


def _file_written_pointer(path, content: str) -> str:
    """The compact on-disk pointer for a successfully written file of any kind."""
    data = content.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()[:8]
    return (f"[FILE WRITTEN -> {path} ({len(data)} bytes, sha256:{digest}) — "
            "canonical content on disk; use read_file to inspect]")


def _compact_write_file_inputs(inputs: dict, result) -> bool:
    """Rewrite a large written file's content into its on-disk pointer; True if mutated.

    Only write_file's own success line ("Written N bytes to ...") proves the
    text reached disk: any other result — blocked, refused, timed out — keeps
    the verbatim content. Small writes stay verbatim too (nothing to save).
    """
    content = inputs.get("content")
    if not isinstance(content, str) or _is_compaction_pointer(content):
        return False
    if len(content) < EDIT_FILE_COMPACT_THRESHOLD:
        return False
    if not (isinstance(result, str) and result.startswith("Written ")):
        return False
    inputs["content"] = _file_written_pointer(inputs.get("path"), content)
    return True


def _is_batched_tool_use(assistant_content) -> bool:
    """True when one assistant message carries several `tool_use` calls at once.

    A batch is a true mid-cascade: the model still has sibling calls in flight in
    this very message, so a pointer left in the context is far likelier to be
    imitated as literal input text on the next call.
    """
    if not isinstance(assistant_content, list):
        return False
    blocks = [b for b in assistant_content
              if isinstance(b, dict) and b.get("type") == "tool_use"]
    return len(blocks) > 1


def compact_notarized_tool_use(assistant_content, tool_id, tool_name, result, ok, *,
                               defer_edit_file: bool = False) -> None:
    """Compact a successful notarize, write_file, or large edit_file tool_use.

    Failed or blocked calls are left untouched so unsealed draft text is never
    lost. Any provider `thought_signature` on a mutated block is popped for
    Gemini replay safety.

    `defer_edit_file=True` (the mid-cascade call) leaves the block verbatim so
    the model cannot imitate the pointer sentinel as literal input text: every
    `edit_file` and every non-schematic `write_file` defers, and inside a batched assistant message — several
    `tool_use` calls in flight — `notarize` and schematic `write_file` bodies
    defer as well (I-060). A single-call message still compacts at the tip, so
    the turn's context shrinks immediately. Everything deferred here is compacted
    after the turn by `compact_turn_edit_file_tool_uses`.
    """
    if not ok:
        return
    block = _compaction_block(assistant_content, tool_id)
    inputs = block.get("input") if block else None
    if not isinstance(inputs, dict):
        return
    plain_write = tool_name == "write_file" and not _is_schematic_path(inputs.get("path"))
    if defer_edit_file and (tool_name == "edit_file" or plain_write
                            or _is_batched_tool_use(assistant_content)):
        return
    if tool_name == "notarize":
        if not _compact_notarize_inputs(inputs, result):
            return
    elif plain_write:
        if not _compact_write_file_inputs(inputs, result):
            return
    elif tool_name == "write_file":
        if not _compact_schematic_inputs(inputs):
            return
    elif tool_name == "edit_file":
        if isinstance(result, str) and result.lstrip().startswith(("[error]", "[BLOCKED]")):
            return
        if not _compact_edit_file_inputs(inputs):
            return
    else:
        return
    block.pop("thought_signature", None)


def _tool_result_text(result) -> str:
    """Flatten one `tool_result` payload (str, content-block list or dict) to text."""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        return _tool_result_text(result.get("content"))
    if isinstance(result, list):
        return "\n".join(_tool_result_text(item) for item in result)
    return "" if result is None else str(result)


def _tool_results_by_id(messages, start_idx: int) -> dict:
    """Map `tool_use_id -> result text` for every tool_result in `messages[start_idx:]`."""
    results = {}
    for message in messages[start_idx:]:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            tool_id = block.get("tool_use_id") or block.get("id")
            if tool_id and str(tool_id) not in results:
                results[str(tool_id)] = _tool_result_text(block.get("content"))
    return results


def _result_failed(text: str) -> bool:
    """True for a failed or governance-blocked tool result."""
    return text.lstrip().startswith(("Error", "[error]", "[BLOCKED]"))


def _compact_deferred_tool_use(block: dict, results: dict) -> bool:
    """End-of-turn compaction decision for one `tool_use` block; True if mutated.

    Covers the deferred vault/file writes: large successful `edit_file` pairs,
    sealed `notarize` bodies (I-060), written schematics (I-060) and any
    other large written file. Already
    compacted pointers, small edits and failed/blocked calls stay verbatim.
    """
    inputs = block.get("input")
    if not isinstance(inputs, dict):
        return False
    tool_id = str(block.get("id") or "")
    if not tool_id or tool_id not in results:
        return False
    result = results[tool_id]
    if _result_failed(result):
        return False
    name = block.get("name")
    if name == "edit_file":
        return _compact_edit_file_inputs(inputs)
    if name == "notarize":
        return _compact_notarize_inputs(inputs, result)
    if name == "write_file" and _is_schematic_path(inputs.get("path")):
        return _compact_schematic_inputs(inputs)
    if name == "write_file":
        return _compact_write_file_inputs(inputs, result)
    return False


def compact_turn_edit_file_tool_uses(messages, start_idx: int = 0) -> int:
    """Compact deferred vault/file write `tool_use` blocks in `messages[start_idx:]`.

    Runs after a turn finishes so a mid-cascade model never saw — and cannot
    imitate — a compaction sentinel from its own earlier call: only inputs whose
    `tool_result` is a success are replaced. That means a large `edit_file` pair
    (``len(old_str) + len(new_str) >= EDIT_FILE_COMPACT_THRESHOLD``), a sealed
    `notarize` body, a written schematic `write_file` content (I-060) and the
    content of any other large successful `write_file`, each
    turned into its read_file pointer. Failed, blocked, small and
    already-compacted calls keep their verbatim text, and every mutated block has
    its provider `thought_signature` popped (Gemini replay safety). The pass is
    idempotent: a second run finds nothing left to compact.

    Returns the number of compacted `tool_use` blocks.
    """
    if not isinstance(messages, list):
        return 0
    start = max(int(start_idx or 0), 0)
    results = _tool_results_by_id(messages, start)
    compacted = 0
    for message in messages[start:]:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if not _compact_deferred_tool_use(block, results):
                continue
            block.pop("thought_signature", None)
            compacted += 1
    return compacted


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="notarize",
        description="Obsidian notarization vault: seal, re-graph and read documents.",
    )
    parser.add_argument("--data-root", default=None, help="mind data root")
    sub = parser.add_subparsers(dest="command")

    seal = sub.add_parser("notarize", help="seal a document and re-graph the vault")
    seal.add_argument("title", nargs="?", default=None,
                      help="document title (or use --title)")
    seal.add_argument("--title", dest="title_opt", default=None,
                      help="document title, as an alternative to the positional form")
    seal.add_argument("--heading", default=None)
    seal.add_argument("--kind", default="note")
    seal.add_argument("--body", default="")
    seal.add_argument("--body-file", default=None)
    seal.add_argument("--tags", default="")
    seal.add_argument("--supersedes", default=None)
    seal.add_argument("--status", default="active",
                      help="lifecycle state: active (default), proposed or draft")
    seal.add_argument("--overwrite", action="store_true",
                      help="update a same-title document in place instead of versioning it")

    sub.add_parser("regraph", help="re-graph the whole vault")
    listing = sub.add_parser("list", help="list the vault graph")
    listing.add_argument("--heading", default=None)
    show = sub.add_parser("show", help="read one document")
    show.add_argument("reference", help="heading/slug or vault id")
    return parser


def _cli_body(args) -> str:
    if args.body_file:
        return Path(args.body_file).read_text(encoding="utf-8")
    return args.body or ""


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    data_root = Path(args.data_root or os.environ.get("AEDELGARD_DATA_DIR") or ".")
    command = args.command or "list"
    if command == "notarize":
        tags = [t.strip() for t in str(args.tags or "").split(",") if t.strip()]
        result = notarize_document(
            data_root, args.title_opt or args.title, heading=args.heading,
            kind=args.kind, body=_cli_body(args), tags=tags,
            supersedes=args.supersedes, status=args.status,
            overwrite=bool(args.overwrite), by="cli",
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if command == "regraph":
        print(json.dumps(regraph_vault(data_root), indent=2, ensure_ascii=False))
        return 0
    if command == "show":
        doc = get_notarized_document(data_root, args.reference)
        if doc is None:
            print(f"notarize: no such document: {args.reference}", file=sys.stderr)
            return 1
        print(json.dumps(doc, indent=2, ensure_ascii=False))
        return 0
    print(json.dumps(list_vault(data_root, getattr(args, "heading", None)),
                     indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
