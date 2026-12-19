"""Mission Contract Store (Track E1-E5) - persists mission state to config/mission_contract.json.

A body with no mission holds an EMPTY contract: no goal, no decision, no
checks, nothing spent. The store never invents a mission. Earlier builds wrote
a sample contract ("Prepare the next release") to disk on first use; a file
that is still that untouched sample is replaced by the empty contract on load.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

_SAMPLE_GOAL = "Prepare the next release"
_SAMPLE_SUBTITLE = "Compiled from your repository, project memory and release rules"


def empty_mission() -> dict[str, Any]:
    """The contract of a body that has been given no mission."""
    return {
        "state": "draft",
        "goal": "",
        "subtitle": "",
        "context_sources": [],
        "decision": {"headline": "", "question": "", "options": [], "selected_option": None,
                     "links": [], "cta_label": "", "authority_note": ""},
        "agreement": {
            "outcome": "",
            "completion_checks": [],
            # cap 0 means no cap has been set; nothing pauses on it
            "spending_limit": {"currency": "USD", "symbol": "$", "spent": 0.0, "cap": 0.0,
                               "pause_before_exceeding": True, "is_estimate": False},
            "execution": {"mode": "", "inspect_label": "Inspect allocation ↗", "inspect_href": "/delta"},
        },
        "stepper": [],
        "evidence_count": 0,
        "decision_history": [],
        "last_constraint": None,
    }


def _is_untouched_sample(mission: Any) -> bool:
    return (isinstance(mission, dict) and mission.get("goal") == _SAMPLE_GOAL
            and mission.get("subtitle") == _SAMPLE_SUBTITLE
            and not mission.get("decision_history") and mission.get("last_constraint") is None)


def _count(path: Path, pattern: str) -> int:
    try:
        return sum(1 for _ in path.glob(pattern))
    except Exception:
        return 0


def _files(n: int) -> str:
    return f"{n} file" if n == 1 else f"{n} files"


class MissionStore:
    """Manages the mission contract state, persisted to <data_root>/config/mission_contract.json."""

    VALID_STATES = ("draft", "running", "awaiting_decision", "paused", "blocked", "failed", "completed")

    def __init__(self, data_root: Path | str):
        self.data_root = Path(data_root)
        self.config_path = self.data_root / "config" / "mission_contract.json"
        self._mission: dict[str, Any] | None = None
        self._load_or_create()

    def _load_or_create(self) -> None:
        """Load the mission from disk. Nothing on disk means the empty
        contract, held in memory: no file is written until something changes."""
        self._mission = empty_mission()
        if not self.config_path.exists():
            return
        try:
            with self.config_path.open("r", encoding="utf-8") as f:
                loaded = json.load(f)
        except Exception:
            return
        if _is_untouched_sample(loaded):
            self._save()                 # the old sample was never anyone's mission
        elif isinstance(loaded, dict):
            self._mission = loaded

    def _save(self) -> None:
        """Persist mission to disk."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with self.config_path.open("w", encoding="utf-8") as f:
            json.dump(self._mission, f, indent=2, ensure_ascii=False)

    def get_mission(self) -> dict[str, Any]:
        """Return the current mission state."""
        return self._mission

    def ask(self, question: str, options: list[dict[str, Any]], headline: str = "",
            authority_note: str = "") -> dict[str, Any]:
        """Put a decision to the person: the mission waits until one option is approved."""
        self._mission["decision"].update(headline=headline, question=question, options=list(options),
                                         selected_option=None, authority_note=authority_note)
        self._mission["state"] = "awaiting_decision"
        self._save()
        return self._mission

    def approve_decision(self, option_id: str) -> dict[str, Any]:
        """Approve one of the options on offer; the mission runs. An option
        that was not offered, or a mission that is not waiting, changes nothing."""
        if self._mission["state"] != "awaiting_decision":
            return self._mission
        if option_id not in [opt.get("id") for opt in self._mission["decision"]["options"]]:
            return self._mission
        self._mission["decision"]["selected_option"] = option_id
        self._mission["state"] = "running"
        self._mission.setdefault("decision_history", []).append({"option_id": option_id, "timestamp": time.time()})
        self._save()
        return self._mission

    def set_check_status(self, check_id: str, passed: bool, artifact_ref: str = "") -> dict[str, Any]:
        """Update a completion check status. Requires artifact_ref when passed=True."""
        if passed and not artifact_ref:
            raise ValueError("artifact_ref is required")

        for check in self._mission["agreement"]["completion_checks"]:
            if check["id"] == check_id:
                check["passed"] = passed
                if artifact_ref:
                    check["artifact_ref"] = artifact_ref
                break

        self._save()
        return self._mission

    def add_check(self, check_id: str, label: str) -> dict[str, Any]:
        """Add a completion check, not yet passed."""
        self._mission["agreement"]["completion_checks"].append(
            {"id": check_id, "label": label, "passed": False, "artifact_ref": ""})
        self._save()
        return self._mission

    def set_cap(self, cap: float) -> dict[str, Any]:
        """Set the spending cap (0 for none)."""
        self._mission["agreement"]["spending_limit"]["cap"] = max(0.0, float(cap))
        self._save()
        return self._mission

    def record_spend(self, amount: float) -> dict[str, Any]:
        """Record spending; pause when a cap is set and reached."""
        limit = self._mission["agreement"]["spending_limit"]
        limit["spent"] = round(limit["spent"] + amount, 2)

        if limit.get("pause_before_exceeding", False) and limit["cap"] > 0 and limit["spent"] >= limit["cap"]:
            self._mission["state"] = "paused"

        self._save()
        return self._mission

    def pause(self) -> dict[str, Any]:
        """Explicitly pause the mission."""
        self._mission["state"] = "paused"
        self._save()
        return self._mission

    def resume(self) -> dict[str, Any]:
        """Resume a paused mission."""
        if self._mission["state"] == "paused":
            self._mission["state"] = "running"
            self._save()
        return self._mission

    def update_goal(self, goal: str) -> dict[str, Any]:
        """Update the mission goal."""
        self._mission["goal"] = goal
        self._save()
        return self._mission

    def change_direction(self, constraint: str) -> dict[str, Any]:
        """Record a direction constraint."""
        self._mission["last_constraint"] = constraint
        self._save()
        return self._mission

    def compile_from_goal(self, goal: str) -> dict[str, Any]:
        """E5: start a fresh draft from a goal. The context sources are counted
        on this body; no decision, check or cap is made up for it."""
        self._mission = empty_mission()
        self._mission["goal"] = goal
        try:
            lessons = len(json.loads((self.data_root / "config" / "scars.json").read_text(encoding="utf-8")))
        except Exception:
            lessons = 0
        self._mission["context_sources"] = [
            {"id": "memory", "label": "Daily logs", "detail": _files(_count(self.data_root / "memory", "*.md"))},
            {"id": "lessons", "label": "Lessons", "detail": f"{lessons} recorded"},
            {"id": "skills", "label": "Skills", "detail": _files(_count(self.data_root / "skills", "*.md"))},
        ]
        self._save()
        return self._mission


def validate_mission_contract(contract: dict) -> dict:
    errors = []
    if not contract.get("goal", "").strip():
        errors.append("goal is empty")
    if not contract.get("decision", {}).get("authority_note", "").strip():
        errors.append("decision.authority_note is empty")
    if not contract.get("agreement", {}).get("outcome", "").strip():
        errors.append("agreement.outcome is empty")
    cap = contract.get("agreement", {}).get("spending_limit", {}).get("cap", 0)
    if cap <= 0:
        errors.append("spending_limit.cap must be > 0")
    for check in contract.get("agreement", {}).get("completion_checks", []):
        if check.get("passed") and not check.get("artifact_ref", "").strip():
            errors.append(f"completion_check {check.get('id')} passed but artifact_ref is empty")
    return {"valid": len(errors) == 0, "errors": errors}
