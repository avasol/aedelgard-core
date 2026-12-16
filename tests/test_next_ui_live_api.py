"""Fast API acceptance tests for harness/workspace_live.py and GET /api/next-ui/live."""
from __future__ import annotations

import json
from pathlib import Path

from flask import Flask

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "tower" / "templates"
STATIC_DIR = ROOT / "tower" / "static"


def _seed_live_data_root(tmp_path: Path) -> None:
    # Real shape written by harness/compass.py: a JSON list of corridor dicts
    corridors = [
        {
            "name": "old-corridor",
            "slug": "old_corridor",
            "bearing": "Closed corridor.",
            "set_by": "mind",
            "opened_at": "2026-11-10T10:00:00+01:00",
            "closed_at": "2026-11-11T15:00:00+01:00",
        },
        {
            "name": "next-ui",
            "slug": "next_ui",
            "bearing": "Wire /workspace to real runtime state: Compass, Readiness, real options/approvals, and Waymarks.",
            "set_by": "user",
            "opened_at": "2026-11-12T15:00:00+01:00",
            "closed_at": None,
        },
    ]
    (tmp_path / "corridors.json").write_text(json.dumps(corridors, indent=2), encoding="utf-8")

    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    waymarks = {
        "updated_at": "2026-11-12T15:12:00+01:00",
        "items": [
            {"text": "Inspect existing next-ui tests and live state sources", "done": True, "note": None},
            {"text": "Write acceptance tests for live-state /workspace", "done": True, "note": "S004 verified"},
            {"text": "Wire /api/next-ui/live and next_ui.html to real state", "done": False, "note": None},
            {"text": "Verify in real Chromium with look() before release", "done": False, "note": None},
        ],
    }
    (cfg / "waymarks.json").write_text(json.dumps(waymarks, indent=2), encoding="utf-8")
    (cfg / "scars.json").write_text(
        json.dumps([{"id": "S001", "corridor": "aedelgard", "text": "Verify shape at destination"}]),
        encoding="utf-8",
    )

    skills_dir = tmp_path / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    (skills_dir / "mind-release.md").write_text("# mind-release\n", encoding="utf-8")
    (skills_dir / "drone-dispatch.md").write_text("# drone-dispatch\n", encoding="utf-8")

    mem_dir = tmp_path / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    (mem_dir / "2026-11-12.md").write_text(
        "- **14:25:** Released 1.28.80-mind\n- **15:11:** Wiring /workspace to real live state\n",
        encoding="utf-8",
    )

    journal_dir = mem_dir / "journal"
    journal_dir.mkdir(parents=True, exist_ok=True)
    journal_entry = {
        "id": "turn-live-01",
        "ts": "2026-11-12T15:11:00+00:00",
        "channel": "tower",
        "role": "assistant",
        "content": (
            "All live state sources are ready. How would you like to proceed?\n\n"
            "[[options: Ship live workspace | Inspect readiness checks | Continue in Chat]]"
        ),
    }
    (journal_dir / "2026-11-12.jsonl").write_text(json.dumps(journal_entry) + "\n", encoding="utf-8")


def _make_app(tmp_path: Path) -> Flask:
    from tower.next_ui import register_next_ui

    app = Flask(
        __name__,
        template_folder=str(TEMPLATE_DIR),
        static_folder=str(STATIC_DIR),
    )
    register_next_ui(app, agent=None, scheduler=None, data_root=tmp_path)
    return app


