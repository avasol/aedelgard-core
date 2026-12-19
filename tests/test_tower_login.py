"""THE LOCKED DOOR: off-host requests need the Tower password; this machine
walks straight in; the Edge widget keeps its own token."""
import pytest

from tower.app import create_tower
from tower.login_routes import COOKIE, needs_login, password_file

LAN = {"REMOTE_ADDR": "192.0.2.7"}
LAN_HOST = {"Host": "192.0.2.49:8080"}


@pytest.fixture
def make(monkeypatch, tmp_path):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("TOWER_HOST", "0.0.0.0")
    monkeypatch.setenv("TOWER_ALLOWED_HOSTS", "192.0.2.49")
    monkeypatch.delenv("TOWER_PASSWORD", raising=False)

    def _make(password=None):
        if password is not None:
            monkeypatch.setenv("TOWER_PASSWORD", password)
        return create_tower(agent=None, scheduler=None)
    return _make


@pytest.mark.parametrize("host,peer,need", [
    ("127.0.0.1:8080", "127.0.0.1", False), ("localhost", "::1", False),
    ("[::1]:8080", "::ffff:127.0.0.1", False),
    ("192.0.2.49:8080", "192.0.2.7", True),     # a LAN browser
    ("localhost:8080", "172.17.0.1", True),       # a Docker port mapping
    ("tower.lan", "127.0.0.1", True),             # a proxy on this machine serving a name
    ("localhost", "", True)])
def test_who_must_log_in(host, peer, need):
    assert needs_login(host, peer) is need


def test_this_machine_needs_nothing_and_no_password_file_is_made(make):
    c = make().test_client()
    assert c.get("/healthz").status_code == 200
    assert c.get("/chat").status_code == 302 and "/login" not in c.get("/chat").location
    assert not password_file().exists()


def test_off_host_is_sent_to_login_and_api_gets_401(make):
    c = make("hunter2-but-longer").test_client()
    r = c.get("/chat?x=1", headers=LAN_HOST, environ_base=LAN)
    assert r.status_code == 302 and r.location.startswith("/login?next=/chat")
    r = c.post("/api/chat", headers=LAN_HOST, environ_base=LAN, json={"message": "run_shell whoami"})
    assert r.status_code == 401 and r.get_json()["login"] == "/login"
    assert c.get("/healthz", headers=LAN_HOST, environ_base=LAN).status_code == 302
    page = c.get("/login?next=/chat", headers=LAN_HOST, environ_base=LAN)
    assert page.status_code == 200 and b'type="password"' in page.data


def test_right_password_opens_it_wrong_one_does_not(make):
    c = make("hunter2-but-longer").test_client()
    bad = c.post("/login", headers=LAN_HOST, environ_base=LAN, data={"password": "nope", "next": "/chat"})
    assert bad.status_code == 401 and c.get_cookie(COOKIE) is None
    ok = c.post("/login", headers=LAN_HOST, environ_base=LAN,
                data={"password": "hunter2-but-longer", "next": "/chat"})
    assert ok.status_code == 302 and ok.location == "/chat"
    assert "HttpOnly" in ok.headers["Set-Cookie"] and "SameSite=Strict" in ok.headers["Set-Cookie"]
    assert c.get("/api/tower/exposure", headers=LAN_HOST, environ_base=LAN).status_code == 200
    c.post("/logout", headers=LAN_HOST, environ_base=LAN)
    assert c.get("/api/tower/exposure", headers=LAN_HOST, environ_base=LAN).status_code == 401


def test_a_new_password_ends_old_logins(make, monkeypatch):
    app = make("first-password-here")
    c = app.test_client()
    c.post("/login", headers=LAN_HOST, environ_base=LAN, data={"password": "first-password-here"})
    assert c.get("/api/tower/exposure", headers=LAN_HOST, environ_base=LAN).status_code == 200
    monkeypatch.setenv("TOWER_PASSWORD", "second-password-here")
    assert c.get("/api/tower/exposure", headers=LAN_HOST, environ_base=LAN).status_code == 401


