"""THE VEIL — common shapes the name/shape patterns used to miss.

A secret with no provider prefix (an opaque token, a database password) was
only caught as a bare ``NAME=value`` or ``name: value`` line. The same value
in a JSON document, an Authorization header, a URL's userinfo, a command-line
flag, or an env line with anything after it went through untouched.

Every value here is made up and assembled from pieces, so no scanner reads
this file as holding a credential.
"""
from __future__ import annotations

import hashlib

import pytest

from harness.redact import redact_text

V = "q7Zr" + "T2mX9" + "bLw4K" + "cN8pYd3" + "FhJ6s"   # opaque, no known prefix
PW = "Tr0ub" + "4dor" + "x3"                           # a short password
BASIC = "dXNlcjpw" + "YXNzd29yZDEyMzQ1Ng=="


def fp(s):
    return hashlib.sha256(s.encode()).hexdigest()[:6]


LEAKING = {
    # JSON and dict literals: quoted key, quoted value, anything after.
    "json inline": f'{{"api_key": "{V}", "region": "eu"}}',
    "json pretty": f'  "password": "{V}",',
    "json last field": f'  "client_secret": "{V}"',
    "json oauth reply": f'{{"access_token":"{V}","token_type":"bearer","expires_in":3600}}',
    "python dict": f"    'token': '{V}',",
    # HTTP credentials.
    "bearer header": f"Authorization: Bearer {V}",
    "curl bearer": f'curl -H "Authorization: Bearer {V}" https://api.example.test/v1',
    "curl verbose": f"> authorization: Bearer {V}\r\n> accept: */*",
    "basic header": f"Authorization: Basic {BASIC}",
    "x-api-key header": f"x-api-key: {V}",
    # A password inside a URL.
    "database url": f"DATABASE_URL=postgres://admin:{PW}@db.internal:5432/app",
    "git remote": f"origin  https://deploy:{V}@git.example.test/x.git (fetch)",
    # An env assignment that is not alone on its line.
    "env then comment": f"SERVICE_TOKEN={V}  # rotate monthly",
    "env in a process dump": f"HOME=/root SERVICE_TOKEN={V} PATH=/bin",
    # Command-line flags.
    "flag with space": f"mytool --password {PW} --host db",
    "flag with equals": f"mytool --token={V}",
    "flag api-key": f"mytool --api-key {V} run",
}


@pytest.mark.parametrize("shape", sorted(LEAKING))
def test_secret_is_veiled_in_common_shape(shape):
    text = LEAKING[shape]
    clean, hits = redact_text(text)
    for secret in (V, PW, BASIC):
        assert secret not in clean, f"{shape}: leaked in {clean!r}"
    assert hits, f"{shape}: no hit recorded"
    assert "<REDACTED:" in clean


def test_surroundings_survive_so_the_output_stays_readable():
    clean, _ = redact_text(f'{{"api_key": "{V}", "region": "eu"}}')
    assert clean == f'{{"api_key": "<REDACTED:quoted_value:{fp(V)}>", "region": "eu"}}'
    clean, _ = redact_text(f"postgres://admin:{PW}@db.internal:5432/app")
    assert clean == f"postgres://admin:<REDACTED:url_password:{fp(PW)}>@db.internal:5432/app"
    clean, _ = redact_text(f"Authorization: Bearer {V}")
    assert clean == f"Authorization: Bearer <REDACTED:auth_header:{fp(V)}>"
    clean, _ = redact_text(f"HOME=/root SERVICE_TOKEN={V} PATH=/bin")
    assert clean == f"HOME=/root SERVICE_TOKEN=<REDACTED:inline_value:{fp(V)}> PATH=/bin"
    clean, _ = redact_text(f"mytool --password {PW} --host db")
    assert clean == f"mytool --password <REDACTED:flag_value:{fp(PW)}> --host db"


def test_same_value_same_fingerprint_in_every_shape():
    for text in LEAKING.values():
        if V in text:
            clean, _ = redact_text(text)
            assert f":{fp(V)}>" in clean, f"fingerprint differs in {clean!r}"


# What must NOT be touched: an agent reads code and config through this veil,
# and a marker in the middle of a source line breaks the edit that follows.
UNTOUCHED = [
    # code: keyword arguments, attribute access, calls
    "client = connect(user=user, password=password_from_env, timeout=30)",
    "    api_key=settings.api_key, model=model)",
    'headers = {"Authorization": f"Bearer {token}"}',
    'req.headers["Authorization"] = "Bearer " + self._token',
    "token = os.environ.get('SERVICE_TOKEN')",
    # config that names a secret word without holding one
    '{"max_tokens": 4096, "tokenizer": "cl100k_base"}',
    '{"token_type": "bearer", "password_min_length": "12"}',
    "docker login --password-stdin registry.example.test",
    "mytool --token-file /run/secrets/token --host db",
    # URLs with a port or an @ but no userinfo password
    "http://localhost:8080/users/@me",
    "ssh://git@git.example.test:2222/x.git",
    "mailto:someone@example.test",
    "10:30:00 worker@host started",
    # documentation placeholders
    "Authorization: Bearer <your token>",
    "postgres://user:<password>@host/db",
    'git clone "https://x-access-token:${GH_TOKEN}@github.com/${REPO}.git"',
    '$cloneUrl = "https://x-access-token:$token@github.com/x/y.git"',
    'mysql --password "$DB_PASSWORD" -e "select 1"',
    '{"password": "${DB_PASSWORD}"}',
    "mytool --password YOUR_PASSWORD",
    '{"api_key": "xxxxxxxxxxxxxxxx"}',
    # prose
    "The bearer of this token must rotate the password every quarter.",
]


@pytest.mark.parametrize("text", UNTOUCHED)
def test_ordinary_text_is_left_alone(text):
    clean, hits = redact_text(text)
    assert clean == text
    assert hits == []


def test_provider_shaped_secret_keeps_its_own_kind():
    """A value an earlier pattern already recognised is not relabelled."""
    ant = "sk-ant-" + "api03-" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    clean, hits = redact_text(f'{{"api_key": "{ant}"}}')
    assert clean == f'{{"api_key": "<REDACTED:anthropic:{fp(ant)}>"}}'
    assert hits == [("anthropic", fp(ant))]


def test_token_used_as_url_user_keeps_one_whole_marker():
    """`https://TOKEN@host`: the token pattern veils it first, and its marker
    (which holds colons) must not then be read as `user:password`."""
    gh = "ghp_" + "A1b2C3d4E5f6G7h8I9j0" + "K1l2M3n4O5p6Q7r8"
    clean, hits = redact_text(f"git clone https://{gh}@github.com/x/y")
    assert clean == f"git clone https://<REDACTED:github_token:{fp(gh)}>@github.com/x/y"
    assert hits == [("github_token", fp(gh))]
    # The same line shape as a git credentials file; before the fix the
    # generic NAME: value rule cut the marker and swallowed the host.
    clean, hits = redact_text(f"https://avasol:{gh}@github.com")
    assert clean == f"https://avasol:<REDACTED:github_token:{fp(gh)}>@github.com"
    assert hits == [("github_token", fp(gh))]


def test_long_runs_stay_fast():
    """Tool results can be megabytes of base64 or minified JSON."""
    import time
    blob = ('"' + "a-b_" * 60000 + '" ') + ("x=" + "A1" * 60000) + (" --" + "k-" * 60000)
    t0 = time.perf_counter()
    redact_text(blob)
    assert time.perf_counter() - t0 < 2.0
