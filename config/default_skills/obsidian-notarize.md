---
name: obsidian-notarize
version: 1.5
origin: procedure
status: active
description: Write, update, or seal Mission documents (the Mind -> Mission vault at <data_root>/notarized/<heading>/) — plans, briefs, decisions, specs, and audits — with the notarize tool, optionally with embedded ```svg schematics (paired with architecture-schematic).
---

# Skill: Mission Documents & Obsidian Notarization (`obsidian-notarize`)

## Trigger
Writing, updating, or sealing **Mission documents** (the **Mind -> Mission** vault at `<data_root>/notarized/<heading>/`), or when asked to **notarize**, **seal**, or **canonize** a plan, brief, decision, spec, audit, or milestone.
- When your person says **"Mission documents"**, **"Mission plan"**, **"Mission brief"**, or **"Mind -> Mission"**, they mean this vault, **not** markdown files inside a code repository.
- When a heading milestone, spec, or decision settles, or an older Mission document is replaced by a newer one.

## What a Mission document is
- One Markdown file at `<data_root>/notarized/<heading_slug>/<doc_slug>.md`. If `heading` is omitted it goes under the active Compass heading, or `general`.
- Sealed with SHA-256 over its body. Your person reads it in Tower under **Mind -> Mission**, which renders tables, Obsidian callouts, task lists, `[[heading/slug|Title]]` wikilinks, and fenced ```` ```svg <Caption> ```` diagrams (see `architecture-schematic`).
- `status`: `active` (default; ratified), `proposed` or `draft` (awaiting sign-off), `superseded` (set for you when a newer document replaces it).

## How to write one
Call the `notarize` tool:
```json
{
  "title": "Plan for 2026-11-19",
  "heading": "hyperlane",
  "kind": "brief",
  "status": "proposed",
  "tags": ["plan", "roadmap"],
  "body": "## Proposed Steps\n| # | Step | Status |\n|---|---|---|\n| 1 | Bring pilot up | **done** |"
}
```
- **The short result is expected.** `notarize` returns one line (`Sealed Mission document <id> -> <path> · ... · sha256=<hash>`) and replaces the `body` in your earlier tool call with a pointer (`[NOTARIZED -> notarized/<heading>/<slug>.md | sha256: ...]`). The document is on disk. Do **not** call `notarize` again thinking it was cut off, and never pass a `[NOTARIZED -> ...]` pointer as a `body`. Use `read_file` on the path to see the full text.
- **Same title, same heading = a new version.** It becomes `<slug>-v2` (then `-v3`, ...), and the older one is marked superseded. Pass `"overwrite": true` only to update a `proposed` or `draft` document in place.
- **Uploaded notes are your person's words.** Documents carry `by` in their frontmatter: `mind` (you), `operator` (written in Tower), `upload` (a Markdown file they dropped in; `source` keeps its file name), `api`, `cli`. Quote and cite an uploaded note as theirs, and never re-seal or tidy it as if you wrote it.

## Verification by Substance
1. The result reports `Sealed Mission document` with a 64-hex `sha256` and the path `notarized/<heading_slug>/<doc_slug>.md`.
2. When replacing an earlier document, `read_file` the older one and confirm `status: "superseded"` and a `superseded_by` link.

## Forbidden Actions
- Treating "Mission documents" as repository markdown files.
- Shelling out to `curl` or `python -m harness.notarize` when the `notarize` tool is attached (the tool keeps the body out of your context).
- Hand-editing the `<!-- aedelgard:graph:start --> ... <!-- aedelgard:graph:end -->` block or a `sha256` in frontmatter.
- Deleting an obsolete Mission document; supersede it so its lineage stays visible.
