"""Nine Invariants Wave 3 — Missing-Sibling compare_digest UTF-8 tests (D3 siblings).

Covers Invariant 1 missing siblings found during Wave 3 audit:
  - harness/kinlink.py: verify_request, verify_reply, peer_by_fp
  - tower/keychain_routes.py: _guard_reveal header compare_digest
  - harness/edge.py: verify_file MAC compare_digest
"""
from __future__ import annotations


def test_d3_sibling_kinlink_non_ascii_does_not_raise_typeerror():
    """verify_reply and peer_by_fp must return False / (None, None) on non-ASCII
    input instead of raising TypeError from hmac.compare_digest."""
    from harness import kinlink

    assert kinlink.verify_reply(b"secret-link", "fp123", "n1", b"body", "café" * 16) is False
    assert kinlink.peer_by_fp({"peer1": {"fp": "abcd1234"}}, "café-åäö") == (None, None)


def test_d3_sibling_keychain_routes_non_ascii_header_returns_403():
    """A non-ASCII X-Aedelgard-Reveal header must return 403 cleanly, never 500
    TypeError from hmac.compare_digest."""
    from flask import Flask
    from tower.keychain_routes import reveal_guard, REVEAL_HEADER

    app = Flask(__name__)
    app.config["REVEAL_TOKEN"] = "valid-ascii-token"

    with app.test_request_context(
        "/api/keys/reveal",
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
        headers={REVEAL_HEADER: "café-åäö-token"},
    ):
        resp = reveal_guard(app)
        assert resp is not None
        _body, status = resp
        assert status == 403


def test_d3_sibling_edge_verify_file_non_ascii_mac_returns_none():
    """verify_file with non-ASCII MAC must use UTF-8 bytes in compare_digest
    and return None cleanly."""
    from harness import edge

    assert edge.verify_file("secret-token", "eyJuYW1lIjoiYSJ9.café-åäö", 1000.0) is None
