---
name: drone-dispatch
version: 3.3
origin: procedure
status: active
description: The mechanics of the Worker Drone's two venues (drone_footwork for read-only recon, drone_dispatch for test-gated builds); the doctrine is in the Workshop article.
---

# Skill: Two-Venue Worker Drone Dispatch & Footwork (`drone-dispatch`)

## Trigger
A coding task (feature, fix, port, refactor, tests-to-green) or multi-file codebase reconnaissance while the Worker Drone is qualified (`/drone status`). When and why to use the drone is the Workshop article; this playbook is only how.

## Venue 2 — `drone_footwork` (read-only recon, synchronous)
- `drone_footwork(path, question, files?, max_steps, max_usd)`. Defaults `40` steps / `$1.00`; ceiling `100` / `$2.00`.
- Runs in a secret-stripped copy of `path` with `list_dir`, `read_file`, `grep` and `finish` only, and answers in the same tool turn (`Files examined`, `Report`, `Findings`).
- Pass the files you already suspect in `files=[...]`: they are pre-loaded, so the drone answers in one or two steps.
- No acceptance tests needed. Use it before reading five or more files by hand to map a subsystem.

## Venue 1 — `drone_dispatch` (builds, gated by protected tests)
- `drone_dispatch(path, task, test_cmd, protected, ro_binds?, background=True, convoy?, max_steps, max_usd, brief?)`. Defaults `100` steps / `$2.00`; ceiling `200` / `$5.00`. Leave cheap drones at the defaults; tight caps defeat cheap labour.
- `test_cmd` must invoke `python`, e.g. `["python", "-m", "pytest", "-q", "tests/test_feature.py"]`.
- `protected` lists the test files the drone may never edit.
- `ro_binds` exposes absolute paths read-only in the sandbox. For headless browser tests, bind the browser store (`PLAYWRIGHT_BROWSERS_PATH`, default `~/.aedelgard/browsers`).
- Parallel work: split by file and launch N jobs with `background=True` and one shared `convoy="<feature-slug>"`. `[SYSTEM:DRONE_DONE]` wakes you when each ends; do not poll.
- If a convoy's total spend passes about `$5`, stop and inspect the spec before launching more.

## Procedure (Venue 1)
1. Recon with `drone_footwork` if the area is unfamiliar.
2. Write the acceptance tests first. Run them with the neighbouring tests: the new ones fail for the expected reason, the old ones pass, and no new assertion contradicts an old one.
3. Commit the tests (and the Mission spec, if any) so every drone clones a base that holds them.
4. Dispatch the jobs.
5. On `[SYSTEM:DRONE_DONE]`, read each diff yourself, apply it, and run the protected tests plus the project's own wider suite on a clean tree.
6. Commit, and file a `code_change` drawer with the commit hash, job IDs, files changed and the test result.

## Setup and health
- `/drone status`: the selected worker model, qualification and sandbox readiness.
- `/drone setup`: runs the qualification gates. State lives in `<data_root>/drone_state.json`.

## Forbidden Actions
- Editing or weakening a protected test to make a drone patch pass.
- Polling a background job in a sleep loop.
- Passing secrets, credentials, private memory drawers, or network-dependent tasks to either venue.
