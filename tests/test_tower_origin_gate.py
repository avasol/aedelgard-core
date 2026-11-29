"""THE ORIGIN GATE (2026-10-07). Planner-written, protected.

The host gate (2026-09-30) stops DNS rebinding, but not a plain cross-site
request: any web page the user visits can submit a <form> to
http://127.0.0.1:<port>/... with Host 127.0.0.1. Routes that take no JSON body
(extension approve/disable) or force-parse JSON (/api/scars/<action>) would
act on it. Browsers name the requesting site in Origin and Sec-Fetch-Site;
the Tower now refuses state-changing requests that a browser marks as coming
from another site. Requests with neither header (CLI, kin knocks, tests) are
unaffected; reads (GET/HEAD/OPTIONS) are unaffected.
"""
import json
from pathlib import Path

import pytest

from tower.app import create_tower


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("TOWER_ALLOWED_HOSTS", "tower.lan")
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
    return app.test_client()


APPROVE = "/api/extensions/rhythms/approve"


@pytest.mark.parametrize("headers", [
    {"Origin": "https://evil.example"},
    {"Origin": "null"},
    {"Origin": "http://127.0.0.1.evil.example:8765"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-site"},
    {"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"},
])
def test_cross_site_post_refused(client, headers):
    r = client.post(APPROVE, headers=headers)
    assert r.status_code == 403
    assert r.get_json().get("error")


@pytest.mark.parametrize("headers", [
    {},                                                   # CLI / knock / no browser
    {"Origin": "http://127.0.0.1:8765"},
    {"Origin": "http://localhost:8765"},
    {"Origin": "http://[::1]:8765"},
    {"Origin": "http://tower.lan:8765"},                  # TOWER_ALLOWED_HOSTS
    {"Sec-Fetch-Site": "same-origin"},
    {"Sec-Fetch-Site": "none"},                           # typed in the address bar
    {"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"},
])
def test_same_origin_post_allowed(client, headers):
    r = client.post(APPROVE, headers=headers)
    assert r.status_code == 200


def test_reads_are_not_gated(client):
    r = client.get("/api/extensions", headers={"Origin": "https://evil.example",
                                               "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 200


def test_gate_covers_every_mutating_method(client):
    for method in ("put", "patch", "delete"):
        r = getattr(client, method)(APPROVE, headers={"Origin": "https://evil.example"})
        assert r.status_code == 403, method


def test_scars_force_json_is_covered(client):
    r = client.post("/api/scars/retire", data='{"id":"S001"}',
                    headers={"Content-Type": "text/plain", "Origin": "https://evil.example"})
    assert r.status_code == 403
