"""Acceptance tests for The Heading Canopy dropdown in chat.html and the unified mission event ring."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from flask import Flask
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def _seed_canopy_data_root(data_root: Path) -> None:
    """Seed realistic runtime artifacts for all organ event families."""
    (data_root / "config").mkdir(parents=True, exist_ok=True)
    (data_root / "memory" / "journal").mkdir(parents=True, exist_ok=True)
    (data_root / "memory" / "adjudicator").mkdir(parents=True, exist_ok=True)
    (data_root / "drone" / "jobs" / "dfa6ad664aa3").mkdir(parents=True, exist_ok=True)
    (data_root / "palace").mkdir(parents=True, exist_ok=True)

    # 1. Active Compass corridor (corridors.json)
    (data_root / "corridors.json").write_text(
        json.dumps([
            {
                "name": "next-ui",
                "slug": "next_ui",
                "bearing": "Unify and track every UI improvement across Tower and Mission Canopy.",
                "opened_at": "2026-11-11T15:32:00+00:00",
                "closed_at": None,
                "set_by": "mind",
            }
        ]),
        encoding="utf-8",
    )

    # 2. Scars (config/SCARS.md)
    (data_root / "config" / "SCARS.md").write_text(
        "# SCARS\n<!-- scars:begin -->\n"
        "- [S001 | promoted 2026-09-20 | corridor: aedelgard] Verify shape at destination.\n"
        "- [S006 | promoted 2026-11-05 | corridor: tower-layout] Confirm instrument in play.\n"
        "<!-- scars:end -->\n",
        encoding="utf-8",
    )

    # 3. Trusted repos (config/repos.json)
    (data_root / "config" / "repos.json").write_text(
        json.dumps([
            {
                "slug": "org/aedelgard-body",
                "path": "/workspace/aedelgard-body",
                "remote_url": "https://github.com/org/aedelgard-body.git",
                "account": "operator",
                "trusted": True,
                "heading": "next_ui",
            }
        ]),
        encoding="utf-8",
    )

    # 4. Waymarks (config/waymarks.json)
    (data_root / "config" / "waymarks.json").write_text(
        json.dumps({
            "items": [
                {"text": "Inspect live organ ledgers", "done": True, "note": ""},
                {"text": "Write acceptance tests", "done": True, "note": ""},
                {"text": "Verify Heading Canopy in Chromium", "done": False, "note": ""},
            ]
        }),
        encoding="utf-8",
    )

    # 5. Jev Adjudicator audit row (memory/adjudicator/2026-11-12.jsonl)
    (data_root / "memory" / "adjudicator" / "2026-11-12.jsonl").write_text(
        json.dumps({
            "ts": "2026-11-12T16:20:00+00:00",
            "command_sha256": "abc123",
            "command_redacted": "pytest tests/test_heading_canopy.py -q",
            "tier": "yellow",
            "phase": "preflight",
            "mode": "enforce",
            "provider": "jev",
            "model_version": "jev-1.13.0",
            "assessment": {
                "provider": "jev",
                "model_version": "jev-1.13.0",
                "action": "inspect",
                "risk": 1.4,
                "exfiltration": 0.1,
                "latency_ms": 182,
                "error": None,
            },
            "decision": "yellow",
            "reasons": [],
            "latency_ms": 184,
        }) + "\n",
        encoding="utf-8",
    )

    # 6. Worker Drone ledger + brief
    (data_root / "drone" / "jobs" / "dfa6ad664aa3" / "brief.json").write_text(
        json.dumps({
            "job_id": "dfa6ad664aa3",
            "composed_at": "2026-11-12T16:15:00+00:00",
            "text": "goal=Wire live state into workspace",
        }),
        encoding="utf-8",
    )
    (data_root / "drone" / "ledger.jsonl").write_text(
        "\n".join([
            json.dumps({
                "event": "start",
                "job_id": "000000000000",
                "model": "claude-haiku-5-5",
                "source": "anthropic",
                "task": "old job",
            }),
            json.dumps({
                "event": "start",
                "job_id": "dfa6ad664aa3",
                "model": "nvidia/Nemotron-3-Ultra-550b-a55b",
                "source": "nebius",
                "task": "goal=Wire live state into workspace",
            }),
            json.dumps({
                "event": "end",
                "job_id": "dfa6ad664aa3",
                "verdict": "pass",
                "stop_reason": "finished",
                "steps": 15,
                "usd": 0.228,
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    # 7. Brain cost ledger (memory/cost_ledger.jsonl) — 40 rows to ensure one noisy ledger cannot drown out other families
    (data_root / "memory" / "cost_ledger.jsonl").write_text(
        "\n".join(
            json.dumps({
                "ts": f"2026-11-12T16:25:{i:02d}+00:00",
                "model": "gemini-4-argon",
                "provider": "gemini",
                "input": 44899 + i,
                "cache_read": 41261,
                "cache_write": 0,
                "output": 641,
                "corridor": "next-ui",
            })
            for i in range(40)
        ) + "\n",
        encoding="utf-8",
    )

    # 8. Keyring audit (keyring-audit.jsonl) — both model switch and key add
    (data_root / "keyring-audit.jsonl").write_text(
        "\n".join([
            json.dumps({
                "ts": "2026-11-12T14:00:00+00:00",
                "caller": "tower.app:_ring_save < tower.app:api_keys_add < flask.app:dispatch_request",
                "active": "gemini",
                "models": {"anthropic": "claude-opus-5-5", "gemini": "gemini-4-argon"},
            }),
            json.dumps({
                "ts": "2026-11-12T15:00:00+00:00",
                "caller": "tower.app:_ring_save < tower.app:_switch_model < tower.app:switch_model",
                "active": "gemini",
                "models": {"anthropic": "claude-opus-5-5", "gemini": "gemini-4-argon"},
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    # 9. Journal with unanswered [[options: ...]]
    (data_root / "memory" / "journal" / "2026-11-12.jsonl").write_text(
        json.dumps({
            "role": "assistant",
            "ts": "2026-11-12T16:28:00+00:00",
            "content": "Canopy is ready.\n\n[[options: Close corridor | Re-aim heading | Inspect events]]",
        }) + "\n",
        encoding="utf-8",
    )

    # 10. .env + drone_state.json
    (data_root / ".env").write_text(
        "AEDELGARD_PROVIDER=gemini\nAEDELGARD_MODEL=gemini-4-argon\n",
        encoding="utf-8",
    )
    (data_root / "drone_state.json").write_text(
        json.dumps({
            "selected": {
                "provider": "nebius",
                "model": "nvidia/Nemotron-3-Ultra-550b-a55b",
            }
        }),
        encoding="utf-8",
    )


def test_collect_mission_events_captures_all_eight_event_families(tmp_path):
    from harness.mission_events import collect_mission_events

    _seed_canopy_data_root(tmp_path)
    events = collect_mission_events(tmp_path, limit=30)
    assert isinstance(events, list)
    kinds = {e["kind"] for e in events}
    expected_kinds = {
        "adjudicator.verdict",
        "drone.lifecycle",
        "decision.required",
        "brain.thinking",
        "model.switched",
        "keyring.updated",
        "repo.touched",
        "compass.changed",
    }
    assert expected_kinds.issubset(kinds), f"Missing event kinds: {expected_kinds - kinds}"

    # Verify Jev adjudicator event carries real details
    jev_ev = next(e for e in events if e["kind"] == "adjudicator.verdict")
    assert "jev" in jev_ev["title"].lower() or "jev" in jev_ev["badge"].lower()
    assert "pytest" in jev_ev["detail"]

    # Verify Drone event carries job_id and verdict
    drone_ev = next(e for e in events if e["kind"] == "drone.lifecycle" and "PASS" in e["title"].upper())
    assert "dfa6ad66" in drone_ev["title"]
    assert "$0.23" in drone_ev["title"]


def test_build_mission_canopy_state_and_api_endpoints(tmp_path):
    from harness.mission_events import build_mission_canopy_state
    from tower.next_ui import register_next_ui

    _seed_canopy_data_root(tmp_path)
    state = build_mission_canopy_state(tmp_path)

    assert state["heading"]["name"] == "next-ui"
    assert state["heading"]["is_open"] is True
    assert "Unify and track" in state["heading"]["bearing"]

    # Column 1: as_it_stands
    stands = state["as_it_stands"]
    assert "S001" in stands["scars_summary"] or "2/12" in stands["scars_summary"]
    assert any("aedelgard-body" in r.get("slug", "") for r in stands["repos"])
    assert "gemini-4-argon" in stands["brain"]
    assert "Nemotron-3-Ultra-550b-a55b" in stands["drone"]

    # Column 2: as_it_is_going
    going = state["as_it_is_going"]
    assert len(going["waymarks"]) == 3
    assert "2/3" in going["waymarks_summary"]
    assert len(going["events"]) >= 8

    # Column 3: where_it_ends
    ends = state["where_it_ends"]
    assert "gates" in ends
    assert "transition_hint" in ends

    # Verify Flask routes
    app = Flask(
        __name__,
        template_folder=str(ROOT / "tower" / "templates"),
        static_folder=str(ROOT / "tower" / "static"),
    )
    register_next_ui(app, data_root=tmp_path)
    client = app.test_client()

    r_ev = client.get("/api/mission/events")
    assert r_ev.status_code == 200
    ev_json = r_ev.get_json()
    assert ev_json["ok"] is True
    assert len(ev_json["events"]) >= 8

    r_can = client.get("/api/mission/canopy")
    assert r_can.status_code == 200
    can_json = r_can.get_json()
    assert can_json["ok"] is True
    assert can_json["heading"]["name"] == "next-ui"
    assert len(can_json["as_it_is_going"]["events"]) >= 8


def test_browser_chat_heading_canopy_dropdown_and_event_stream(tmp_path):
    from harness.mission_events import build_mission_canopy_state

    _seed_canopy_data_root(tmp_path)
    canopy_payload = {"ok": True, **build_mission_canopy_state(tmp_path)}
    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.28.80-mind", shell_version="0.28.1"
    )
    errors: list[str] = []
    compass_posts: list[dict] = []

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/mission/canopy":
            return r.fulfill(content_type="application/json", body=json.dumps(canopy_payload))
        if path == "/api/mission/events":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({"ok": True, "events": canopy_payload["as_it_is_going"]["events"]}),
            )
        if path == "/api/compass" and r.request.method == "POST":
            body = json.loads(r.request.post_data or "{}")
            compass_posts.append(body)
            return r.fulfill(content_type="application/json", body=json.dumps({"current": None}))
        if path == "/api/compass":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({
                    "current": {"name": "next-ui", "slug": "next_ui", "bearing": canopy_payload["heading"]["bearing"]},
                    "history": [],
                    "scars": [],
                    "scars_cap": 12,
                }),
            )
        if path == "/api/model":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({
                    "provider": "gemini",
                    "current": "gemini-4-argon",
                    "models": [{"id": "gemini-4-argon", "label": "Gemini 4 Argon", "provider": "gemini"}],
                    "catalogue": {},
                }),
            )
        if path == "/api/history":
            return r.fulfill(content_type="application/json", body=json.dumps({"history": []}))
        if path == "/api/drone":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({
                    "selected": {"id": "nemotron", "model": "nvidia/Nemotron-3-Ultra-550b-a55b"},
                    "running": 0,
                    "waiting": 0,
                    "qualified": True,
                    "keyed": True,
                }),
            )
        if path == "/api/drone/tide":
            return r.fulfill(content_type="application/json", body=json.dumps({"at_work": 0, "stalled": 0, "groups": []}))
        if path == "/api/thinking/level":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({"level": "medium", "budget": 4096, "levels": ["off", "low", "medium"], "source": "measured"}),
            )
        if path == "/api/thinking":
            return r.fulfill(content_type="application/json", body=json.dumps({"on": True}))
        if path == "/api/approvals":
            return r.fulfill(content_type="application/json", body=json.dumps({"pending": [], "closed": []}))
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, timezone_id="Europe/Stockholm")
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            init = (
                "window.streams=[];window.EventSource=class{constructor(u){this.url=u;"
                "this.readyState=1;streams.push(this);}close(){this.readyState=2;}};"
                "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
            )
            page.add_init_script(init)
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_timeout(400)

            # 1. Closed by default
            assert page.is_visible("#headingCanopy") is False

            # 2. Clicking #missionModeLink unfolds The Heading Canopy at the top of chat
            page.locator("#missionModeLink").dispatch_event("click")
            page.wait_for_timeout(350)
            assert page.is_visible("#headingCanopy") is True

            canopy_box = page.locator("#headingCanopy").bounding_box()
            keybar_box = page.locator(".keybar").bounding_box()
            assert canopy_box is not None and keybar_box is not None
            assert canopy_box["height"] >= 140
            assert canopy_box["y"] >= keybar_box["y"] + keybar_box["height"] - 4

            # 3. Verify all 3 temporal columns and unified event stream are rendered
            canopy_text = page.locator("#headingCanopy").inner_text()
            assert "next-ui" in canopy_text
            assert "AS IT STANDS" in canopy_text.upper()
            assert "AS IT IS GOING" in canopy_text.upper()
            assert "WHERE IT ENDS" in canopy_text.upper()

            # Check single-line truncation on .canopy-ev and non-wrapping header buttons
            ev_box = page.locator("#canopyEvents .canopy-ev").first.bounding_box()
            reaim_box = page.locator("#canopyReaimBtn").bounding_box()
            ends_box = page.locator("#canopyEnds").bounding_box()
            assert ev_box is not None and 20 <= ev_box["height"] <= 34
            assert reaim_box is not None and reaim_box["height"] <= 38
            assert ends_box is not None and ends_box["x"] + ends_box["width"] <= canopy_box["x"] + canopy_box["width"] + 2

            # Check real organ events inside #canopyEvents
            events_text = page.locator("#canopyEvents").inner_text()
            assert "dfa6ad66" in events_text
            assert "pytest" in events_text
            assert "gemini-4-argon" in events_text
            assert "aedelgard-body" in canopy_text

            # 4. Clicking #missionModeLink again collapses the Canopy
            page.locator("#missionModeLink").dispatch_event("click")
            page.wait_for_timeout(200)
            assert page.is_visible("#headingCanopy") is False
            assert errors == []
        finally:
            browser.close()
