"""THE NOTARIZED VAULT'S WINDOWS — the Tower's side of harness/notarize.py.

The vault is plain Obsidian Markdown on disk (`<data_root>/notarized/`), sealed
with SHA-256 and re-graphed deterministically (docs/SPEC_notarize_vault.md §3).
These routes only read that folder and hand its payloads to `Mind -> Mission`;
nothing here asks a model anything, and nothing prompts.

    GET  /api/notarize/vault?heading=<slug|all>
        the graph, the corridor folders, the active heading, the documents and
        the stats for one filter
    GET  /api/notarize/doc?id=<heading/slug>
    GET  /api/notarize/doc?heading=<heading>&slug=<slug>
        one document with a live seal verdict, its graph footer and its links
    GET  /api/notarize/doc/<heading>/<slug>
        the same document, named by its two path segments (404 when absent)
    POST /api/notarize
        {"title", "heading", "kind", "body", "tags", "supersedes", "status",
        "overwrite"} seals a new document and re-graphs the vault (400 when the
        title is missing); a same title versions to `-v2`/`-v3` and supersedes
        its predecessor unless `overwrite` is true
    POST /api/notarize/regraph
        re-graphs every corridor and answers with the refreshed vault payload
    GET  /mission/<heading>/<slug>
        a note's stable address: redirects to /chat#mission/<heading>/<slug>,
        which opens Mind -> Mission on that note
    POST /api/notarize/upload
        multipart `files` (Markdown, an Obsidian folder too) plus an optional
        `heading`: each file is sealed `by: upload` with its name as `source`
        (harness/notarize_upload.py); answers sealed, unchanged and skipped

Provenance: a POST from the Tower's own form says `by: operator`; any other
caller of POST /api/notarize is recorded as `api`. Only the mind's `notarize`
tool writes `mind`, and only an upload writes `upload`.

``tower/app.py`` is at its line ceiling, so the routes live here and
``register_next_ui`` registers them once, guarded by an ImportError.
"""
from __future__ import annotations

from urllib.parse import quote

from flask import jsonify, redirect, request

from harness import notarize, notarize_upload

_MISSING_TITLE = "a notarized document needs a title"


def _json_payload() -> dict:
    """The POST body as a dict, whatever the client actually sent."""
    data = request.get_json(silent=True) or {}
    return data if isinstance(data, dict) else {}


def _tags(raw) -> list:
    """Author tags as a list: a list is cleaned, a string is split on commas."""
    if isinstance(raw, (list, tuple, set)):
        return [str(tag).strip() for tag in raw if str(tag).strip()]
    return [tag.strip() for tag in str(raw or "").split(",") if tag.strip()]


def _text(data: dict, key: str) -> str:
    return str(data.get(key) or "").strip()


def _reference() -> tuple:
    """`(heading, slug)` from `?id=heading/slug`, else from `?heading=&slug=`."""
    doc_id = str(request.args.get("id") or "").strip()
    if doc_id:
        return doc_id, None
    return request.args.get("heading") or "", request.args.get("slug") or ""


def _missing(reference: str) -> tuple:
    return jsonify({"ok": False, "error": f"no such notarized document: {reference}"}), 404


def _notarize_arguments(data: dict) -> dict:
    """The keyword arguments harness.notarize.notarize_document expects."""
    return {
        "heading": _text(data, "heading") or None,
        "kind": _text(data, "kind") or "note",
        "body": data.get("body") or "",
        "tags": _tags(data.get("tags")),
        "supersedes": _text(data, "supersedes") or None,
        "status": _text(data, "status") or "active",
        "overwrite": bool(data.get("overwrite")),
        "by": "operator" if _text(data, "by") == "operator" else "api",
    }


def register_notarize(app, data_root) -> None:
    """Register the vault's REST routes exactly once, from register_next_ui."""

    def _document(heading, slug=None):
        """One document's payload, or a 404 when the vault holds no such id."""
        doc = notarize.get_notarized_document(data_root, heading, slug)
        if doc is None:
            return _missing(heading if slug is None else f"{heading}/{slug}")
        return jsonify(doc)

    @app.get("/api/notarize/vault")
    def notarize_vault_get():
        """THE VAULT: graph, corridors, documents and stats for one filter."""
        return jsonify(notarize.list_vault(data_root, request.args.get("heading")))

    @app.get("/api/notarize/doc")
    def notarize_doc_get():
        """ONE DOCUMENT by `?id=heading/slug` or by `?heading=&slug=`."""
        return _document(*_reference())

    @app.get("/api/notarize/doc/<heading>/<slug>")
    def notarize_doc_path_get(heading, slug):
        """ONE DOCUMENT named by its corridor folder and its slug."""
        return _document(heading, slug)

    @app.post("/api/notarize")
    def notarize_post():
        """SEAL A DOCUMENT into the vault, then re-graph every corridor."""
        data = _json_payload()
        try:
            sealed = notarize.notarize_document(
                data_root, data.get("title"), **_notarize_arguments(data)
            )
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc) or _MISSING_TITLE}), 400
        return jsonify(sealed)

    @app.post("/api/notarize/regraph")
    def notarize_regraph_post():
        """RE-GRAPH THE WHOLE VAULT: footers, maps of content and the graph cache."""
        return jsonify(notarize.regraph_vault(data_root))

    @app.post("/api/notarize/upload")
    def notarize_upload_post():
        """SEAL UPLOADED MARKDOWN: one note per file, re-graphed once."""
        files = [(f.filename, f.read()) for f in request.files.getlist("files")]
        if not files:
            return jsonify({"ok": False, "error": "no files were uploaded"}), 400
        return jsonify(notarize_upload.notarize_uploads(
            data_root, files, request.form.get("heading") or None))

    @app.get("/mission/<heading>/<slug>")
    def mission_note_link(heading, slug):
        """A NOTE'S OWN ADDRESS: open Mind -> Mission on it."""
        return redirect("/chat#mission/" + quote(heading, safe="") + "/" + quote(slug, safe=""))
