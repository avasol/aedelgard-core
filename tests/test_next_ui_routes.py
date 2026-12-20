"""Acceptance tests for Job 4: tower/next_ui.py (Track C1-C3 & Next UI API routes)."""
from __future__ import annotations

from flask import Flask


def _make_app(tmp_path):
    from tower.next_ui import register_next_ui

    app = Flask(
        __name__,
        template_folder=str(tmp_path / "templates"),
        static_folder=str(tmp_path / "static"),
    )
    (tmp_path / "templates").mkdir(parents=True, exist_ok=True)
    register_next_ui(app, agent=None, scheduler=None, data_root=tmp_path)
    return app


def test_c1_c2_c3_navigation_and_preserved_routes(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()

    res = client.get("/api/next-ui/navigation")
    assert res.status_code == 200
    data = res.get_json()

    doors = [d["id"] for d in data["maya_doors"]]
    assert doors == [
        "workspace",
        "memory",
        "persona",
        "connections",
        "settings_help",
    ]
    assert "your_mind_cards" not in data                 # the Identity & Soul page is retired
    modes = [m["id"] for m in data["workspace_modes"]]
    assert modes == ["conversation", "mission", "memory"]

    for route in ("/", "/chat", "/workspace", "/setup", "/backup", "/keys", "/media", "/delta", "/fold", "/manifest", "/drone/briefs"):
        assert route in data["preserved_routes"]


def test_next_ui_mission_and_prompt_studio_endpoints(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()

    # The workspace page is retired: its address still lands, on the chat page
    page = client.get("/workspace")
    assert page.status_code == 302 and page.headers["Location"].endswith("/chat")

    # Mission GET & POST approve
    m0 = client.get("/api/next-ui/mission").get_json()
    assert m0["goal"] == "" and m0["state"] == "draft"          # no mission was given: none is invented

    m1 = client.post("/api/next-ui/mission", json={"action": "approve", "option_id": "preserve"}).get_json()
    assert m1["state"] == "draft"                                # nothing was asked, so nothing is approved
    m2 = client.post("/api/next-ui/mission", json={"action": "update_goal", "goal": "Ship it"}).get_json()
    assert m2["goal"] == "Ship it"

    # Prompt studio GET & POST stage/apply + locked constitution error
    ps0 = client.get("/api/next-ui/prompt-studio").get_json()
    assert len(ps0["components"]) == 11
    bad = client.post("/api/next-ui/prompt-studio", json={"action": "stage", "layer_id": "constitution", "included": False})
    assert bad.status_code == 400

    staged = client.post("/api/next-ui/prompt-studio", json={"action": "stage", "layer_id": "memory", "included": False}).get_json()
    assert staged["has_staged_changes"] is True
    applied = client.post("/api/next-ui/prompt-studio", json={"action": "apply"}).get_json()
    assert applied["has_staged_changes"] is False

    # Evidence & Inheritance is retired: nothing wrote evidence, and the mind never read the list
    assert client.get("/api/next-ui/evidence").status_code == 404
    assert client.post("/api/next-ui/inheritance", json={"action": "list"}).status_code in (404, 405)
