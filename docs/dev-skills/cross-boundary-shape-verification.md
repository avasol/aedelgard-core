---
name: cross-boundary-shape-verification
version: 1.0
origin: procedure
status: active
description: When data crosses a role, serialization, or provider-dialect boundary (tool_result -> API message, journal -> live replay, store -> UI), re-read and verify its shape at the destination.
---

# Skill: Cross-Boundary Shape Verification (`cross-boundary-shape-verification`)

## Trigger
Any time content crosses a role, format, or serialization boundary:
- Provider dialect translation (Anthropic typed content blocks ↔ OpenAI `chat.completions` / `/v1/responses` ↔ Gemini parts).
- Tool results containing rich blocks (such as images from `look()` or `generate_image`) entering message history.
- Append-only journal JSONL records replaying into a live conversation window or UI endpoint.

## The Law
**A container stored or emitted as one shape can silently collapse into a lossy other at the boundary.** Never assume that because a payload was well-formed at the source, it arrives intact at the consumer.

## Procedure
1. **Name the Destination Contract First:** State the exact type and schema the receiving function, API, or UI component requires (`str` vs. `list[dict]`, required keys, role constraints).
2. **Re-Read at the Far Side:** After serialization, deserialization, or dialect translation, inspect the actual object handed to the consumer.
3. **Check for the Three Classic Boundary Collapses:**
   - **Domain collapse:** An image or structured block is flattened into a placeholder string (`"[image omitted]"`).
   - **Shape collapse:** A JSON-encoded list is replayed as a single raw string instead of structured turns.
   - **Splat collapse:** A `str` is iterated where a `list` was expected, exploding into single-character entries.
4. **Verify End-to-End:** Write a round-trip test that feeds the source payload across the boundary and asserts the exact structure received at the destination.
