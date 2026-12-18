# When Aedelgard won't start

Work down this list in order; the first items are the most common causes.

## 1. Read `body.log`

Every start writes to `body.log` in the body's data folder. Read the last 100 lines for the traceback or the last `[shell]` / `[boot]` line.

| System | Data folder |
| --- | --- |
| Windows | `%APPDATA%\Aedelgard\` |
| macOS | `~/Library/Application Support/Aedelgard/` |
| Linux | `~/.local/share/aedelgard/` (or `$XDG_DATA_HOME/aedelgard/`) |

## 2. A Mind update that did not finish

Updates are staged in `mind.next/` and swapped in at the next start; `mind.old/` exists only while the swap runs. If `mind/` is broken and a `mind.old/` was left behind, put the old one back and start again:

```bash
mv mind mind.bad && mv mind.old mind
```

`mind/.version` shows which Mind is installed. To stop updates while you investigate, set `AEDELGARD_NO_SELF_UPDATE=1`.

## 3. Something else holds port 8080

Tower listens on `127.0.0.1:8080` (or `TOWER_PORT`). Check what holds it:

- Windows: `netstat -ano | findstr :8080`
- macOS: `lsof -i :8080`
- Linux: `ss -tlnp | grep 8080`

Only one body may use a data folder at a time.

## 4. The memory palace is locked or mid-upgrade

- The palace is `palace/` in the data folder; the knowledge graph is `knowledge_graph.sqlite3`. They must be different files.
- If a palace upgrade or rollback was interrupted, check `palace/.aedelgard_engine.json`. An older Shell refuses a newer palace on purpose, so it cannot corrupt it.
- If the body starts but is not ready, open `http://127.0.0.1:8080/api/readiness`. A busy or wedged palace lock usually means a miner still holds `~/.mempalace/locks/mine_palace_<hash>.lock`, or another process holds `palace/chroma.sqlite3`.

## 5. No window, but the body is running

On Windows the window needs the WebView2 Runtime. On a headless Linux machine a `pywebview` error at start is harmless as long as `http://127.0.0.1:8080/healthz` answers `200`.

## It works when

- `http://127.0.0.1:8080/healthz` returns `200` with `"service": "aedelgard-body"`.
- `http://127.0.0.1:8080/api/readiness` returns `"ready": true`.
