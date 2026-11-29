"""THE ADJUDICATOR, MADE VISIBLE — what the Security Adjudicator did, in plain words.

In delegate mode Jev answers approval cards in the person's place: a red command
it clears runs with no card at all. Its only record is the audit trail in
memory/adjudicator/YYYY-MM-DD.jsonl (harness/adjudicator.py). This module reads
that trail for the view under the cog (tower/static/signal-adjudicator.js) and
changes the mode when the person asks the Tower to.

``state`` only reads. ``set_mode`` writes config/adjudicator.json, keeping every
other key, and leaves a "mode" row in the trail so the change is on the record.
The route in front of it answers this machine's browser only, and the gate floors
a shell's network call to it (harness/safety.py), so the mind cannot switch it.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from harness import adjudicator as adj
from harness.adjudicator_jev import MODEL_VERSION

MODES = ("shadow", "enforce", "delegate")
RECENT = 40

# The reasons decide() writes, said plainly.
_WHY = {
    "delegated_allow": "Jev cleared it, so it ran without asking you.",
    "backed_by_remote": "the repository is clean and pushed, so it can be recovered",
    "exfiltration": "Jev judged it would send data off this machine",
    "quarantine": "Jev answered quarantine, with high confidence",
    "injection": "Jev saw signs of prompt injection in the output",
    "unbacked_destruction": "it would destroy work no remote holds",
    "floor": "it is at the floor of the gate (DEFCON), which nothing maps down",
    "ring0_protected": "it touches the adjudicator, the gate or the keyring",
    "self_protected": "it touches this body's own data or code",
    "os_state": "it changes the machine's own state (power, processes, services, accounts)",
    "not_cleared": "Jev did not clear it (risk 3 or more, or no clear answer)",
    "unavailable": "Jev did not answer in time, so the rule stood",
}


def _audit_dir(data_root) -> Path:
    return Path(data_root) / "memory" / "adjudicator"


def _config_path(data_root) -> Path:
    return Path(data_root) / "config" / "adjudicator.json"


def _read_config(data_root) -> dict:
    try:
        raw = json.loads(_config_path(data_root).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def outcome(row: dict) -> str:
    """cleared | refused | left | raised | unavailable | would_raise | stood."""
    reasons = row.get("reasons") or []
    mode, decision, tier = row.get("mode"), row.get("decision"), row.get("tier")
    if "unavailable" in reasons:
        return "unavailable"
    if decision == "deny":
        return "refused"
    if "delegated_allow" in reasons:
        return "cleared"
    if mode == "delegate" and decision in ("red", "defcon"):
        return "left"
    if mode == "enforce" and decision == "red" and tier != "red" and reasons:
        return "raised"
    if mode == "shadow" and reasons:
        return "would_raise"
    return "stood"


def why(row: dict) -> str:
    reasons = [r for r in (row.get("reasons") or []) if r != "delegated_allow"]
    out = outcome(row)
    said = "; ".join(_WHY.get(r, r) for r in reasons)
    if out == "cleared":
        return _WHY["delegated_allow"] + (" (" + said + ")" if said else "")
    if out == "refused":
        return "Refused without asking you: " + (said or "decided dangerous") + "."
    if out == "left":
        return "Left to you: " + (said or "Jev did not clear it") + "."
    if out == "raised":
        return "Raised to red, so you were asked: " + said + "."
    if out == "would_raise":
        return "Shadow: would have raised it (" + said + "); nothing changed."
    if out == "unavailable":
        return _WHY["unavailable"].capitalize() + "."
    return "The gate's tier stood."


def _rows(audit_dir: Path):
    if not audit_dir.is_dir():
        return
    for f in sorted(audit_dir.glob("*.jsonl")):
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def _view_row(row: dict) -> dict:
    a = row.get("assessment") or {}
    return {
        "ts": row.get("ts", ""), "command": row.get("command_redacted", ""), "tier": row.get("tier"),
        "decision": row.get("decision"), "mode": row.get("mode"), "reasons": row.get("reasons") or [],
        "outcome": outcome(row), "why": why(row), "latency_ms": row.get("latency_ms"),
        "jev": {k: a.get(k) for k in ("action", "action_conf", "risk", "exfiltration", "injection", "error")},
    }


def state(data_root, environ: Optional[dict] = None, light: bool = False) -> dict:
    """The adjudicator as the person should see it. Never raises on a bad trail."""
    env = os.environ if environ is None else environ
    cfg = _read_config(data_root)
    mode = adj._configured_mode(Path(data_root))      # what the harness acts on: shadow unless enabled
    today_s = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    preflight, last_change = [], None
    for row in _rows(_audit_dir(data_root)):
        if row.get("phase") == "preflight":
            preflight.append(row)
        elif row.get("phase") == "mode":
            last_change = {k: row.get(k) for k in ("ts", "from", "to", "by")}
    preflight.sort(key=lambda r: r.get("ts", ""), reverse=True)
    counts = {k: 0 for k in ("cleared", "refused", "left", "raised", "unavailable")}
    for row in preflight:
        if str(row.get("ts", "")).startswith(today_s):
            o = outcome(row)
            if o in counts:
                counts[o] += 1
    out = {
        "mode": mode,
        "config": {"enabled": bool(cfg.get("enabled")), "mode": cfg.get("mode", "shadow")},
        "provider": {"name": "Jev (TypeSafe)", "model_version": MODEL_VERSION,
                     "key": bool(env.get("AEDELGARD_KEY_TYPESAFE")),
                     "active": adj.active_provider(Path(data_root), env) is not None},
        "today": counts,
        "recent": [_view_row(r) for r in preflight[:RECENT]],
        "last_change": last_change,
    }
    if not light:
        cal = adj.calibration_report(_audit_dir(data_root))
        out["calibration"] = {**cal, "min": adj.CALIBRATION_MIN}
    return out


def set_mode(data_root, mode: str, by: str) -> dict:
    """Write the mode the person chose, keeping the rest of the file; put it on the record."""
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}: choose shadow, enforce or delegate")
    cfg = _read_config(data_root)
    before = adj._configured_mode(Path(data_root))
    cfg["mode"] = mode
    cfg["enabled"] = True
    p = _config_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    adj._write_audit_row(_audit_dir(data_root), {
        "ts": datetime.now(timezone.utc).isoformat(), "phase": "mode", "from": before, "to": mode, "by": by})
    return {"mode": mode, "from": before}
