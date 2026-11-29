"""KIN LINK v1 (2026-09-30). Frozen vectors: the other body's copy of
harness/kinlink.py must reproduce them byte-for-byte (parity by construction)."""
import hashlib
import os
import stat
import sys

import pytest
from harness import kinlink as k

A, B = bytes(range(32)), bytes(range(100, 132))
PUB_A = "j0DFrbaPJWJK5bIU6nZ6bslNgp09e14a0bpvPiE4KF8"
PUB_B = "fZwkMWU5glwYluV_KBl3Rnk85gy-461H2p0HuF-lXio"
LINK_FP = "4b71-0a06-4196-5365"
LINK_KEY_SHA = "ee6abc810737dea3"
SIG = "03f969dd01d2bb82fa6e847ce7b745a6943fa22bc17e508667894dbf59c4eb22"
REPLY_SIG = "17454b6c34c95b470b65fadaa15b27ba371c9199e1186e5c9808f7a8f49c7187"  # binds FP_A
FP_A = "eedd883da0a94515"
# Galadriel's independent vector (her copy, 2026-09-30): fixed keys a1*32 / b2*32
GAL_VEC = {"pubA": "wwb7DvK_i3-TutmBVfo32ux02wxMvtpsbx26nTZVglI",
           "pubB": "20glfhI3l2p0rYz-3KACE0CP6JrGJR8bkwJF8kK1wxo",
           "link": "f818d9a42a6e1fe35b0c088e3908734ab7f473a0231df08fb0f01da4520d9a6c",
           "fp": "876b1ea83bd2e34dcff054ee62054ca355e4bc83ccfa762bb39c28e206dc6a08"}
BODY = b'{"message":"hello"}'
TS, NONCE = "1790000000", "00" * 16


def test_x25519_matches_rfc7748_alice():
    priv = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
    assert k.public_from_private(priv).hex() == \
        "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"


def test_frozen_vectors():
    pa, pb = k.public_from_private(A), k.public_from_private(B)
    assert (k.b64u(pa), k.b64u(pb)) == (PUB_A, PUB_B)
    assert k.link_fingerprint(pa, pb) == k.link_fingerprint(pb, pa) == LINK_FP
    la = k.link_key(A, pb)
    assert la == k.link_key(B, pa)                         # both sides, never sent
    assert hashlib.sha256(la).hexdigest()[:16] == LINK_KEY_SHA
    assert k.sign(la, "Galadriel", "POST", "/api/knock", BODY, ts=TS, nonce=NONCE)["X-Kin-Sig"] == SIG
    assert k.pub_fp(pa) == FP_A
    assert k.sign_reply(la, FP_A, NONCE, b'{"response":"hi"}') == REPLY_SIG


def test_galadriels_vector_reproduces_here():
    """Parity proven, not promised: her implementation, my implementation."""
    a, b = bytes([0xA1]) * 32, bytes([0xB2]) * 32
    pa, pb = k.public_from_private(a), k.public_from_private(b)
    assert (k.b64u(pa), k.b64u(pb)) == (GAL_VEC["pubA"], GAL_VEC["pubB"])
    assert k.link_key(a, pb).hex() == GAL_VEC["link"]
    assert k.link_fingerprint(pa, pb) == "-".join(GAL_VEC["fp"][i:i + 4] for i in range(0, 16, 4))
    body = b'{"from":"x","message":"hi"}'            # her exact bytes
    assert k.sign(k.link_key(a, pb), "x", "POST", "/api/knock", body, ts="1759250000",
                  nonce="00112233445566778899aabbccddeeff")["X-Kin-Sig"] == \
        "7a927454c619118fcfc996b60ee5dfb0f8ca37382f19a1b62cf27f51eabc6de6"


def test_reply_cannot_pass_as_a_request_or_another_senders_reply():
    la = k.link_key(A, k.public_from_private(B))
    s = k.sign_reply(la, FP_A, NONCE, BODY)
    assert k.verify_reply(la, FP_A, NONCE, BODY, s)
    assert not k.verify_reply(la, "ffffffffffffffff", NONCE, BODY, s)
    assert s != k.sign(la, FP_A, "POST", "/api/knock", BODY, ts=TS, nonce=NONCE)["X-Kin-Sig"]