def test_a_forged_cookie_does_not_pass(make):
    c = make("hunter2-but-longer").test_client()
    c.set_cookie(COOKIE, "0" * 64)
    assert c.get("/api/tower/exposure", headers=LAN_HOST, environ_base=LAN).status_code == 401


def test_without_tower_password_one_is_generated_privately(make):
    c = make().test_client()
    assert c.get("/api/tower/exposure", headers=LAN_HOST, environ_base=LAN).status_code == 401
    pw = password_file().read_text(encoding="utf-8").strip()
    assert len(pw) >= 20
    import os
    import stat
    if os.name == "posix":
        assert stat.S_IMODE(password_file().stat().st_mode) == 0o600
    c.post("/login", headers=LAN_HOST, environ_base=LAN, data={"password": pw})
    assert c.get("/api/tower/exposure", headers=LAN_HOST, environ_base=LAN).status_code == 200
    assert password_file().read_text(encoding="utf-8").strip() == pw   # kept, not remade


def test_next_cannot_leave_the_tower(make):
    c = make("hunter2-but-longer").test_client()
    for nxt in ("//evil.example/", "https://evil.example/", "/\\evil.example"):
        r = c.post("/login", headers=LAN_HOST, environ_base=LAN,
                   data={"password": "hunter2-but-longer", "next": nxt})
        assert r.location == "/"


def test_wrong_passwords_are_rate_limited(make):
    c = make("hunter2-but-longer").test_client()
    for _ in range(5):
        c.post("/login", headers=LAN_HOST, environ_base=LAN, data={"password": "x"})
    r = c.post("/login", headers=LAN_HOST, environ_base=LAN, data={"password": "hunter2-but-longer"})
    assert r.status_code == 429


def test_the_edge_widget_keeps_its_own_door(make):
    app = make("hunter2-but-longer")
    c = app.test_client()
    edge = getattr(app, "edge", None)
    if edge is None:
        pytest.skip("this Tower registered no Edge state")
    edge._token = "edge-token-for-tests-0123456789"
    r = c.get("/api/edge/hello", headers={**LAN_HOST, "X-Edge-Token": "edge-token-for-tests-0123456789"},
              environ_base=LAN)
    assert r.status_code == 200
    r = c.get("/api/edge/hello", headers={**LAN_HOST, "X-Edge-Token": "wrong"}, environ_base=LAN)
    assert r.status_code == 401
    assert c.options("/api/edge/hello", headers=LAN_HOST, environ_base=LAN).status_code == 204


def test_the_keys_page_sets_the_password_from_this_machine_only(make, tmp_path, monkeypatch):
    app = make()
    c = app.test_client()
    tok = {"X-Aedelgard-Reveal-Token": app.config["REVEAL_TOKEN"]}
    assert c.get("/api/tower/password").get_json()["source"] == "none"
    assert c.post("/api/tower/password", json={"password": "long-enough-pw-1"}).status_code == 403   # no token
    assert c.post("/api/tower/password", json={"password": "short"}, headers=tok).status_code == 400
    assert c.post("/api/tower/password", json={"password": "has space in it"}, headers=tok).status_code == 400
    assert c.post("/api/tower/password", json={"password": "a#comment-start"}, headers=tok).status_code == 400
    r = c.post("/api/tower/password", json={"password": "long-enough-pw-1"}, headers=tok)
    assert r.status_code == 200 and r.get_json()["source"] == "env"
    assert "TOWER_PASSWORD=long-enough-pw-1" in (tmp_path / ".env").read_text(encoding="utf-8")
    assert c.get("/api/tower/password").get_json()["source"] == "env"
    # another machine, even logged in, cannot change it
    c.post("/login", headers=LAN_HOST, environ_base=LAN, data={"password": "long-enough-pw-1"})
    far = c.post("/api/tower/password", json={"password": "another-long-pw-2"},
                 headers={**LAN_HOST, **tok}, environ_base=LAN)
    assert far.status_code == 403
    import os
    assert os.environ["TOWER_PASSWORD"] == "long-enough-pw-1"
    monkeypatch.delenv("TOWER_PASSWORD")   # the route set it directly; monkeypatch restores the rest
