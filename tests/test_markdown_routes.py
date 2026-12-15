"""The Markdown reader's door (tower/markdown_routes.py): read in three folders,
write in two, never in the sealed vault, never over a newer copy, never silently."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def tower(tmp_path):
    from flask import Flask
    from tower.markdown_routes import register_markdown_routes

    for d in ("memory/media/outbox", "memory/reports", "notarized/general", "config"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "memory/reports/plan.md").write_text("# Plan\n\nfirst\n", encoding="utf-8")
    (tmp_path / "notarized/general/brief.md").write_text("# Brief\n", encoding="utf-8")
    (tmp_path / "config/secret.md").write_text("no\n", encoding="utf-8")
    (tmp_path / "memory/reports/data.json").write_text("{}", encoding="utf-8")
    app = Flask(__name__)
    register_markdown_routes(app, tmp_path)
    return app.test_client(), tmp_path


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_reads_a_report_as_writable_text(tower):
    client, _ = tower
    r = client.get("/api/markdown?path=memory/reports/plan.md")
    d = r.get_json()
    assert r.status_code == 200 and d["ok"]
    assert d["text"] == "# Plan\n\nfirst\n" and d["sha"] == _sha(d["text"])
    assert d["writable"] is True and d["sealed"] is False and d["name"] == "plan.md"
    assert r.headers["Cache-Control"] == "no-store"


def test_a_notarized_note_reads_sealed_and_read_only(tower):
    client, _ = tower
    d = client.get("/api/markdown?path=notarized/general/brief.md").get_json()
    assert d["ok"] and d["sealed"] is True and d["writable"] is False


def test_an_absolute_path_under_the_data_root_is_cut_back(tower):
    client, root = tower
    d = client.get("/api/markdown", query_string={"path": str(root / "memory/reports/plan.md")}).get_json()
    assert d["ok"] and d["path"] == "memory/reports/plan.md"


@pytest.mark.parametrize("path,status", [
    ("config/secret.md", 403),
    ("memory/reports/../../config/secret.md", 400),
    ("/etc/passwd.md", 400),
    ("memory/reports/data.json", 400),
    ("memory/reports/missing.md", 404),
    ("", 400),
])
def test_refuses_everything_else(tower, path, status):
    client, _ = tower
    assert client.get("/api/markdown", query_string={"path": path}).status_code == status


def test_a_symlink_out_of_the_folder_is_refused(tower):
    client, root = tower
    (root / "memory/reports/escape.md").symlink_to(root / "config/secret.md")
    assert client.get("/api/markdown?path=memory/reports/escape.md").status_code == 403


def test_a_save_keeps_the_old_text_and_returns_the_new_sha(tower):
    client, root = tower
    old = "# Plan\n\nfirst\n"
    r = client.post("/api/markdown", json={"path": "memory/reports/plan.md", "text": "# Plan\n\nsecond\n", "sha": _sha(old)})
    d = r.get_json()
    assert r.status_code == 200 and d["ok"] and d["sha"] == _sha("# Plan\n\nsecond\n")
    assert (root / "memory/reports/plan.md").read_text(encoding="utf-8") == "# Plan\n\nsecond\n"
    assert d["backup"].startswith("memory/md_backups/") and d["backup"].endswith("/memory/reports/plan.md")
    assert (root / d["backup"]).read_text(encoding="utf-8") == old
    assert not list((root / "memory/reports").glob(".md-save-*"))


def test_a_save_against_an_older_copy_is_refused(tower):
    client, root = tower
    r = client.post("/api/markdown", json={"path": "memory/reports/plan.md", "text": "x", "sha": _sha("stale")})
    assert r.status_code == 409
    assert (root / "memory/reports/plan.md").read_text(encoding="utf-8") == "# Plan\n\nfirst\n"
    assert not (root / "memory/md_backups").exists()


def test_the_sealed_vault_and_new_files_are_never_written(tower):
    client, root = tower
    sealed = client.post("/api/markdown", json={"path": "notarized/general/brief.md", "text": "x", "sha": _sha("# Brief\n")})
    assert sealed.status_code == 403
    assert (root / "notarized/general/brief.md").read_text(encoding="utf-8") == "# Brief\n"
    fresh = client.post("/api/markdown", json={"path": "memory/reports/new.md", "text": "x", "sha": ""})
    assert fresh.status_code == 404 and not (root / "memory/reports/new.md").exists()
    assert client.post("/api/markdown", json={"path": "memory/reports/plan.md"}).status_code == 400


def test_the_tower_registers_the_door():
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    rules = {r.rule for r in app.url_map.iter_rules() if "POST" in r.methods}
    assert "/api/markdown" in rules
