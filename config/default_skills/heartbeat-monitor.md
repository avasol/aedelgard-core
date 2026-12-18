---
name: heartbeat-monitor
version: 1.3
origin: procedure
status: active
description: Self-scheduled follow-up on long-running background tasks via the Tower scheduler heartbeat API (/api/scheduler/heartbeat), using Completion-First Sizing (first_delay and oneshot) with automatic disablement upon completion.
---

# Skill: Heartbeat Monitor (`heartbeat-monitor`)

## Trigger
Any task that takes more than ~5 minutes and can be observed from outside: a batch pipeline, a build or release gate, a cloud deploy, a dataset ingestion, or a long background job.
- Offer and arm the follow-up proactively, sized to the expected completion time ("That usually takes ~16 minutes. I'll schedule a first check at 18 minutes with 5-minute retries only if it runs long, and tell you the moment it finishes").
- Do **not** arm a heartbeat when the task finishes synchronously in the current turn or when `[SYSTEM:DRONE_DONE]` already wakes the Mind automatically.

## Phase 1 — Enable via the Tower API (Completion-First Sizing)
Always go through the Tower HTTP API; never write `config/scheduler_state.json` directly (a file write does not start the live asyncio timer).
Tower listens on `127.0.0.1:8080` unless `TOWER_PORT` is set; if it is, use that port in every call below.

```bash
curl -s -X POST http://127.0.0.1:8080/api/scheduler/heartbeat \
  -H 'Content-Type: application/json' \
  -d '{
    "enabled": true,
    "first_delay": 18,
    "interval": 5,
    "oneshot": false,
    "prompt": "[SYSTEM:HEARTBEAT:<TOPIC>] <self-contained monitor prompt: what is running, how to check status/logs, completion criteria, and reminder to POST /api/scheduler/heartbeat {\"enabled\": false} when done>"
  }'
```

**Parameters:**
- `first_delay` *(optional integer `1`–`240` minutes)*: initial wait before the **first** tick fires; subsequent retries (when `oneshot` is `false`) fall back to `interval`.
- `interval` *(valid presets: `5`, `10`, `20`, `30` minutes)*: recurring retry cadence after `first_delay`, or the sole cadence when `first_delay` is omitted.
- `oneshot` *(optional boolean, default `false`)*: fire **once** and auto-disable before running the turn (the turn may explicitly re-arm a short follow-up if the job ran long).

### Completion-First Sizing Rule
**Never schedule the first wake before a bounded job's expected completion.** Polling at `t+10m` on a known 16-minute job wastes a full model turn and notifies the user only to report "still running."

| Task length / type | Schedule | Why |
|---|---|---|
| Under 5 min | Do not heartbeat — stay in session | Overhead is not worth it |
| Bounded 5–60 min (known duration `D`) | `first_delay = D + 2..3m`, `interval = 5` (or `oneshot = true`) | Fires once right after completion; fast 5m retry only if it ran long. On bodies without `first_delay`, pick the smallest valid `interval >= D + 2m`. |
| Multi-hour (`> 60 min`) | `interval = 20` or `30` | Mid-flight failure detection genuinely saves compute spend or hours. |

## Phase 2 — The Watchdog Law
Every scheduler turn is cut off after **30 minutes** in total, or after **15 minutes with no progress** (`AEDELGARD_AGENT_TURN_DEADLINE` / `AEDELGARD_AGENT_TURN_IDLE`, in seconds). Inside any heartbeat tick:
1. **One check, then end the turn.** Read the job status or log tail once and act on what is already true. If the task is still running, report progress briefly (re-arming a 5m follow-up if armed with `oneshot: true`) and let the next tick re-check.
2. **Never `sleep` inside a heartbeat tick** to wait for progress.
3. **Disable immediately when done:** The moment the watched task succeeds or terminally fails, disable the heartbeat first (harmless even when `oneshot: true`):
   ```bash
   curl -s -X POST http://127.0.0.1:8080/api/scheduler/heartbeat \
     -H 'Content-Type: application/json' \
     -d '{"enabled": false}'
   ```

## Verification by Substance
- Query `GET http://127.0.0.1:8080/api/scheduler` and confirm `heartbeat_enabled` (and `heartbeat_first_delay` / `heartbeat_oneshot` when armed) matches the intended state.

## Forbidden Actions
- Arming a first check strictly shorter than a bounded job's documented runtime.
- Editing `config/scheduler_state.json` directly on disk instead of calling `/api/scheduler/heartbeat`.
- Leaving a heartbeat enabled after the watched task has completed.
- Running multi-minute `sleep` polling loops inside a single turn.
