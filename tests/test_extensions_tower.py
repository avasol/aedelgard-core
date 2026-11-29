"""EXTENSIONS P1 — the Extensions pane (SPEC_extensions.md §8). Written first."""
import json
from pathlib import Path

import pytest

from harness import extensions as ex
from tower.app import create_tower

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    d = tmp_path / "extensions" / "rhythms"
    (d / "layers").mkdir(parents=True)
    (d / "layers" / "main.md").write_text("hello\n", encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": "rhythms", "version": "1.0.0", "title": "Rhythms", "description": "t",
        "kind": "declarative", "body_min": "0.0.0",
        "contributes": {"layers": [{"file": "layers/main.md", "title": "Main"}],
                        "routines": [], "tools": [], "routes": [], "hooks": []},
        "keyring_slots": [], "requires": []}), encoding="utf-8")
    app = create_tower(agent=None, scheduler=None)
    return app.test_client(), tmp_path


def test_list(client):
    c, _ = client
    r = c.get("/api/extensions")
    assert r.status_code == 200
    rows = r.get_json()["extensions"]
    assert [x["name"] for x in rows] == ["rhythms"]
    assert rows[0]["state"] == "awaiting_approval"
    assert "warning" in r.get_json()  # the plain trust sentence for code extensions


def test_approve_then_disable(client):
    c, root = client
    assert c.post("/api/extensions/rhythms/approve").status_code == 200
    assert {e["name"]: e["state"] for e in ex.discover(root)}["rhythms"] == "enabled"
    assert c.post("/api/extensions/rhythms/disable").status_code == 200
    assert {e["name"]: e["state"] for e in ex.discover(root)}["rhythms"] == "disabled"


def test_unknown_is_404(client):
    c, _ = client
    assert c.post("/api/extensions/nope/approve").status_code == 404


def test_approve_requires_post(client):
    c, _ = client
    assert c.get("/api/extensions/rhythms/approve").status_code == 405


def test_pane_is_in_the_page():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "/api/extensions" in html
    assert "renderExtensions" in html


def test_pane_buttons_say_what_they_do():
    # Review finding 2026-10-06: the button showed the STATE ("awaiting_approval")
    # while clicking it approved; a failed extension showed a dead button.
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    i = html.index("function renderExtensions")
    body = html[i:html.index("renderExtensions();", i)]
    assert "'approve'" in body and "'disable'" in body
    assert "b.textContent=ex.state" not in body.replace(" ", "")


# ── many bodies, one mind (SPEC §12) ──────────────────────────────

def _with_routine(root):
    d = root / "extensions" / "rhythms"
    (d / "routines.json").write_text(json.dumps(
        [{"id": "council", "at": "10:00", "days": "daily", "prompt": "Hold council."}]), encoding="utf-8")
    man = json.loads((d / "extension.json").read_text())
    man["contributes"]["routines"] = ["council"]
    (d / "extension.json").write_text(json.dumps(man), encoding="utf-8")


def test_list_carries_this_body_and_the_register(client):
    c, root = client
    from harness import body_identity as bi
    me = bi.body_info(root)
    bi.register(root)
    d = c.get("/api/extensions").get_json()
    assert d["body"]["body_id"] == me["body_id"] and d["body"]["os"] == me["os"]
    assert me["body_id"] in d["bodies"]


def test_run_it_here_moves_the_home(client):
    c, root = client
    _with_routine(root)
    other = {"body_id": "elsewhere", "os": "linux", "name": "server"}
    ex.approve(root, "rhythms", body=other)
    assert ex.placement(root) == {"rhythms/council": "elsewhere"}
    r = c.post("/api/extensions/rhythms/routines/council/home")
    assert r.status_code == 200
    from harness import body_identity as bi
    assert ex.placement(root) == {"rhythms/council": bi.body_info(root)["body_id"]}


def test_run_it_here_unknown_is_404(client):
    c, _ = client
    assert c.post("/api/extensions/rhythms/routines/nope/home").status_code == 404


def test_rename_this_body(client):
    c, root = client
    r = c.post("/api/body/name", json={"name": "desk"})
    assert r.status_code == 200 and r.get_json()["body"]["name"] == "desk"
    assert c.post("/api/body/name", json={"name": ""}).status_code == 400


def test_pane_shows_homes_and_silent_bodies():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    i = html.index("function renderExtensions")
    body = html[i:i + 8000]
    for seam in ("/routines/", "/home", "run it here", "not_for_this_body", "silent since", "/api/body/name"):
        assert seam in body or seam in html, seam