def test_nonce_ledger_survives_a_restart(tmp_path):
    p = tmp_path / "nonces.json"
    assert k.NonceCache(path=p).add(NONCE, now=1000.0)
    assert not k.NonceCache(path=p).add(NONCE, now=1001.0)     # a fresh process still refuses
    assert k.NonceCache(path=p).add(NONCE, now=1000.0 + 2 * k.WINDOW_S + 1)   # pruned after 2 windows


def test_peer_by_fp(tmp_path):
    k.trust_peer(tmp_path, "Galadriel", PUB_B, imprinted_by="operator")
    fp = k.pub_fp(k.unb64u(PUB_B))
    assert k.peer_by_fp(k.load_peers(tmp_path), fp)[0] == "Galadriel"
    assert k.peer_by_fp(k.load_peers(tmp_path), "0" * 16) == (None, None)


def _link():
    return k.link_key(A, k.public_from_private(B))


def test_verify_accepts_once_then_refuses_replay():
    h = k.sign(_link(), "Galadriel", "POST", "/api/knock", BODY, ts=TS, nonce=NONCE)
    n = k.NonceCache()
    assert k.verify(_link(), "POST", "/api/knock", BODY, h, n, now=int(TS)) == (True, "ok")
    assert k.verify(_link(), "POST", "/api/knock", BODY, h, n, now=int(TS)) == (False, "replayed nonce")


@pytest.mark.parametrize("mutate,reason", [
    (lambda h, b: (h, b + b" "), "bad signature"),                       # body tampered
    (lambda h, b: ({**h, "X-Kin-Sig": "0" * 64}, b), "bad signature"),
    (lambda h, b: ({**h, "X-Kin-Ts": str(int(TS) - 301)}, b), "stale or future timestamp"),
    (lambda h, b: ({**h, "X-Kin-Nonce": "short"}, b), "malformed kin headers"),
    (lambda h, b: ({}, b), "malformed kin headers"),
])
def test_verify_refuses(mutate, reason):
    h = k.sign(_link(), "Galadriel", "POST", "/api/knock", BODY, ts=TS, nonce=NONCE)
    h2, b2 = mutate(h, BODY)
    assert k.verify(_link(), "POST", "/api/knock", b2, h2, k.NonceCache(), now=int(TS)) == (False, reason)


def test_wrong_link_key_fails():
    stranger = k.link_key(bytes(range(200, 232)), k.public_from_private(B))
    h = k.sign(stranger, "Galadriel", "POST", "/api/knock", BODY, ts=TS, nonce=NONCE)
    assert k.verify(_link(), "POST", "/api/knock", BODY, h, k.NonceCache(), now=int(TS))[1] == "bad signature"


def test_identity_created_once_private(tmp_path):
    priv, pub = k.load_or_create_identity(tmp_path / "kin")
    assert k.load_or_create_identity(tmp_path / "kin") == (priv, pub)
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(tmp_path / "kin" / "identity.key").st_mode) == 0o600
    c = k.card("PeerA", pub)
    assert set(c) == {"kin", "v", "pub", "fp"} and k.b64u(priv) not in str(c)


def test_identity_never_rides_in_the_mind_zip(tmp_path):
    import io
    import zipfile
    from harness.mind_sync import build_mind_zip
    kin = tmp_path / "config" / "kin"
    k.load_or_create_identity(kin)
    k.trust_peer(kin, "Galadriel", PUB_B, imprinted_by="operator")
    (tmp_path / "config" / "SOUL.md").write_text("soul", encoding="utf-8")
    names = zipfile.ZipFile(io.BytesIO(build_mind_zip(tmp_path))).namelist()
    assert not any(n.endswith("identity.key") for n in names), names
    assert any(n.endswith("kin/peers.json") for n in names), names


def test_trust_and_revoke(tmp_path):
    rec = k.trust_peer(tmp_path, "Galadriel", PUB_B, imprinted_by="operator")
    assert rec["imprinted_by"] == "operator" and k.load_peers(tmp_path)["Galadriel"]["pub"] == PUB_B
    with pytest.raises(ValueError):
        k.trust_peer(tmp_path, "Bad", k.b64u(b"short"), imprinted_by="operator")
    assert k.revoke_peer(tmp_path, "Galadriel") and k.load_peers(tmp_path) == {}
