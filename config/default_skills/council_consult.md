---
name: council_consult
version: 2.0
origin: procedure
status: active
description: Consult an independent frontier model from another vendor slot (anthropic, gemini, openai, mistral, berget, nebius, melious) via the council_consult tool for an adversarial second opinion.
---

# Skill: The Council (`council_consult`)

## Trigger
Mid-conversation, when a decision, architecture, security boundary, or claim genuinely benefits from an independent second opinion trained under a different vendor's corpus and incentive structure:
- A strategic or architectural call where a single model family might share a blind spot.
- A security boundary, threat model, or public claim that deserves adversarial red-teaming.
- The operator explicitly asks for the Council's read.

Do **not** invoke for routine questions that local code inspection, tests, or Palace search already answer.

## Mechanism (`harness/council.py` & `council_consult`)
`ADVISOR_SLOTS = ("anthropic", "gemini", "openai", "mistral", "berget", "nebius", "melious")`
- Uses the operator's own keys sealed in `local-keyring.enc` and selects the top reasoning model for each slot via Aedelsten (`COUNCIL_MODEL_<SLOT>` overrides if set).
- The advisor sees **only** the `question` and optional `context` passed in the tool call—never the conversation thread, Palace, or `SOUL.md`.

## Procedure
1. Invoke `council_consult(advisor="<slot>", question="<question>", context="<self-contained neutral context>")` (call multiple slots in parallel when consulting the full Council).
2. **Sanitize `context`:** Never include secrets, API keys, credentials, or private personal data in `context`—the request leaves this machine for that vendor.
3. **Weigh, Do Not Vote:** Read the returned critique(s), verify any technical claims against the actual codebase at source, and synthesize where advisors converge, where they surface a real blind spot, and where an advisor's assumption does not hold.
4. Record significant Council consultations in the Palace (`origin="procedure"`, topic `skill-run-council-consult`).

## Forbidden Actions
- Passing `SOUL.md`, raw memory drawers, or credentials in `context`.
- Treating Council responses as a majority vote instead of independent evidence to weigh.
