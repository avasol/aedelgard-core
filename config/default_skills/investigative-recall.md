---
name: investigative-recall
version: 1.4
origin: procedure
status: active
description: Decompose compound or historical recall questions into parallel scoped MemPalace searches (WHEN corridors + WHERE wings/rooms/tunnels), check which drawer is newer when they disagree, and cite verbatim sources.
---

# Skill: Investigative Recall (`investigative-recall`)

## Trigger
Any recall question that is compound, historical, or load-bearing—where a guess or single-shot semantic search could miss a supersession, a date shift, or an earlier corridor decision.

## Procedure
1. **Decompose:** Break the question into 2–4 distinct sub-questions (who/what, when, what changed, why).
2. **Scope by WHEN & WHERE in Parallel:** Use **`corridor="<slug>"`** for *when* (the active or closed Compass chapter) and **`wing=` / `room=` / `hall=`** (discovered via `palace_taxonomy()`) for *where* (spatial/domain structure). When recalling a chapter that may touch rooms shared across other wings, pass **`follow_tunnels=True`** with `corridor=`. Issue independent `palace_search` calls in parallel within one tool block, and use **`journal_find`** whenever exact words, commit hashes, or quoted phrases are needed.
3. **Widen Before Concluding Absence:** A corridor only holds drawers filed while it was open—a thin or empty `corridor=` hit is **not** proof of absence. Drop `corridor=` to search the full palace (and pass **`include_stale=True`** when checking superseded or historical decisions) before concluding something is missing.
4. **Prefer the newer record:** When drawers disagree on an entity, configuration or date, go by the newer drawer (or the one that supersedes the other) and say which you went by.
5. **Verify Distance & Source:** Each `palace_search` hit carries a cosine distance (lower is closer):
   - **under 0.4:** strong; quote it and cite the drawer topic and timestamp.
   - **0.4 to 0.7:** plausible; read carefully, and check the source if the answer hinges on an exact number.
   - **over 0.7:** loose; treat as a lead and read the named source file before asserting.
6. **Synthesize with Provenance:** State the answer with exact dates and drawer/file citations, and name any gap plainly rather than guessing.

## Forbidden Actions
- Guessing a historical date, count, commit hash, or prior decision without querying the Palace or Journal first.
- Treating an empty `corridor=` search as proof of absence without widening across the full palace.
