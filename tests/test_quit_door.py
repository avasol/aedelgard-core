"""THE EXIT DOOR — quit without the tray (2026-09-30).

Root of the iMac lockout: the tray is the only way to stop the body, and when
it fails (a frozen macOS body that could not fetch its Mind ran a pre-fix tray
that never appeared) there was NO way to stop the body from the GUI — so
/Applications/Aedelgard Body.app could not be trashed or replaced. This pins
the endpoint that closes the gap.
Run: python -m pytest tests/test_quit_door.py -q
"""
from unittest.mock import patch

from tower.app import create_tower
from _tower_login import log_in


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_quit_is_refused_from_a_non_loopback_caller(tmp_path, monkeypatch):
    """A page on the internet must never be able to stop a user's body."""
    c = _client(tmp_path, monkeypatch)
    log_in(c, monkeypatch, "8.8.8.8")   # past the Tower login, quit still answers loopback only
    with patch("threading.Thread") as T:
        r = c.post("/api/quit", environ_base={"REMOTE_ADDR": "8.8.8.8"})
    assert r.status_code == 403
    assert "Local" in r.get_json()["error"]
    T.assert_not_called()


def test_quit_accepts_a_loopback_caller_and_never_blocks(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    with patch("threading.Thread") as T:
        r = c.post("/api/quit")
    assert r.status_code == 200
    assert r.get_json()["status"] == "stopping"
    # The stop runs on a background thread; the response returns immediately.
    T.assert_called_once()


def test_chat_ui_exposes_the_quit_button():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert 'id="quitBody"' in html
    assert "/api/quit" in html