def test_workspace_live_reads_newest_journal_entry_and_clears_when_user_replies(tmp_path):
    from harness.workspace_live import build_live_workspace_state

    _seed_live_data_root(tmp_path)
    jf = tmp_path / "memory" / "journal" / "2026-11-12.jsonl"
    newer_entry = {
        "id": "turn-live-02",
        "ts": "2026-11-12T15:20:00+00:00",
        "channel": "tower",
        "role": "assistant",
        "content": "Updated state.\n\n[[options: Merge live workspace | Review screenshots]]",
    }
    with jf.open("a", encoding="utf-8") as f:
        f.write(json.dumps(newer_entry) + "\n")

    live = build_live_workspace_state(tmp_path)
    labels = [o["label"] for o in live["decision"]["options"]]
    assert labels == ["Merge live workspace", "Review screenshots"]
    assert len(live["memory_view"]["daily_entries"]) >= 2

    # Once the user replies after that assistant message, the option prompt has been answered -> idle
    user_reply = {
        "id": "turn-live-03",
        "ts": "2026-11-12T15:21:00+00:00",
        "channel": "tower",
        "role": "user",
        "content": "Merge live workspace",
    }
    with jf.open("a", encoding="utf-8") as f:
        f.write(json.dumps(user_reply) + "\n")

    live_after_reply = build_live_workspace_state(tmp_path)
    assert live_after_reply["decision"]["mode"] == "idle"


def test_live_workspace_state_reads_compass_readiness_options_and_waymarks(tmp_path):
    _seed_live_data_root(tmp_path)
    app = _make_app(tmp_path)
    client = app.test_client()

    res = client.get("/api/next-ui/live")
    assert res.status_code == 200
    live = res.get_json()

    banner = live["mission_banner"]
    assert banner["heading"] == "next-ui"
    assert banner["drifting"] is False
    assert "Wire /workspace to real runtime state" in banner["bearing"]

    cards = live["context_cards"]
    assert len(cards) == 3
    titles = " | ".join(c["title"] for c in cards)
    assert "Corridor (next_ui)" in titles
    assert "Memory" in titles
    assert "Capabilities" in titles

    dec = live["decision"]
    assert dec["mode"] == "options"
    labels = [o["label"] for o in dec["options"]]
    assert labels == ["Ship live workspace", "Inspect readiness checks", "Continue in Chat"]
    assert dec["options"][0]["recommended"] is True

    agr = live["agreement"]
    check_names = [c["name"] for c in agr["completion_checks"]]
    assert check_names == ["memory", "scheduler", "tools", "disk"]
    assert "Brain:" in agr["execution"]["summary"]

    stepper = live["stepper"]
    assert len(stepper) == 4
    assert stepper[0]["label"] == "Inspect existing next-ui tests and live state sources"
    assert stepper[0]["status"] == "done"
    assert stepper[2]["label"] == "Wire /api/next-ui/live and next_ui.html to real state"
    assert stepper[2]["status"] == "active"

    dump = json.dumps(live)
    for forbidden in (
        "Preserve existing memories",
        "Start with an empty memory",
        "Approve migration plan",
        "Repository (analyzed)",
        "12 relevant items",
        "3 rules applied",
    ):
        assert forbidden not in dump, f"Fake mockup copy {forbidden!r} leaked into live state"


def test_live_workspace_idle_and_drifting_state_when_empty(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()

    live = client.get("/api/next-ui/live").get_json()
    assert live["mission_banner"]["drifting"] is True
    assert "No active heading" in live["mission_banner"]["heading"]
    assert live["decision"]["mode"] == "idle"
    assert live["decision"]["headline"] == "No decision waiting on you."


def test_live_workspace_recomputes_fresh_per_request(tmp_path):
    _seed_live_data_root(tmp_path)
    app = _make_app(tmp_path)
    client = app.test_client()

    corridors2 = [
        {
            "name": "live-reaimed",
            "slug": "live_reaimed",
            "bearing": "Updated bearing after app boot.",
            "set_by": "user",
            "opened_at": "2026-11-12T15:25:00+01:00",
            "closed_at": None,
        }
    ]
    (tmp_path / "corridors.json").write_text(json.dumps(corridors2, indent=2), encoding="utf-8")

    live2 = client.get("/api/next-ui/live").get_json()
    assert live2["mission_banner"]["heading"] == "live-reaimed"
