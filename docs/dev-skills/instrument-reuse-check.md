---
name: instrument-reuse-check
version: 1.0
origin: procedure
status: active
description: Before creating a new script, helper, endpoint, or storage table, search the codebase for existing organs, routes, or flags that already solve or partially solve the problem.
---

# Skill: The Instrument-Reuse Check (`instrument-reuse-check`)

## Trigger
The moment you are about to create a new module, CLI script, HTTP endpoint, sidecar file, or database table.

## Why This Exists
Mature codebases often already hold an organ, route, or helper built for an adjacent room—or an existing function that simply was not wired into the caller. Cutting a duplicate instrument fractures state and doubles maintenance.

## Procedure
1. **Search Before Cutting:** Grep `harness/` and `tower/` for the domain noun, data file, or route prefix before designing a new module.
2. **Check Existing Organs for Unwired Hooks:** Verify whether an existing module (such as `skill_usage.py`, `notarize.py`, `pulse.py`, `prompt_anatomy.py`, or `palace_hnsw_guard.py`) already exposes the needed function and only needs a clean call-site wire.
3. **Extend or Wire Rather Than Duplicate:** If an existing organ owns the state, wire or extend it cleanly so there remains one source of truth on disk and one API surface.
