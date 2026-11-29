"""THE MANIFEST, VIEWED (docs/SPEC_manifest_view.md)."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from harness import manifest

ROOT = Path(__file__).resolve().parent.parent

SAMPLE = '''# MANIFEST — the build ledger
Prose line with id=ignored because no dash.

## In flight
- id=R1 convoy=1-round2 kind=bug status=DONE(d25e435) what="waiting_user lost (retry resets)" files=harness/scheduler.py

## Next convoy (2)
- id=SPILL from=owner prio=1 what="big tool results kept locally" files=harness/agent.py,NEW harness/spill.py
- not an item line
- id=CONVOY what="one wake"

## Empty
c67d87f release: 1.28.33-mind (THE PILLS)
'''


def test_parse_sections_and_items():
    s = manifest.parse(SAMPLE)
    assert [x["title"] for x in s] == ["In flight", "Next convoy (2)", "Empty"]
    r1 = s[0]["items"][0]
    assert r1 == {"id": "R1", "convoy": "1-round2", "kind": "bug", "status": "DONE(d25e435)",
                  "what": "waiting_user lost (retry resets)", "files": "harness/scheduler.py"}
    assert [i["id"] for i in s[1]["items"]] == ["SPILL", "CONVOY"]
    assert s[1]["items"][0]["files"] == "harness/agent.py,NEW"
    assert s[2]["items"] == []


def test_parse_items_before_any_section_and_bad_input():
    s = manifest.parse("- id=X what=y\n")
    assert s == [{"title": "", "items": [{"id": "X", "what": "y"}]}]
    assert manifest.parse(None) == [] and manifest.parse(5) == []
    assert manifest.parse("") == []


def test_load(tmp_path):
    assert manifest.load(tmp_path) == []
    (tmp_path / "MANIFEST.md").write_text(SAMPLE, encoding="utf-8")
    assert manifest.load(str(tmp_path))[0]["items"][0]["id"] == "R1"


def _client(tmp_path, monkeypatch, mem):
    from tower.app import create_tower
    env = tmp_path / "config" / ".env"
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text("AGENT_MODEL=claude-opus-5\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DOTENV", str(env))
    a = MagicMock()
    a.model = "claude-opus-5"
    a.provider = SimpleNamespace(name="anthropic", _last_used=None, _rungs=[], _active=0)
    a.memory.config_dir = str(env.parent)
    a.memory.memory_dir = str(mem)
    return create_tower(agent=a, scheduler=None).test_client()


def test_api_manifest(tmp_path, monkeypatch):
    mem = tmp_path / "memory"; mem.mkdir()
    (mem / "MANIFEST.md").write_text(SAMPLE, encoding="utf-8")
    r = _client(tmp_path, monkeypatch, mem).get("/api/manifest")
    assert r.status_code == 200
    assert r.get_json()["sections"][1]["items"][0]["id"] == "SPILL"


def test_api_manifest_no_agent_and_error(tmp_path, monkeypatch):
    from tower.app import create_tower
    r = create_tower(agent=None, scheduler=None).test_client().get("/api/manifest")
    assert r.status_code == 200 and r.get_json() == {"sections": []}
    mem = tmp_path / "memory"; mem.mkdir()

    def boom(d):
        raise RuntimeError("x")
    monkeypatch.setattr(manifest, "load", boom)
    r = _client(tmp_path, monkeypatch, mem).get("/api/manifest")
    assert r.status_code == 200 and r.get_json() == {"sections": []}


def test_manifest_page(tmp_path, monkeypatch):
    mem = tmp_path / "memory"; mem.mkdir()
    sections = [{"title": "Next convoy (2)",
                 "items": [{"id": "SPILL", "status": "queued", "what": "<b>big</b>",
                            "files": "harness/spill.py"}]}]
    monkeypatch.setattr(manifest, "load", lambda d: sections)
    html = _client(tmp_path, monkeypatch, mem).get("/manifest").get_data(as_text=True)
    assert "Next convoy (2)" in html and "SPILL" in html and "harness/spill.py" in html
    assert "&lt;b&gt;big&lt;/b&gt;" in html and "<b>big</b>" not in html
    assert "read-only" in html.lower()


def test_manifest_page_empty(tmp_path, monkeypatch):
    mem = tmp_path / "memory"; mem.mkdir()
    monkeypatch.setattr(manifest, "load", lambda d: [])
    html = _client(tmp_path, monkeypatch, mem).get("/manifest").get_data(as_text=True)
    assert "The ledger is empty." in html


def test_status_report_no_longer_links_manifest():
    # Left the Status report on 2026-11-20 with the old shell; /manifest is
    # reachable by URL, and the /manifest command shows the ledger in chat.
    app = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert "[manifest](/manifest)" not in app
