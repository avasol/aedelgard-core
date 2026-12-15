---
name: obsidian-notarize
version: 1.4
origin: procedure
status: active
description: Write, update, or seal Mission documents (the Mind -> Mission Obsidian vault at <data_root>/notarized/<heading>/) — plans, briefs, decisions, specs, and audits — with SHA-256 seals, automatic 4-pass vault re-graphing, embedded ```svg vector schematics (paired with architecture-schematic), and immediate conversation-tip compaction.
---

# Skill: Mission Documents & Obsidian Notarization (`obsidian-notarize`)

## Trigger
Writing, updating, or sealing **Mission documents** (the **Mind -> Mission** Obsidian vault at `<data_root>/notarized/<heading>/`) — or when asked to **notarize**, **seal**, or **canonize** a plan, brief, decision, spec, audit, or milestone.
- Whenever the operator says **"Mission documents"**, **"Mission plan"**, **"Mission brief"**, or **"Mind -> Mission"**, they mean this notarized Obsidian vault — **not** markdown files inside a code repository.
- When a major heading milestone, spec, or architectural decision settles, or when an older Mission document is superseded by a newer plan or decision.
- **Companion Skill (`architecture-schematic`):** Whenever a Mission document benefits from a system diagram, topology map, or flow chart, embed a self-contained Obsidian & Gold `<svg>` inside a fenced ```` ```svg <Caption> ```` block directly in the notarized `body`. Tower renders it as a live vector figure in `Mind -> Mission`, and `notarize` compacts the entire Markdown + SVG body out of `messages[]` at the conversation tip ("free" picture diagrams in both cost and context!).

## Mechanism (`notarize` tool, `harness/notarize.py` & `/api/notarize/*`)

1. **Storage Root:** `<data_root>/notarized/<heading_slug>/<doc_slug>.md`
   - If `heading` is omitted, defaults to the active Compass corridor (`CompassStore(data_root).current()`), or `general` when no heading is set.
