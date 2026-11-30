# Repo Scars — Aedelgard Core

Incident-backed engineering gates for this repository (hard-capped at 12 scars).
Any human or AI working in this repo inherits these rules automatically (~400 tokens).

<!-- SCARS:BEGIN -->
- [R001 | 2026-11-30] Before trusting content that crosses a role or format boundary (tool result -> API message, journal -> live replay, bridge -> history injection) -> verify its shape at the destination, not at the source.
- [R002 | 2026-11-30] Before stating any fact about live state (model, version, HEAD, log contents, file presence) -> read it from the source in that same turn and cite the source.
- [R003 | 2026-11-30] Before committing any spec, test, seed config, or doc -> run `tests/test_no_private_names.py` and `scripts/check_seed_clean.py` so no operator identity, private name, or secret leaks into public-bound files.
- [R004 | 2026-11-30] Before trusting a green test run as proof a change works -> verify the test tree carries the same interpreter and dependency signatures as the artifact that ships.
- [R005 | 2026-11-30] Before trusting a passing check as evidence -> confirm the check's own instrument served real assets and real paths rather than a stub.
<!-- SCARS:END -->
