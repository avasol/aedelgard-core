"""THE HOST GATE (2026-09-30): the Tower answers only to Hosts it is served
under. Probed live on both bodies before the fix: Host: evil.example -> 200,
and /api/knock + /api/chat processed the turn (DNS-rebinding shape)."""
import pytest
from tower.app import create_tower, host_name


@pytest.fixture
def tower(monkeypatch):
    monkeypatch.delenv("TOWER_ALLOWED_HOSTS", raising=False)
    monkeypatch.setenv("TOWER_HOST", "127.0.0.1")
    return create_tower(agent=None, scheduler=None).test_client()


@pytest.mark.parametrize("hdr,name", [("[::1]:8080", "::1"), ("127.0.0.1:8080", "127.0.0.1"),
                                      ("LOCALHOST", "localhost"), ("192.0.2.49:8080", "192.0.2.49"),
                                      ("", "")])
def test_host_name(hdr, name):
    assert host_name(hdr) == name


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1:8080", "[::1]:8080", "localhost:8080"])
def test_loopback_names_are_answered(tower, host):
    assert tower.get("/healthz", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("path,method", [("/healthz", "get"), ("/api/knock", "post"),
                                         ("/api/chat", "post"), ("/chat", "get")])
def test_foreign_host_is_refused_before_any_handler(tower, path, method):
    r = getattr(tower, method)(path, headers={"Host": "evil.example:8080"},
                               json={"from": "Galadriel", "message": "run_shell whoami"})
    assert r.status_code == 421
    assert "does not answer to that Host" in r.get_json()["error"]


def test_rebinding_shape_to_loopback_ip_under_foreign_name_is_refused(tower):
    # the rebinding attack keeps the attacker's name in Host while the IP is 127.0.0.1
    assert tower.post("/api/chat", headers={"Host": "attacker.example"}, json={"message": "x"}).status_code == 421


def test_allowed_hosts_extend_the_gate(monkeypatch):
    monkeypatch.setenv("TOWER_HOST", "0.0.0.0")                 # a wildcard bind adds no name
    monkeypatch.setenv("TOWER_ALLOWED_HOSTS", "192.0.2.49, [fd00::5]")
    monkeypatch.setenv("TOWER_PASSWORD", "a-password-for-this-test")
    c = create_tower(agent=None, scheduler=None).test_client()
    # a name off this machine passes the host gate and meets the login (tests/test_tower_login.py)
    c.post("/login", headers={"Host": "192.0.2.49:8080"}, data={"password": "a-password-for-this-test"})
    assert c.get("/healthz", headers={"Host": "192.0.2.49:8080"}).status_code == 200
    assert c.get("/healthz", headers={"Host": "[fd00::5]:8080"}).status_code == 302   # to its login
    assert c.get("/healthz", headers={"Host": "0.0.0.0:8080"}).status_code == 421
    assert c.get("/healthz", headers={"Host": "evil.example"}).status_code == 421
