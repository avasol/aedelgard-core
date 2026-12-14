"""Mission event collection and canopy state building for The Heading Canopy."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _journal_decisions(journal_dir: Path) -> list[dict[str, Any]]:
    """Journal rows that carry an [[options: ...]] marker.

    The caller keeps only the three newest dated rows, and the journal grows
    by a file a day. So the day-files are walked newest first, the walk stops
    once three dated rows are in hand, and only marked lines are parsed.
    """
    found: list[dict[str, Any]] = []
    if not journal_dir.exists():
        return found
    dated = 0
    for jfile in sorted(journal_dir.glob("*.jsonl"), reverse=True):
        if dated >= 3:
            break
        with jfile.open("rb") as fh:
            for line in fh:
                if b"[[options:" not in line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                content = row.get("content", "")
                if "[[options:" in content:
                    options_match = re.search(r"\[\[options:\s*([^\]]+)\]\]", content)
                    found.append({
                        "kind": "decision.required",
                        "title": "Decision required",
                        "detail": options_match.group(1).strip() if options_match else "",
                        "ts": row.get("ts", ""),
                    })
                    dated += bool(row.get("ts"))
    return found


_MODEL_VENDOR_PREFIXES = (
    ("claude", "anthropic"), ("gemini", "gemini"), ("gpt", "openai"),
    ("o1", "openai"), ("o3", "openai"), ("o4", "openai"),
    ("mistral", "mistral"), ("grok", "xai"), ("deepseek", "deepseek"),
)


def _row_vendor(row: dict) -> str:
    """The REAL vendor for a ledger row — never the internal 'fallback' name.

    A row written before SPEC_fallback_provider_display can carry
    provider == "fallback" (the wrapper's dispatch name). The model id is the
    honest witness we resolve from, so the feed never says "fallback/...".
    """
    provider = row.get("provider") or "unknown"
    if provider != "fallback":
        return provider
    model = str(row.get("model", "") or "").lower()
    for prefix, vendor in _MODEL_VENDOR_PREFIXES:
        if model.startswith(prefix):
            return vendor
    return "unknown"


def collect_mission_events(data_root: Path, limit: int = 30) -> list[dict[str, Any]]:
    """Collect all mission events from the data root, balanced across families."""
    data_root = Path(data_root)

    # Collect events by family (kind)
    events_by_kind: dict[str, list[dict[str, Any]]] = {k: [] for k in (
        "adjudicator.verdict", "drone.lifecycle", "decision.required",
        "brain.thinking", "model.switched", "keyring.updated",
        "repo.touched", "compass.changed",
    )}

    # 1. adjudicator.verdict - from memory/adjudicator/*.jsonl
    adjudicator_dir = data_root / "memory" / "adjudicator"
    if adjudicator_dir.exists():
        for jfile in sorted(adjudicator_dir.glob("*.jsonl")):
            for line in jfile.read_text(encoding="utf-8").strip().split("\n"):
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    events_by_kind["adjudicator.verdict"].append({
                        "kind": "adjudicator.verdict",
                        "title": f"Jev {row.get('provider', 'adjudicator')} verdict: {row.get('decision', 'unknown')}",
                        "detail": row.get("command_redacted", ""),
                        "badge": row.get("provider", "jev"),
                        "ts": row.get("ts", ""),
                    })
                except json.JSONDecodeError:
                    pass

    # 2. drone.lifecycle - from drone/ledger.jsonl
    ledger_file = data_root / "drone" / "ledger.jsonl"
    if ledger_file.exists():
        for line in ledger_file.read_text(encoding="utf-8").strip().split("\n"):
            if not line:
                continue
            try:
                row = json.loads(line)
                if row.get("event") == "start":
                    events_by_kind["drone.lifecycle"].append({
                        "kind": "drone.lifecycle",
                        "title": f"Drone {row.get('job_id', '')[:8]} STARTED",
                        "detail": row.get("task", ""),
                        "ts": "",
                    })
                elif row.get("event") == "end":
                    job_id = row.get("job_id", "")
                    verdict = row.get("verdict", "").upper()
                    usd = float(row.get("usd", 0))
                    events_by_kind["drone.lifecycle"].append({
                        "kind": "drone.lifecycle",
                        "title": f"Drone {job_id[:8]} {verdict} (${usd:.2f})",
                        "detail": f"steps={row.get('steps', 0)} stop={row.get('stop_reason', '')}",
                        "ts": "",
                    })
            except json.JSONDecodeError:
                pass

    # 3. decision.required - from memory/journal/*.jsonl with [[options: ...]]
    events_by_kind["decision.required"] = _journal_decisions(data_root / "memory" / "journal")

    # 4. brain.thinking - from memory/cost_ledger.jsonl
    cost_ledger = data_root / "memory" / "cost_ledger.jsonl"
    if cost_ledger.exists():
        for line in cost_ledger.read_text(encoding="utf-8").strip().split("\n")[-50:]:
            if not line:
                continue
            try:
                row = json.loads(line)
                model = row.get("model", "unknown")
                provider = _row_vendor(row)
                input_tokens = row.get("input", 0)
                output_tokens = row.get("output", 0)
                events_by_kind["brain.thinking"].append({
                    "kind": "brain.thinking",
                    "title": f"Brain thinking: {provider}/{model}" + (
                        " (fallback)" if row.get("fallback") else ""),
                    "detail": f"in={input_tokens} out={output_tokens} tokens",
                    "ts": row.get("ts", ""),
                })
            except json.JSONDecodeError:
                pass

    # 5. model.switched - from keyring-audit.jsonl (caller contains _switch_model)
    keyring_audit = data_root / "keyring-audit.jsonl"
    if keyring_audit.exists():
        for line in keyring_audit.read_text(encoding="utf-8").strip().split("\n"):
            if not line:
                continue
            try:
                row = json.loads(line)
                caller = row.get("caller", "")
                if "_switch_model" in caller:
                    active = row.get("active", "")
                    models = row.get("models", {})
                    events_by_kind["model.switched"].append({
                        "kind": "model.switched",
                        "title": f"Model switched to {active}",
                        "detail": f"Available: {', '.join(models.values())}",
                        "ts": row.get("ts", ""),
                    })
            except json.JSONDecodeError:
                pass

    # 6. keyring.updated - from keyring-audit.jsonl (caller contains api_keys_add)
    if keyring_audit.exists():
        for line in keyring_audit.read_text(encoding="utf-8").strip().split("\n"):
            if not line:
                continue
            try:
                row = json.loads(line)
                caller = row.get("caller", "")
                if "api_keys_add" in caller:
                    active = row.get("active", "")
                    models = row.get("models", {})
                    events_by_kind["keyring.updated"].append({
                        "kind": "keyring.updated",
                        "title": f"Keyring updated: {active} active",
                        "detail": f"Models: {', '.join(models.values())}",
                        "ts": row.get("ts", ""),
                    })
            except json.JSONDecodeError:
                pass

    # 7. repo.touched - from config/repos.json
    for repo in _read_repos(data_root):
        events_by_kind["repo.touched"].append({
            "kind": "repo.touched",
            "title": f"Repo touched: {repo.get('slug', '')}",
            "detail": f"path={repo.get('path', '')} heading={repo.get('heading', '')}",
            "ts": "",
        })

    # 8. compass.changed - from corridors.json (active corridor)
    corridors_file = data_root / "corridors.json"
    if corridors_file.exists():
        try:
            corridors = json.loads(corridors_file.read_text(encoding="utf-8"))
            for c in corridors:
                if c.get("closed_at") is None:
                    events_by_kind["compass.changed"].append({
                        "kind": "compass.changed",
                        "title": f"Compass changed: {c.get('name', '')}",
                        "detail": c.get("bearing", ""),
                        "ts": c.get("opened_at", ""),
                    })
        except json.JSONDecodeError:
            pass

    # Sort each family by timestamp (newest first) and keep only last 3 per family
    for kind in events_by_kind:
        events_by_kind[kind].sort(key=lambda e: e.get("ts", ""), reverse=True)
        events_by_kind[kind] = events_by_kind[kind][:3]

    # Interleave: take up to 2 from each family in round-robin, then fill remaining
    interleaved: list[dict[str, Any]] = []
    kinds = list(events_by_kind.keys())
    # First pass: up to 2 from each family
    for _ in range(2):
        for kind in kinds:
            if events_by_kind[kind]:
                interleaved.append(events_by_kind[kind].pop(0))
    # Second pass: fill up to limit with remaining items across all families
    while len(interleaved) < limit:
        added = False
        for kind in kinds:
            if events_by_kind[kind]:
                interleaved.append(events_by_kind[kind].pop(0))
                added = True
                if len(interleaved) >= limit:
                    break
        if not added:
            break

    return interleaved[:limit]


def _read_scars(data_root: Path) -> list[str]:
    """Read active scars from config/SCARS.md."""
    scars_file = data_root / "config" / "SCARS.md"
    if not scars_file.exists():
        return []
    content = scars_file.read_text(encoding="utf-8")
    scars = []
    in_block = False
    for line in content.split("\n"):
        if "<!-- scars:begin -->" in line:
            in_block = True
            continue
        if "<!-- scars:end -->" in line:
            in_block = False
            continue
        if in_block and line.strip().startswith("- ["):
            # Extract scar ID like S001
            match = re.search(r"\[S(\d+)", line)
            if match:
                scars.append(f"S{match.group(1)}")
    return scars


def _read_repos(data_root: Path) -> list[dict[str, Any]]:
    """Read trusted repos from config/repos.json."""
    repos_file = data_root / "config" / "repos.json"
    if not repos_file.exists():
        return []
    try:
        raw = json.loads(repos_file.read_text(encoding="utf-8"))
        repos = raw.get("repos", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        return [
            {
                "slug": r.get("slug", ""),
                "path": r.get("path", ""),
                "trusted": r.get("trusted", False),
                "heading": r.get("heading", ""),
            }
            for r in repos
            if isinstance(r, dict)
        ]
    except json.JSONDecodeError:
        return []


def _read_waymarks(data_root: Path) -> dict[str, Any]:
    """Read waymarks from config/waymarks.json."""
    waymarks_file = data_root / "config" / "waymarks.json"
    if not waymarks_file.exists():
        return {"items": []}
    try:
        return json.loads(waymarks_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"items": []}


def _read_corridor(data_root: Path) -> dict[str, Any] | None:
    """Read active corridor from corridors.json."""
    corridors_file = data_root / "corridors.json"
    if not corridors_file.exists():
        return None
    try:
        corridors = json.loads(corridors_file.read_text(encoding="utf-8"))
        for c in corridors:
            if c.get("closed_at") is None:
                return c
    except json.JSONDecodeError:
        pass
    return None


def _read_brain(data_root: Path) -> str:
    """Read current brain model from memory/cost_ledger.jsonl."""
    cost_ledger = data_root / "memory" / "cost_ledger.jsonl"
    if not cost_ledger.exists():
        return "unknown"
    try:
        last_line = cost_ledger.read_text(encoding="utf-8").strip().split("\n")[-1]
        row = json.loads(last_line)
        return row.get("model", "unknown")
    except (json.JSONDecodeError, IndexError):
        return "unknown"


def _read_drone(data_root: Path) -> str:
    """Read drone model from drone_state.json (selected.model), falling back to LAST start row in drone/ledger.jsonl."""
    # 1. Try drone_state.json first
    drone_state_file = data_root / "drone_state.json"
    if drone_state_file.exists():
        try:
            state = json.loads(drone_state_file.read_text(encoding="utf-8"))
            selected = state.get("selected", {})
            model = selected.get("model")
            if model:
                return model
        except json.JSONDecodeError:
            pass

    # 2. Fall back to LAST "start" row in drone/ledger.jsonl
    ledger_file = data_root / "drone" / "ledger.jsonl"
    if not ledger_file.exists():
        return "unknown"
    try:
        lines = ledger_file.read_text(encoding="utf-8").strip().split("\n")
        last_start_model = "unknown"
        for line in lines:
            if not line:
                continue
            row = json.loads(line)
            if row.get("event") == "start":
                last_start_model = row.get("model", "unknown")
        return last_start_model
    except (json.JSONDecodeError, IndexError):
        pass
    return "unknown"


def build_mission_canopy_state(data_root: Path) -> dict[str, Any]:
    """Build the mission canopy state payload."""
    data_root = Path(data_root)

    # Read corridor
    corridor = _read_corridor(data_root)
    heading_name = corridor.get("name", "drifting") if corridor else "drifting"
    heading_bearing = corridor.get("bearing", "") if corridor else ""

    # Read scars
    scars = _read_scars(data_root)
    scars_summary = f"{len(scars)}/12 active scars ({', '.join(scars)})" if scars else "0/12 active scars ()"

    # Read repos
    repos = _read_repos(data_root)

    # Read brain
    brain_model = _read_brain(data_root)

    # Read drone
    drone_model = _read_drone(data_root)

    # Read waymarks
    waymarks_data = _read_waymarks(data_root)
    items = waymarks_data.get("items", [])
    done = sum(1 for w in items if w.get("done"))
    total = len(items)
    waymarks_summary = f"{done}/{total} done"

    # Collect events for as_it_is_going
    events = collect_mission_events(data_root, limit=30)

    # Build where_it_ends
    gates = ["Close corridor", "Re-aim heading", "Inspect events"]
    transition_hint = "Corridor can be closed or re-aimed when ready."

    return {
        "heading": {
            "name": heading_name,
            "is_open": corridor is not None,
            "bearing": heading_bearing,
        },
        "as_it_stands": {
            "scars_summary": scars_summary,
            "repos": repos,
            "brain": brain_model,
            "drone": drone_model,
        },
        "as_it_is_going": {
            "waymarks": items,
            "waymarks_summary": waymarks_summary,
            "events": events,
        },
        "where_it_ends": {
            "gates": gates,
            "transition_hint": transition_hint,
        },
    }