2. **Immediate Conversation-Tip Compaction (`notarize` tool) — Trimmed Result Is Expected:**
   - When you seal a document via the first-class `notarize` tool, the full Markdown `body` (including any embedded ```` ```svg ```` schematic) is written to `<data_root>/notarized/<heading_slug>/<doc_slug>.md` and sealed with SHA-256.
   - **Expected behavior (do NOT treat as truncation or failure):** `notarize` deliberately returns a short one-line confirmation (`Sealed Mission document <id> -> <path> · kind ... · sha256=<hash> · regraphed N file(s)`) and **immediately replaces** the `body` field inside your prior `tool_use` block with a compact vault pointer (`[NOTARIZED -> notarized/<heading>/<slug>.md | sha256: <hash> — canonical text sealed in vault; use read_file to inspect]`).
   - Your full document is safely sealed on disk — **do not re-call `notarize` thinking it was truncated**, and **never pass a `[NOTARIZED -> ...]` pointer string as the `body` of another call**. Use `read_file` on the reported path whenever you need to inspect the full canonical text again.
   - This saves both the initial prompt-cache write and every future prompt-cache read without invalidating any cached prefix, and prevents split-brain between chat history and the vault.
3. **Rich Markdown & Embedded Vector Schematics in `Mind -> Mission`:**
   - The `Mind -> Mission` reader (`tower/static/signal-notarize.js`) natively renders:
     - **GFM Pipe Tables:** Multi-column tables with `**bold**`, `` `code` ``, `*italic*`, and `[[wikilinks]]` inside cells.
     - **Embedded Vector Schematics (paired with `architecture-schematic`):** Fenced ```` ```svg <Caption> ```` or ```` ```schematic <Caption> ```` blocks containing `<svg viewBox="0 0 880 260" xmlns="http://www.w3.org/2000/svg">...</svg>` render directly as responsive `<figure class="nv-schematic">` vector diagrams with zero external calls.
     - **Obsidian Callouts (`> [!note]`, `> [!warning]`, `> [!abstract]`), Task Lists (`- [x]`, `- [ ]`), and Clickable `[[heading/slug|Title]]` Wikilinks.**
4. **Lifecycle Statuses (`status`):**
   - `"active"` (default) — ratified decision, spec, audit, or milestone.
   - `"proposed"` or `"draft"` — a plan or proposal awaiting full operator sign-off.
   - `"superseded"` — automatically applied to older documents when replaced by a newer document.
5. **Non-Overwriting Same-Title Auto-Supersession:**
   - Notarizing a second document with the same title in the same corridor **does not overwrite** the earlier document by default: it mints `<slug>-v2` (then `-v3`, …), automatically sets `supersedes` to the previous document ID (`<heading>/<previous_slug>`), and marks the previous document `status: superseded` during `regraph_vault`.
   - Pass `"overwrite": true` (or `--overwrite`) only when deliberately updating an unratified `"proposed"` / `"draft"` document in place.
6. **Canonical Seal & Detached Seal Registry:**
   - Each document's canonical body is sealed by `sha256` in YAML frontmatter **and** recorded in the detached seal registry `<data_root>/config/.notarize_seals.json` (outside `<data_root>/notarized/`).
   - `verified: true` holds only when `body_seal(body)` matches both the frontmatter `sha256` and the detached seal registry entry (catching both accidental prose edits and recomputed in-file hashes).
7. **Automatic 4-Pass Re-Graphing (`regraph_vault`):**
   - Runs automatically after every notarization and on ambient reflection ticks:
     - Propagates `status: superseded` and `superseded_by: "[[new_id|New Title]]"` onto any document named in `supersedes`.
     - Discovers explicit `[[wikilinks]]` and retroactive concept/title mentions across older documents, weaving bidirectional `related` frontmatter and `## Graph & Backlinks` footers without touching their canonical body seals.
     - Regenerates `<heading_slug>/_index.md` (Map of Content) and `<data_root>/notarized/_graph.json`.

8. **Provenance (`by`, `source`) — sealed with the body:**
   - Every new document records who wrote it, in its frontmatter and in the sealed header line (`· by mind ·`), so the seal covers it: `mind` (your `notarize` tool), `operator` (your person's **Write a note** form in Tower), `upload` (your person uploaded a Markdown file; `source` keeps its file name), `api` (any other `POST /api/notarize`), `cli` (`python -m harness.notarize`). Documents sealed before this have no `by`.
   - **Uploaded notes are your person's own words**, not yours: quote and cite them as theirs (`notarized/<heading>/<slug>.md`, from `<source>`), and never re-seal or "tidy" one as if you wrote it. Your person can drop `.md` files or a whole Obsidian folder into `Mind -> Mission`; each file is notarized under the heading they had selected (else the active heading), titled by its file name so `[[Obsidian links]]` resolve, its own frontmatter kept as a ```` ```yaml ```` block.

## How to Invoke

### Option A — First-Class `notarize` Tool (Primary — zero shell spawn, immediate tip compaction)
Call the `notarize` tool directly (embed ```` ```svg <Caption> ```` blocks per `architecture-schematic` whenever a visual diagram adds clarity):
```json
{
  "title": "Plan for 2026-11-19",
  "heading": "hyperlane",
  "kind": "brief",
  "status": "proposed",
  "tags": ["plan", "roadmap"],
  "body": "## Proposed Steps\n| # | Step | Goal | Status |\n|---|---|---|---|\n| 1 | Bring pilot up | Edge answers from agent | **done** |\n\n```svg Pilot Topology\n<svg viewBox=\"0 0 720 180\" xmlns=\"http://www.w3.org/2000/svg\"><rect width=\"720\" height=\"180\" rx=\"10\" fill=\"#080c14\" stroke=\"#d4a853\" stroke-opacity=\"0.35\"/></svg>\n```"
}
```

### Option B — Tower HTTP API (for external scripts or inspection)
```bash
curl -s -X POST http://127.0.0.1:8080/api/notarize \
  -H 'Content-Type: application/json' \
  -d '{
    "title": "Plan for 2026-11-19",
    "heading": "hyperlane",
    "kind": "brief",
    "status": "proposed",
    "tags": ["plan", "roadmap"],
    "body": "## Proposed Steps\n1. First step (awaiting sign-off)..."
  }'
```
To inspect the vault or a single document:
```bash
curl -s "http://127.0.0.1:8080/api/notarize/vault?heading=all"
curl -s "http://127.0.0.1:8080/api/notarize/doc/<heading_slug>/<doc_slug>"
```

### Option C — Python CLI (accepts either `--title` or positional `title`)
```bash
python3 -m harness.notarize notarize \
  --title "Signal Bar & Three Liveries Architecture" \
  --heading "next-ui" \
  --kind "spec" \
  --status "active" \
  --tags "ui,livery,pulse" \
  --supersedes "next_ui/tower-skin-draft" \
  --body-file /tmp/notarize_body.md
```

## Verification by Substance
1. Confirm the `notarize` tool result reports `Sealed Mission document` with `sha256=<64-hex>` and the target relative path `notarized/<heading_slug>/<doc_slug>.md` (or inspect with `read_file`).
2. If superseding an earlier document (explicitly or via same-title auto-versioning), verify that the older document now carries `status: "superseded"` and `superseded_by: "[[<new_id>|<New Title>]]"`.

## Forbidden Actions
- Never confuse **"Mission documents"** with repository markdown files; Mission documents always live in `<data_root>/notarized/<heading_slug>/` and are viewed in **Tower (`Mind -> Mission`)**.
- Prefer the first-class `notarize` tool over shelling out to `curl` or `python -m harness.notarize` so the verbatim Markdown + SVG body is automatically compacted at the conversation tip before the next API call.
- Never hand-edit the `<!-- aedelgard:graph:start --> ... <!-- aedelgard:graph:end -->` block or forge a `sha256` digest in frontmatter; let `notarize` compute the seal, update `.notarize_seals.json`, and re-graph deterministically.
- Never delete an obsolete Mission document; supersede it so its lineage remains traversable in the `Mind -> Mission` graph.
