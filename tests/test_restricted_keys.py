"""THE RESTRICTED KEY — acceptance tests (written before the change).

Field wound (crossing rehearsal 2026-10-12): a real, working ElevenLabs key
(text-to-speech and voices allowed, as ElevenLabs recommends for restricted
keys) was refused on /keys as "invalid or revoked". The check called
/v1/user, which needs the user_read permission; ElevenLabs answers 401 with
detail.status = "missing_permissions" for a GOOD key that simply lacks that
one permission, and detail.status = "invalid_api_key" for a bad key.

Fix: a 401/403 whose body says missing_permissions proves the key is real:
accept it. Only a genuine rejection fails.
"""
from pathlib import Path

import httpx

from harness import key_health as kh
import _tower_source

ROOT = Path(__file__).resolve().parents[1]

MISSING = {"detail": {"type": "authentication_error", "code": "unauthorized",
                      "message": "The API key you used is missing the permission "
                                 "user_read to execute this operation.",
                      "status": "missing_permissions"}}
INVALID = {"detail": {"type": "authentication_error", "code": "unauthorized",
                      "message": "Invalid API key", "status": "invalid_api_key"}}


def _t(status, body):
    return httpx.MockTransport(lambda req: httpx.Response(status, json=body))


def test_restricted_elevenlabs_key_is_ok():
    st, why = kh.probe("elevenlabs", {"key": "sk_x"}, transport=_t(401, MISSING))
    assert st == "ok", why


def test_invalid_elevenlabs_key_still_fails():
    st, why = kh.probe("elevenlabs", {"key": "sk_x"}, transport=_t(401, INVALID))
    assert st == "failed" and "rejected" in why


def test_non_json_401_still_fails():
    t = httpx.MockTransport(lambda req: httpx.Response(401, text="nope"))
    st, _ = kh.probe("elevenlabs", {"key": "sk_x"}, transport=t)
    assert st == "failed"


def test_permission_only_helper():
    assert kh.permission_only(httpx.Response(401, json=MISSING)) is True
    assert kh.permission_only(httpx.Response(403, json=MISSING)) is True
    assert kh.permission_only(httpx.Response(401, json=INVALID)) is False
    assert kh.permission_only(httpx.Response(401, text="x")) is False
    assert kh.permission_only(httpx.Response(200, json=MISSING)) is False


def test_save_path_uses_the_same_rule():
    src = _tower_source.read()
    i = src.index("def _validate_capability_key")
    window = src[i:i + 2500]
    assert "permission_only(" in window
