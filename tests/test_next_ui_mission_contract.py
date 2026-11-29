"""harness/mission_contract.py (Track E1-E5): a body with no mission holds an
empty contract, and the store never invents one."""
from __future__ import annotations

import json

import pytest

OPTIONS = [{"id": "keep", "label": "Keep the memories", "recommended": True},
           {"id": "fresh", "label": "Start fresh", "recommended": False}]


def test_a_body_with_no_mission_holds_an_empty_contract_and_writes_nothing(tmp_path):
    from harness.mission_contract import MissionStore

    m = MissionStore(tmp_path).get_mission()
    assert m["state"] == "draft" and m["goal"] == "" and m["subtitle"] == ""
    assert m["context_sources"] == [] and m["stepper"] == [] and m["evidence_count"] == 0
    assert m["decision"]["options"] == [] and m["decision"]["selected_option"] is None
    agr = m["agreement"]
    assert agr["outcome"] == "" and agr["completion_checks"] == []
    assert agr["spending_limit"]["spent"] == 0.0 and agr["spending_limit"]["cap"] == 0.0
    assert not (tmp_path / "config" / "mission_contract.json").exists()      # reading is not writing


def test_the_old_sample_contract_is_replaced_but_a_real_one_is_kept(tmp_path):
    from harness.mission_contract import MissionStore

    path = tmp_path / "config" / "mission_contract.json"
    path.parent.mkdir(parents=True)
    sample = {"state": "awaiting_decision", "goal": "Prepare the next release",
              "subtitle": "Compiled from your repository, project memory and release rules",
              "decision_history": [], "last_constraint": None}
    path.write_text(json.dumps(sample), encoding="utf-8")
    assert MissionStore(tmp_path).get_mission()["goal"] == ""
    assert json.loads(path.read_text(encoding="utf-8"))["goal"] == ""

    path.write_text(json.dumps(dict(sample, decision_history=[{"option_id": "preserve"}])), encoding="utf-8")
    assert MissionStore(tmp_path).get_mission()["goal"] == "Prepare the next release"   # someone acted on it: theirs


def test_a_decision_is_asked_then_approved_and_only_an_offered_option_counts(tmp_path):
    from harness.mission_contract import MissionStore

    store = MissionStore(tmp_path)
    assert store.approve_decision("keep")["state"] == "draft"                # nothing was asked
    asked = store.ask("How should the memories be handled?", OPTIONS, headline="One decision.")
    assert asked["state"] == "awaiting_decision" and len(asked["decision"]["options"]) == 2
    assert store.approve_decision("not-offered")["state"] == "awaiting_decision"
    done = store.approve_decision("fresh")
    assert done["state"] == "running" and done["decision"]["selected_option"] == "fresh"
    assert len(done["decision_history"]) == 1 and isinstance(done["decision_history"][0]["timestamp"], float)


def test_checks_need_an_artifact_and_a_set_cap_pauses(tmp_path):
    from harness.mission_contract import MissionStore

    store = MissionStore(tmp_path)
    store.add_check("changes_ready", "Changes ready to review")
    with pytest.raises(ValueError, match="artifact_ref"):
        store.set_check_status("changes_ready", True, "")
    store.set_check_status("changes_ready", True, "git:084e1f2")
    assert store.get_mission()["agreement"]["completion_checks"][0]["passed"] is True

    assert store.record_spend(5.0)["state"] == "draft"                      # no cap set: nothing pauses
    store.set_cap(6.0)
    after = store.record_spend(1.85)
    assert after["agreement"]["spending_limit"]["spent"] == pytest.approx(6.85) and after["state"] == "paused"

    store.resume()
    assert store.get_mission()["state"] == "running"
    store.pause()
    assert store.get_mission()["state"] == "paused"
    store.update_goal("Verify release candidate on clean tree")
    assert store.get_mission()["goal"] == "Verify release candidate on clean tree"
    assert store.change_direction("Keep existing schema v1")["last_constraint"] == "Keep existing schema v1"


def test_compiling_from_a_goal_counts_this_bodys_context_and_invents_nothing(tmp_path):
    from harness.mission_contract import MissionStore

    (tmp_path / "memory").mkdir(parents=True, exist_ok=True)
    (tmp_path / "memory" / "2026-11-11.md").write_text("note 1", encoding="utf-8")
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "scars.json").write_text('[{"id":"S001"},{"id":"S002"}]', encoding="utf-8")

    compiled = MissionStore(tmp_path).compile_from_goal("Ship Next UI Convoy")
    assert compiled["goal"] == "Ship Next UI Convoy" and compiled["state"] == "draft"
    assert {c["id"]: c["detail"] for c in compiled["context_sources"]} == {
        "memory": "1 file", "lessons": "2 recorded", "skills": "0 files"}
    assert compiled["decision"]["options"] == [] and compiled["agreement"]["completion_checks"] == []
