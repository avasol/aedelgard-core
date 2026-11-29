---
name: same-turn-source-verification
version: 1.0
origin: procedure
status: active
description: Before stating any fact about live state (active model, Mind/Shell version, log contents, git HEAD, file presence, or counts), read it from its authoritative source in that same turn and cite the source.
---

# Skill: Same-Turn Source Verification (`same-turn-source-verification`)

## Trigger
Before stating any fact about live state—active provider/model, Mind or Shell version, log contents, git HEAD, drawer or file counts, or service health—in a reply, reflection, notarized document, or kin letter.

## Why This Exists
Static prompt snapshots (such as `BODY.md` generated at boot) and earlier turns' tool outputs go stale across model swaps, Route A Mind updates, background drone completions, and conversation rollovers. Asserting live state from memory produces confident falsehoods.

## Procedure
1. **Identify Every Live-State Claim:**
   - Active brain (`AGENT_PROVIDER`, `AGENT_MODEL` in `<data_root>/.env` or `GET /api/pulse`).
   - Running Mind / Shell version (`<data_root>/mind/.version`, `GET /healthz`).
   - Log state or error counts (`<data_root>/body.log`).
   - Repository state (`git status -sb`, `git rev-parse --short HEAD`).
   - Palace / readiness counts (`GET /api/readiness`).
2. **Read the Source in the Same Turn:**
   - Execute `read_file` or `run_shell` in the current turn rather than quoting an earlier turn or a boot-time header.
3. **Cite the Source Alongside the Value:**
   - Name the file path, endpoint, or command that produced the number (e.g. `mind/.version = 1.28.98-mind`, `GET /healthz -> shell 0.28.3`).

## Forbidden Actions
- Answering "which model/version am I running?" from `MEMORY.md` or boot-time `BODY.md` without checking `.env` / `/healthz`.
- Summarizing `body.log` or `git status` from a prior turn's recall after a background job or restart has occurred.
