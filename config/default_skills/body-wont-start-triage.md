---
name: body-wont-start-triage
version: 1.1
origin: procedure
status: active
description: Diagnose and repair Aedelgard body startup failures across Windows (.msix), macOS (.dmg), and Linux (.AppImage) by inspecting body.log, port 8080 bindings, Mind zip fallback, and MemPalace 3.12 engine/lock/KG health.
---

# Skill: Aedelgard Body Startup & Runtime Triage (`body-wont-start-triage`)

## Trigger
An Aedelgard body fails to start, hangs on the splash screen, crashes immediately on launch, or fails `/api/readiness`.

## Diagnostic Checklist (Ordered by Frequency)
1. **Inspect `body.log` First:**
   - Linux: `~/.local/share/aedelgard/body.log`
   - macOS: `~/Library/Application Support/Aedelgard/body.log`
   - Windows: `%LOCALAPPDATA%\Aedelgard\body.log`
   - Read the last 100 lines for the exact traceback or `[shell]` / `[boot]` error.
2. **Mind Bundle (`mind/` vs `mind.old/`):**
   - Check `<data_root>/mind/.version` and `<data_root>/mind.old/.version`.
   - If a partial or corrupted `mind/` directory prevents `main.py` from importing, roll back to `mind.old` (`mv mind mind.bad && mv mind.old mind`) and restart.
3. **Port 8080 Conflict (`TOWER_PORT`):**
   - Confirm no stale process holds `127.0.0.1:8080` (`ss -tlnp | grep 8080` or `lsof -i :8080` / `netstat -ano | findstr :8080`).
   - Remember the single-instance lock: never run two instances sharing the same bot token or Palace ChromaDB directory simultaneously.
4. **Palace Engine, Lock & Knowledge Graph Health (MemPalace 3.12+):**
   - ChromaDB (`<data_root>/palace`) and the SQLite Knowledge Graph (`<data_root>/knowledge_graph.sqlite3`) must never point at the same file path.
   - Check `<data_root>/palace/.aedelgard_engine.json` and `GET http://127.0.0.1:8080/api/palace/upgrade` if an engine upgrade or rollback was interrupted (an older Shell refuses a newer palace version to prevent silent corruption).
   - Check `GET http://127.0.0.1:8080/api/readiness` and `GET http://127.0.0.1:8080/api/pulse` (`memory.queue_pending`, `memory.ok`). If readiness reports a busy or wedged palace lock, check whether a miner holds `~/.mempalace/locks/mine_palace_<hash>.lock` or whether a stale process holds `palace/chroma.sqlite3` before restarting.
5. **Desktop WebView / Headless Fallback:**
   - On Windows, confirm WebView2 Runtime is present; on headless Linux boxes, `pywebview` tracebacks on boot are non-fatal as long as Tower serves `http://127.0.0.1:8080/healthz` (`200 OK`).

## Verification by Substance
- `GET http://127.0.0.1:8080/healthz` returns `200 OK` with `{"status": "ok", "service": "aedelgard-body", ...}`.
- `GET http://127.0.0.1:8080/api/readiness` returns `"ready": true`.
