"""THE OPEN DOOR: the Tower says when it is served off-host over plain HTTP,
and the loopback default stays the default."""
from __future__ import annotations

from pathlib import Path

from flask import Flask

from tower.exposure_routes import exposure, register_exposure

ROOT = Path(__file__).resolve().parents[1]


def test_loopback_is_quiet_and_an_off_host_http_address_warns(monkeypatch):
    monkeypatch.delenv("TOWER_HOST", raising=False)
    for host in ("127.0.0.1:8080", "localhost:8080", "[::1]:8080"):
        assert exposure(host, "127.0.0.1", False)["warn"] is False
    monkeypatch.setenv("TOWER_HOST", "0.0.0.0")
    d = exposure("192.168.1.20:8080", "192.168.1.31", False)
    assert d == {"reached_as": "192.168.1.20", "bind": "0.0.0.0", "off_host": True,
                 "tls": False, "auth": False, "warn": True}


def test_tls_quiets_it_but_only_a_local_proxy_may_say_so():
    assert exposure("tower.lan", "10.0.0.7", True)["warn"] is False             # TLS on the socket
    assert exposure("tower.lan", "127.0.0.1", False, "https")["warn"] is False  # TLS proxy on this machine
    assert exposure("tower.lan", "10.0.0.7", False, "https")["warn"] is True    # a header from the LAN proves nothing


def test_the_route_answers_from_the_request():
    app = Flask(__name__)
    register_exposure(app)
    c = app.test_client()
    assert c.get("/api/tower/exposure", headers={"Host": "127.0.0.1:8080"}).get_json()["warn"] is False
    assert c.get("/api/tower/exposure", headers={"Host": "192.168.1.20:8080"},
                 environ_base={"REMOTE_ADDR": "192.168.1.31"}).get_json()["warn"] is True


def test_the_default_bind_is_still_loopback():
    assert 'os.environ.get("TOWER_HOST", "127.0.0.1")' in (ROOT / "main.py").read_text(encoding="utf-8")
    launch = (ROOT / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")
    assert 'return "127.0.0.1"' in launch


def test_the_chat_page_shows_the_strip_only_when_told_to():
    from _tower_page import open_page
    ES = "window.EventSource=class{constructor(){this.readyState=1;}close(){}};"
    probe = "() => { const b = document.getElementById('towerExposure'); return b ? b.innerText : null; }"

    def fn(page):
        page.wait_for_timeout(400)
        return page.evaluate(probe)

    warn = {"reached_as": "192.168.1.20", "bind": "0.0.0.0", "off_host": True, "tls": False, "auth": False, "warn": True}
    ctx = {"signal_scripts": ["signal-bar.js", "signal-exposure.js"]}
    out, errors, _ = open_page("chat.html", "/", fn, ctx=ctx, init_script=ES,
                               api={"/api/tower/exposure": warn, "/api/history": {"history": []}})
    assert not errors, errors
    assert out and "open to the network over plain HTTP" in out and "192.168.1.20" in out
    quiet = dict(warn, off_host=False, warn=False, reached_as="127.0.0.1")
    out, errors, _ = open_page("chat.html", "/", fn, ctx=ctx, init_script=ES,
                               api={"/api/tower/exposure": quiet, "/api/history": {"history": []}})
    assert not errors, errors
    assert out is None
