"""Log a test client in through the Tower's login gate (tower/login_routes.py),
so a test about an inner guard (approvals, reveal, quit) still reaches that
guard from an off-host address instead of stopping at the login."""

PASSWORD = "a-password-for-tests-only"


def log_in(client, monkeypatch, remote="192.168.1.20"):
    monkeypatch.setenv("TOWER_PASSWORD", PASSWORD)
    r = client.post("/login", data={"password": PASSWORD}, environ_base={"REMOTE_ADDR": remote})
    assert r.status_code == 302, r.status_code
