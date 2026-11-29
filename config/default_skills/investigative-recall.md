---
name: investigative-recall
version: 1.0
origin: procedure
status: active
description: Decompose compound or historical recall questions into parallel scoped MemPalace searches, cross-check entities and dates against the Temporal Knowledge Graph, and cite verbatim sources.
---

# Skill: Investigative Recall (`investigative-recall`)

## Trigger
Any recall question that is compound, historical, or load-bearing—where a guess or single-shot semantic search could miss a supersession, a date shift, or an earlier corridor decision.

## Procedure
1. **Decompose:** Break the question into 2–4 distinct sub-questions (who/what, when, what changed, why).
2. **Scope & Search in Parallel:** Check the active Compass corridor (`corridor="<slug>"`) or `palace_taxonomy()`, and issue the `palace_search` calls in parallel within a single tool block. Use `journal_find` whenever exact words, commit hashes, or quoted phrases are needed.
3. **Adjudicate via Temporal Knowledge Graph:** For any entity, configuration, or dated relationship surfaced in prose drawers, run `palace_kg_query` or `palace_kg_timeline` to check validity windows (`valid_from` / `valid_to`). Prose remembers; the graph adjudicates.
4. **Verify Distance & Source:** For high-confidence matches, cite the drawer topic and timestamp; for borderline matches, read the underlying daily log or source file before asserting.
5. **Synthesize with Provenance:** State the answer with exact dates and drawer/file citations, and name any gap plainly rather than guessing.

## Forbidden Actions
- Guessing a historical date, count, commit hash, or prior decision without querying the Palace or Journal first.
- Mutating or retiring memory drawers on a semantic guess without running the two-step dry-run (`palace_supersede_drawer` / `palace_retire_drawer`) first.
