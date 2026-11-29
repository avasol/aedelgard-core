"""THE HONEST DOOR, chat-side (v0.14.2): a keyless body (agent=None,
setup-only Tower) must answer with directions on EVERY chat surface —
never dereference the missing mind into a NoneType traceback.

Field wound 2026-07-10: a fresh install opened straight to /chat, accepted
"hi do you rember me", and replied 'NoneType' object has no attribute
'respond'."""

from tower.app import create_tower


def _client():
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_chat_page_redirects_keyless_to_setup():
    r = _client().get("/chat")
    assert r.status_code in (301, 302)
    assert "/setup" in r.headers["Location"]


def test_blocking_chat_api_answers_with_the_door():
    r = _client().post("/api/chat", json={"message": "hi do you rember me"})
    assert r.status_code == 409
    body = r.get_json()
    assert body["setup_required"] is True
    assert "NoneType" not in body["error"]
    assert "/setup" in body["error"]


def test_streaming_chat_api_answers_with_the_door():
    r = _client().post("/api/chat/send", json={"message": "hello"})
    assert r.status_code == 409
    assert r.get_json()["setup_required"] is True


def test_setup_accepts_admin_grk_prefix(monkeypatch, tmp_path):
    """The prefix is cosmetic on the broker (full raw string is hashed):
    admin-minted grk_ keys must reach live validation, not die at the gate."""
    import tower.app as ta
    monkeypatch.setattr(ta, "_dotenv_path", lambda: str(tmp_path / ".env"), raising=False)
    app = ta.create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    c = app.test_client()
    r = c.post("/api/setup", json={"provider": "aedelgard", "consent": True,
                                   "aedelgard_aedk": "sk-ant-oops"})
    assert r.status_code == 400
    assert "Keys page" in r.get_json()["error"]  # honest signpost, no ghost door
    assert "Anthropic brain" not in r.get_json()["error"]
