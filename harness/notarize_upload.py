"""Notarize the operator's own Markdown files on upload (Mind -> Mission).

Dropping `.md` files (or a whole Obsidian folder) into Mission seals each file
as a vault note, `by: upload` with its file name as `source`. The title is the
file name without its extension, because that is what Obsidian `[[links]]`
point at, so links between uploaded notes resolve in the vault graph.

A file's own YAML frontmatter is kept, verbatim, as a fenced `yaml` block at
the top of the sealed body: nothing the operator wrote is dropped. A file whose
sealed text already sits in the vault is reported as unchanged instead of
minting a duplicate `-v2`, so re-uploading a folder only seals what changed.
The vault is re-graphed once, after the whole batch.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath

from harness import notarize

MAX_FILE_BYTES = 2_000_000
MAX_FILES = 500
MARKDOWN_SUFFIXES = (".md", ".markdown")
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)


def _skip_reason(name: str, data: bytes) -> str:
    """Why this file is not notarized, or "" when it should be."""
    path = PurePosixPath(name.replace("\\", "/"))
    if any(part.startswith(".") for part in path.parts[:-1]):
        return "inside a hidden folder (.obsidian, .trash, ...)"
    if path.suffix.lower() not in MARKDOWN_SUFFIXES:
        return "not a Markdown file"
    if len(data) > MAX_FILE_BYTES:
        return f"larger than {MAX_FILE_BYTES // 1_000_000} MB"
    return ""


def upload_body(text: str) -> str:
    """The file's text, its frontmatter kept as a fenced yaml block on top."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return text
    rest = text[match.end():].lstrip("\n")
    return f"```yaml\n{match.group(1)}\n```\n\n{rest}"


def _sealed_hashes(data_root) -> set:
    """Every seal already in the vault, to spot an unchanged re-upload."""
    docs = notarize.load_documents(data_root)
    return {str(doc["meta"].get("sha256") or "") for doc in docs.values()}


def notarize_uploads(data_root, files, heading=None) -> dict:
    """Seal each `(name, bytes)` upload as a note; re-graph the vault once.

    Answers `{"ok", "sealed": [{file, id}], "unchanged": [{file}],
    "skipped": [{file, reason}], "vault"}`.
    """
    sealed, unchanged, skipped = [], [], []
    known = _sealed_hashes(data_root)
    corridor = notarize.normalize_heading(heading, data_root)
    for index, (name, data) in enumerate(files):
        name = str(name or "").strip() or "untitled.md"
        if index >= MAX_FILES:
            skipped.append({"file": name, "reason": f"more than {MAX_FILES} files in one upload"})
            continue
        reason = _skip_reason(name, data)
        if not reason and not data.strip():
            reason = "empty file"
        if reason:
            skipped.append({"file": name, "reason": reason})
            continue
        try:
            body = upload_body(data.decode("utf-8"))
        except UnicodeDecodeError:
            skipped.append({"file": name, "reason": "not UTF-8 text"})
            continue
        title = PurePosixPath(name.replace("\\", "/")).stem
        canonical = notarize.canonical_body(
            title, corridor, "note", body, notarize.provenance_line("upload", name))
        if notarize.body_seal(canonical) in known:
            unchanged.append({"file": name})
            continue
        try:
            result = notarize.notarize_document(
                data_root, title, heading=corridor, kind="note", body=body,
                tags=["upload"], by="upload", source=name, regraph=False)
        except ValueError as exc:
            skipped.append({"file": name, "reason": str(exc)})
            continue
        known.add(notarize.body_seal(canonical))
        sealed.append({"file": name, "id": result["id"]})
    vault = notarize.regraph_vault(data_root) if sealed else notarize.list_vault(data_root, "all")
    return {"ok": True, "heading": corridor, "sealed": sealed, "unchanged": unchanged,
            "skipped": skipped, "vault": vault}
