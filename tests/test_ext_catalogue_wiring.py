"""THE CATALOGUE wiring: Tower routes, boot + daily recall check, the Browse tab.
Planner-written, protected. Contract: SPEC_extensions.md §9.6.
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import ext_catalogue as cat  # noqa: E402
from tower.app import create_tower  # noqa: E402

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
SCHED = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    agent = MagicMock()
    agent.memory.memory_dir = tmp_path / "memory"
    app = create_tower(agent, scheduler=MagicMock())
    app.config["TESTING"] = True
    return app.test_client()


def test_catalogue_list_route(tmp_path, monkeypatch):
    seen = {}

    def fake(root, fetcher=None):
        seen["root"] = root
        return {"generated": "g", "extensions": [{"name": "kit"}]}
    monkeypatch.setattr(cat, "load_index", fake)
    c = _client(tmp_path, monkeypatch)
    r = c.get("/api/extensions/catalogue")
    assert r.status_code == 200
    assert r.get_json()["extensions"] == [{"name": "kit"}]


def test_catalogue_list_route_reports_errors(tmp_path, monkeypatch):
    def boom(root, fetcher=None):
        raise cat.CatalogueError("offline")
    monkeypatch.setattr(cat, "load_index", boom)
    c = _client(tmp_path, monkeypatch)
    r = c.get("/api/extensions/catalogue")
    assert r.status_code == 502
    assert "offline" in r.get_json()["error"]


def test_install_route(tmp_path, monkeypatch):
    calls = []

    def fake(root, name, fetcher=None, replace=False):
        calls.append((name, replace))
        return {"name": name, "state": "awaiting_approval"}
    monkeypatch.setattr(cat, "install", fake)
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/extensions/catalogue/kit/install", json={"replace": True})
    assert r.status_code == 200 and r.get_json()["extension"]["state"] == "awaiting_approval"
    assert calls == [("kit", True)]


def test_install_route_errors_and_origin_gate(tmp_path, monkeypatch):
    def boom(root, name, fetcher=None, replace=False):
        raise cat.CatalogueError("sha mismatch")
    monkeypatch.setattr(cat, "install", boom)
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/extensions/catalogue/kit/install", json={})
    assert r.status_code == 400 and "sha mismatch" in r.get_json()["error"]
    r = c.post("/api/extensions/catalogue/kit/install", json={},
               headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_recall_route(tmp_path, monkeypatch):
    monkeypatch.setattr(cat, "refresh_recalls",
                        lambda root, fetcher=None: {"checked": True, "disabled": [], "error": ""})
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/extensions/catalogue/recalls")
    assert r.status_code == 200 and r.get_json()["checked"] is True


def test_scheduler_runs_recall_check():
    assert "ext_catalogue" in SCHED
    assert "load_cached_recalls(" in SCHED
    assert "refresh_recalls(" in SCHED
    assert "_recall_loop" in SCHED


def test_browse_tab_in_the_lodge():
    assert 'data-tab="cat"' in TPL and 'data-pane="cat"' in TPL
    assert "/api/extensions/catalogue" in TPL
    assert "/install" in TPL
    assert "catRows" in TPL


def test_install_route_passes_new_author(tmp_path, monkeypatch):
    calls = []

    def fake(root, name, fetcher=None, replace=False, new_author=False):
        calls.append((replace, new_author))
        return {"name": name}
    monkeypatch.setattr(cat, "install", fake)
    c = _client(tmp_path, monkeypatch)
    c.post("/api/extensions/catalogue/kit/install", json={"replace": True, "new_author": True})
    assert calls == [(True, True)]


def test_browse_tab_asks_before_a_new_author():
    assert "new_author" in TPL and "different author" in TPL
