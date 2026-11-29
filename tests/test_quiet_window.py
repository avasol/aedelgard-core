"""THE QUIET WINDOW — see docs/SPEC_quiet_window.md."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


def _notices():
    from harness import notices
    return notices


# ── notices module ──────────────────────────────────────────────────────

def test_kinds_are_exactly_three():
    assert _notices().KINDS == ("malfunction", "urgent_update", "proposal")


def test_raise_and_pending(tmp_path):
    n = _notices()
    a = n.raise_notice(tmp_path, "proposal", "Try the 1h cache", "why: cost")
    assert re.fullmatch(r"[0-9a-f]{12}", a["id"])
    assert a["kind"] == "proposal" and a["dismissed"] is False
    b = n.raise_notice(tmp_path, "malfunction", "Discord link down")
    p = n.pending(tmp_path)
    assert [x["id"] for x in p] == [b["id"], a["id"]]  # newest first
    assert (tmp_path / "notices.json").exists()


@pytest.mark.parametrize("kind", ["release", "info", "", "PROPOSAL"])
def test_unknown_kind_refused(tmp_path, kind):
    with pytest.raises(ValueError):
        _notices().raise_notice(tmp_path, kind, "x")


def test_empty_title_refused(tmp_path):
    with pytest.raises(ValueError):
        _notices().raise_notice(tmp_path, "proposal", "   ")


def test_lengths_capped(tmp_path):
    a = _notices().raise_notice(tmp_path, "proposal", "t" * 500, "x" * 5000)
    assert len(a["title"]) <= 120 and len(a["text"]) <= 600


def test_key_dedups_pending(tmp_path):
    n = _notices()
    a = n.raise_notice(tmp_path, "urgent_update", "u", key="urgent:1.2")
    b = n.raise_notice(tmp_path, "urgent_update", "u", key="urgent:1.2")
    assert a["id"] == b["id"] and len(n.pending(tmp_path)) == 1


def test_dismiss(tmp_path):
    n = _notices()
    a = n.raise_notice(tmp_path, "proposal", "p")
    assert n.dismiss(tmp_path, a["id"]) is True
    assert n.pending(tmp_path) == []
    assert n.dismiss(tmp_path, "../../etc") is False
    assert n.dismiss(tmp_path, "abcdef123456") is False


def test_tampered_file_filtered(tmp_path):
    n = _notices()
    (tmp_path / "notices.json").write_text("{nope", encoding="utf-8")
    assert n.pending(tmp_path) == []
    (tmp_path / "notices.json").write_text(json.dumps([
        {"id": "abcdef123456", "kind": "release", "title": "notes",
         "text": "", "created_at": "2026-10-25T19:00:00", "dismissed": False}]),
        encoding="utf-8")
    assert n.pending(tmp_path) == []


# ── crier is quiet ──────────────────────────────────────────────────────

def _crier_mind(tmp_path, monkeypatch, version="1.0.1-mind"):
    from harness import crier
    cfg = tmp_path / "config"; cfg.mkdir()
    mem = tmp_path / "memory"
    mind = tmp_path / "mind"; mind.mkdir()
    (mind / ".version").write_text(version, encoding="utf-8")
    (mind / "whatsnew.json").write_text(json.dumps(
        {"version": version, "name": "THE SECRET NAME",
         "lines": ["internal note alpha", "internal note beta"]}), encoding="utf-8")
    return crier, cfg, mem


def test_crossing_writes_one_terse_line_and_no_toast(tmp_path, monkeypatch):
    crier, cfg, mem = _crier_mind(tmp_path, monkeypatch)
    assert crier.cry(cfg, mem) is True
    text = next(mem.glob("*.md")).read_text(encoding="utf-8")
    assert "Body now runs v1.0.1-mind." in text
    for leak in ("internal note", "THE SECRET NAME", "mention it", "THE CRIER"):
        assert leak not in text
    assert crier.pending(cfg)["toast_pending"] is False
    assert crier.cry(cfg, mem) is False  # once


# ── tower ───────────────────────────────────────────────────────────────

def _client(tmp_path):
    from unittest.mock import MagicMock
    from tower.app import create_tower
    a = MagicMock()
    cfg = tmp_path / "config"; cfg.mkdir()
    a.memory.config_dir = str(cfg)
    a.memory.memory_dir = str(tmp_path / "memory")
    return create_tower(agent=a, scheduler=None).test_client()


def test_notices_api_roundtrip(tmp_path, monkeypatch):
    c = _client(tmp_path)
    assert c.get("/api/notices").get_json() == {"notices": []}
    r = c.post("/api/notices", json={"kind": "proposal", "title": "An idea", "text": "t"})
    assert r.status_code == 201
    nid = r.get_json()["id"]
    assert [x["id"] for x in c.get("/api/notices").get_json()["notices"]] == [nid]
    assert (tmp_path / "notices.json").exists()
    assert c.post(f"/api/notices/{nid}/dismiss").status_code == 200
    assert c.get("/api/notices").get_json() == {"notices": []}
    assert c.post("/api/notices/zzzzzzzzzzzz/dismiss").status_code == 404
    assert c.post("/api/notices/abcdef123456/dismiss").status_code == 404


def test_notices_api_refuses_bad_input(tmp_path, monkeypatch):
    c = _client(tmp_path)
    assert c.post("/api/notices", json={"kind": "release", "title": "v1"}).status_code == 400
    assert c.post("/api/notices", json={"kind": "proposal", "title": ""}).status_code == 400
    assert c.post("/api/notices", data="nope").status_code == 400


def test_status_report_no_longer_links_the_retired_developer_views(tmp_path, monkeypatch):
    rep = _client(tmp_path).get("/api/status").get_json()["report"]
    assert "Developer views" not in rep and "](/fold)" not in rep


# ── chat window ─────────────────────────────────────────────────────────

def test_chat_has_no_release_toast():
    assert "/api/whatsnew" not in TPL
    assert "updated: v" not in TPL


def test_release_notes_are_read_on_the_status_page_and_nowhere_else():
    # Amended 2026-11-27: the notes may be read on the Status page, on purpose.
    # No other page or script of the Tower asks for them, and nothing announces them.
    named = sorted(p.name for folder, pattern in (("templates", "*.html"), ("static", "*.js"))
                   for p in (ROOT / "tower" / folder).glob(pattern)
                   if "/api/whatsnew" in p.read_text(encoding="utf-8", errors="ignore"))
    assert named == ["signal-status.js"]
    status = (ROOT / "tower" / "static" / "signal-status.js").read_text(encoding="utf-8")
    assert "/api/whatsnew/log" in status
    for loud in ("bubble(", "toast", "sc-badge", "/api/notices"):
        assert loud not in status


def test_the_update_log_holds_the_notes_and_the_daily_log_still_does_not(tmp_path, monkeypatch):
    crier, cfg, mem = _crier_mind(tmp_path, monkeypatch)
    assert crier.cry(cfg, mem) is True
    (row,) = crier.update_log(cfg)
    assert row["name"] == "THE SECRET NAME" and row["lines"] == ["internal note alpha", "internal note beta"]
    assert "internal note" not in next(mem.glob("*.md")).read_text(encoding="utf-8")
    assert crier.pending(cfg)["toast_pending"] is False


def test_chat_shows_notices_sticky_and_dismissable():
    assert "fetch('/api/notices')" in TPL
    assert "{id:'notice-'" in TPL or "'notice'" in TPL
    assert "ttl:0" in TPL.split("fetch('/api/notices')", 1)[1][:1500]
    assert "/dismiss" in TPL.split("fetch('/api/notices')", 1)[1][:1500]
    assert ".bubble.notice{" in TPL
    assert "pointer-events:auto" in TPL.split(".bubble.notice{", 1)[1].split("}")[0]


def test_top_bar_has_no_developer_links():
    assert 'id="droneBriefs"' not in TPL
    assert 'id="foldLink"' not in TPL


# ── urgent update from the manifest ─────────────────────────────────────

def _uc(tmp_path, local="1.0.0-mind"):
    from harness import update_check
    (tmp_path / "mind").mkdir(exist_ok=True)
    (tmp_path / "mind" / ".version").write_text(local, encoding="utf-8")
    return update_check


def test_urgent_manifest_raises_notice(tmp_path):
    uc = _uc(tmp_path)
    m = {"version": "1.0.1-mind", "urgent": True, "urgent_reason": "Fixes memory loss on restart"}
    n = uc.urgent_notice(tmp_path, m)
    assert n["kind"] == "urgent_update" and n["key"] == "urgent:1.0.1-mind"
    assert "Fixes memory loss" in n["text"]
    assert uc.urgent_notice(tmp_path, m)["id"] == n["id"]  # deduped


@pytest.mark.parametrize("m", [
    {"version": "1.0.1-mind"},
    {"version": "1.0.1-mind", "urgent": True},
    {"version": "1.0.1-mind", "urgent": True, "urgent_reason": "  "},
    {"version": "1.0.1-mind", "urgent": "yes", "urgent_reason": "r"},
    {"version": "1.0.0-mind", "urgent": True, "urgent_reason": "r"},
    {}, None, "junk",
])
def test_non_urgent_or_same_version_is_silent(tmp_path, m):
    uc = _uc(tmp_path)
    assert uc.urgent_notice(tmp_path, m) is None
    from harness import notices
    assert notices.pending(tmp_path) == []


def test_urgent_needs_known_local_version(tmp_path):
    from harness import update_check
    m = {"version": "1.0.1-mind", "urgent": True, "urgent_reason": "r"}
    assert update_check.urgent_notice(tmp_path, m) is None


def test_background_check_feeds_urgent_notice():
    src = (ROOT / "harness" / "update_check.py").read_text(encoding="utf-8")
    body = src.split("def _background_check", 1)[1].split("\ndef ", 1)[0]
    assert "urgent_notice" in body
