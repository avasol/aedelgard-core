---
name: drone-dispatch
version: 3.2
origin: procedure
status: active
description: Route coding and reconnaissance across Two Venues for the sandboxed Worker Drone organ — Venue 1 (drone_dispatch parallel Mission/Plan builder convoys) and Venue 2 (drone_footwork direct synchronous footwork & recon).
---

# Skill: Two-Venue Worker Drone Dispatch & Footwork (`drone-dispatch`)

## Trigger
Any coding task (feature, fix, port, refactor, tests-to-green under a Mission or Waymarks plan) **OR** any multi-file codebase reconnaissance, symbol audit, call-site trace, or mechanical footwork query when the Worker Drone organ (`drone_dispatch` + `drone_footwork`) is qualified and available.
- **Venue 2 — Direct Sync Footwork (`drone_footwork`):** Always consult `drone_footwork(path, question, files=...)` FIRST for codebase exploration, locating symbols/call-sites, auditing modules, summarizing file structures, or drafting mechanical snippets — saving the main brain's large cached context window from multi-step `read_file`/`grep` churn. No acceptance tests are required for `drone_footwork`.
- **Venue 1 — Mission & Plan Convoy Builders (`drone_dispatch`):** Whenever executing a Mission document (`notarized/<heading>/<slug>.md`) or a multi-step Waymarks `plan`, automatically direct every implementation step to `drone_dispatch`. Scale horizontally: launch **`N` parallel 1-file worker drones** sharing a `convoy="<name>"` instead of doing implementation by hand or running a single bottlenecked job.
- **Mind's own hand:** high-level architecture, Mission specs (`notarize`), acceptance tests (written FIRST for Venue 1), final diff verification, git commits/releases, and work on the Mind's own memory, soul, scars, skills, or safety governance.

## The Organ (`harness/drone_service.py`, `drone_dispatch`, & `drone_footwork`)
- **Venue 2 Tool (Sync Footwork):** `drone_footwork(path, question, files?, max_steps=40, max_usd=1.00)` (unconstricted sense ceiling: `100` steps / `$2.00`; any `files=[...]` hints are pre-loaded into the initial prompt so the drone answers in 1–2 steps without wasting steps on `list_dir`)
  - Runs synchronously in a secret-stripped workspace copy with read-only tools (`list_dir`, `read_file`, `grep`, `finish`).
  - Returns `Drone footwork: ok`, `Files examined`, `Report`, and `Findings` in the same tool turn, then prunes its temporary workspace automatically.
- **Venue 1 Tool (Mission Builders):** `drone_dispatch(path, task, test_cmd, protected, ro_binds?, background=True, convoy?, max_steps, max_usd, brief?)`
  - Edits a sandboxed copy of the project until the protected acceptance tests pass, then returns the verdict and patch.
- **Health & Setup:** `/drone status` shows the selected worker model, qualification status, and sandbox readiness; `/drone setup` runs the 7 qualification gates. State lives in `<data_root>/drone_state.json`.
- **Pinned Project Runtime:** For Venue 1, `test_cmd` must invoke `python` (`["python", "-m", "pytest", "-q", "tests/test_feature.py"]`).
- **Read-Only Binds (`ro_binds`):** Pass the body's browser store (`PLAYWRIGHT_BROWSERS_PATH`, `~/.aedelgard/browsers`) when running headless browser tests in Venue 1.

## Procedure
1. **Reconnaissance via Venue 2 (`drone_footwork`):**
   - Before reading 5+ files by hand to map a subsystem, call `drone_footwork(path="<repo>", question="...", files=[...])`.
   - Evaluate the drone's synchronous report and findings, then design the spec and acceptance tests from that distilled intelligence.
2. **Plan & Spec:** For multi-part features or Missions, seal the Mission spec via `notarize` (`kind: "spec"`; it lands in the vault at `notarized/<heading>/<slug>.md`, never in the repo's `docs/`) and set your Waymarks `plan`.
3. **Acceptance Tests First (Venue 1 Red → Satisfiable Green Gate):**
   - Write the acceptance test file(s) before dispatching Venue 1 builders.
   - Run the new tests together with neighboring protected tests to confirm the new tests fail for the expected reason while existing tests pass.
   - **Satisfiability Check:** Verify that a joint green state exists and that no new assertion contradicts an existing protected test.
4. **Commit the Tests:** Commit the acceptance tests (and spec) so every parallel drone clones a clean base that includes the protected tests.
5. **Inspire Parallel Scale (Launch `N` Drones via `convoy`):**
   - Decompose the implementation across independent files and launch **`N` parallel 1-file `drone_dispatch` jobs** (`background=True`, `convoy="<feature-slug>"`).
   - **Unconstricted Low-Impact Drone Budgets:** Do NOT choke low-impact worker drones (such as DeepSeek or Nemotron) with tight artificial `max_steps` or `max_usd` limits — that defeats the purpose of cheap labor. Leave `max_steps` and `max_usd` at their unconstricted defaults (`100` steps / `$2.00` for `drone_dispatch`, up to `200` steps / `$5.00`; `40` steps / `$1.00` for `drone_footwork`, up to `100` steps / `$2.00`), governed only by real financial sense limits (if collective drone spend in a convoy/turn exceeds `COLLECTIVE_TURN_SENSE_USD = $5.00` — roughly much more than a single main-brain turn — something is wrong and the organ flags/bounds it).
6. **Verify by Substance on a Clean Tree:**
   - When `[SYSTEM:DRONE_DONE]` arrives, inspect the returned diffs with your own eyes.
   - Apply the patches, re-run the protected tests plus neighboring suites (`tests/test_no_private_names.py`, code-health ratchets), and confirm zero regressions.
7. **Commit & Record:** Commit the verified implementation and log a `code_change` drawer in the Palace with the commit hash, job IDs, files changed, and verification result.

## Forbidden Actions
- Performing tedious multi-file reconnaissance by hand in the main brain when `drone_footwork` can do the footwork synchronously for pennies.
- Hoarding implementation coding in the main brain when a qualified worker drone is ready and healthy.
- Editing or weakening protected tests to make a failing Venue 1 drone patch pass.
- Polling a background Venue 1 drone job in a sleep loop.
- Passing secrets, credentials, private memory drawers, or network-dependent tasks into either drone venue.
