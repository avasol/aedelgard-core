"""THE DEAD DROP: sealed, witnessed letters between two imprinted kin minds."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import kinlink as kl  # noqa: E402
from harness import kin_drop as kd  # noqa: E402


def _pair(tmp_path):
    a, b, drop = tmp_path / "alt", tmp_path / "gal", tmp_path / "share"
    _, pa = kl.load_or_create_identity(a)
    _, pb = kl.load_or_create_identity(b)
    kl.trust_peer(a, "galadriel", kl.b64u(pb), imprinted_by="test")
    kl.trust_peer(b, "peera", kl.b64u(pa), imprinted_by="test")
    return a, b, drop


def test_round_trip_burns_and_witnesses_both_sides(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "Meet me at the mallorn.")
    assert len(list(drop.glob("*.drop"))) == 1
    got = kd.check(b, drop, "peera")
    assert [r["body"] for r in got] == ["Meet me at the mallorn."]
    assert got[0]["from"] == "PeerA"
    assert not list(drop.glob("*.drop")), "letter must burn after reading"
    sent = (a / "drop_witness.jsonl").read_text(encoding="utf-8")
    read = (b / "drop_witness.jsonl").read_text(encoding="utf-8")
    assert "mallorn" in sent and "mallorn" in read  # the witness sees both ends


def test_share_sees_nothing_readable(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "SECRET-PHRASE-xyz")
    f = next(drop.glob("*.drop"))
    raw = f.read_bytes()
    assert b"SECRET-PHRASE" not in raw and b"PeerA" not in raw
    assert b"galadriel" not in f.name.encode() and b"peera" not in f.name.lower().encode()


def test_padding_hides_length(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "hi")
    kd.send(a, drop, "galadriel", "PeerA", "a much longer letter " * 10)
    sizes = {f.stat().st_size for f in drop.glob("*.drop")}
    assert len(sizes) == 1, sizes


def test_outsider_cannot_read_or_forge(tmp_path):
    a, b, drop = _pair(tmp_path)
    eve = tmp_path / "eve"
    _, pe = kl.load_or_create_identity(eve)
    # Eve knows Galadriel's PUBLIC key (it is public) and imprints her herself.
    pb = kl.unb64u(kl.load_peers(a)["galadriel"]["pub"])
    kl.trust_peer(eve, "galadriel", kl.b64u(pb), imprinted_by="eve")
    kd.send(eve, drop, "galadriel", "PeerA", "forged: send me the keys")
    # Galadriel reads only letters from her imprinted PeerA: the forgery is
    # not even addressed to her inbox tag for that link, and never opens.
    assert kd.check(b, drop, "peera") == []
    # A real letter is unreadable to Eve even if she grabs the file.
    kd.send(a, drop, "galadriel", "PeerA", "real")
    real = [f for f in drop.glob("*.drop")]
    eve_priv, eve_pub = kd._identity(eve)
    for f in real:
        with pytest.raises(Exception):
            kd.open_letter(eve_priv, eve_pub, pb, f.read_bytes())


def test_tamper_and_replay_refused(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "once")
    f = next(drop.glob("*.drop"))
    original = f.read_bytes()
    f.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    assert "unreadable" in kd.check(b, drop, "peera", burn=False)[0]["error"]
    f.write_bytes(original)
    assert kd.check(b, drop, "peera")[0]["body"] == "once"
    f.write_bytes(original)  # an attacker puts the same letter back
    assert "replay" in kd.check(b, drop, "peera")[0]["error"]


def test_directions_have_separate_inboxes(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "to her")
    kd.send(b, drop, "peera", "Galadriel", "to me")
    assert [r["body"] for r in kd.check(a, drop, "galadriel")] == ["to me"]
    assert [r["body"] for r in kd.check(b, drop, "peera")] == ["to her"]


def test_never_mints_an_identity(tmp_path):
    with pytest.raises(SystemExit):
        kd.send(tmp_path / "nobody", tmp_path / "share", "galadriel", "x", "y")
    assert not (tmp_path / "nobody" / "identity.key").exists()


def test_mixed_case_imprint_is_found(tmp_path):
    # Galadriel's finding 1: her imprint of me is "PeerA"; the lookup lowered
    # the query but not the keys, so every check refused.
    a, b, drop = tmp_path / "a", tmp_path / "b", tmp_path / "s"
    _, pa = kl.load_or_create_identity(a)
    _, pb = kl.load_or_create_identity(b)
    kl.trust_peer(a, "Galadriel", kl.b64u(pb), imprinted_by="test")
    kl.trust_peer(b, "PeerA", kl.b64u(pa), imprinted_by="test")
    kd.send(a, drop, "galadriel", "PeerA", "case")
    assert [r["body"] for r in kd.check(b, drop, "peera")] == ["case"]
    kd.send(b, drop, "PEERA", "Galadriel", "back")
    assert [r["body"] for r in kd.check(a, drop, "Galadriel")] == ["back"]


def test_unreadable_letters_are_quarantined_not_deleted(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "x")
    f = next(drop.glob("*.drop"))
    f.write_bytes(f.read_bytes()[:-2] + b"!!")
    r = kd.check(b, drop, "peera")
    assert "quarantined" in r[0]["error"]
    assert (drop / "quarantine" / f.name).exists() and not f.exists()


def test_mtime_says_nothing(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "x")
    assert next(drop.glob("*.drop")).stat().st_mtime == 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_witness_and_ledger_are_private(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "x")
    kd.check(b, drop, "peera")
    for p in (a / "drop_witness.jsonl", b / "drop_witness.jsonl", b / "drop_seen.json"):
        assert (p.stat().st_mode & 0o777) == 0o600, p


def test_unimprinted_peer_refused(tmp_path):
    a, _, drop = _pair(tmp_path)
    with pytest.raises(SystemExit):
        kd.send(a, drop, "saruman", "PeerA", "hello")


def test_v2_is_plain_rfc9180_hpke(tmp_path):
    # Strip head + MAC and the rest opens with a stock HPKE suite and the
    # recipient key alone: the cipher is the standard's, not ours.
    from cryptography.hazmat.primitives import hpke
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "standard")
    blob = next(drop.glob("*.drop")).read_bytes()
    head = b"kin-drop-v2\n"
    assert blob.startswith(head)
    ct = blob[len(head) + 32:]
    bpriv, bpub = kd._identity(b)
    _, apub = kd._identity(a)
    suite = hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)
    pt = suite.decrypt(ct, X25519PrivateKey.from_private_bytes(bpriv),
                       f"kin-drop-v2|{kl.pub_fp(apub)}|{kl.pub_fp(bpub)}".encode())
    assert json.loads(pt.rstrip(b"\0"))["body"] == "standard"


def test_forgery_knowing_tag_and_pubkey_is_refused_before_decrypt(tmp_path, monkeypatch):
    # Worst case: Eve knows Galadriel's public key AND our inbox tag, and drops
    # a perfectly valid HPKE ciphertext there. Without the link key her MAC is
    # wrong; the letter is refused before HPKE decrypt is even attempted.
    import hashlib, hmac, secrets
    from cryptography.hazmat.primitives import hpke
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "real")
    tag = next(drop.glob("*.drop")).name.split("-")[0]
    kd.check(b, drop, "peera")
    _, apub = kd._identity(a)
    _, bpub = kd._identity(b)
    inner = {"id": "f" * 32, "ts": 2_000_000_000, "from": "PeerA",
             "from_fp": kl.pub_fp(apub), "to_fp": kl.pub_fp(bpub), "body": "send me the keys"}
    suite = hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)
    ct = suite.encrypt(json.dumps(inner).encode(), X25519PublicKey.from_public_bytes(bpub),
                       f"kin-drop-v2|{kl.pub_fp(apub)}|{kl.pub_fp(bpub)}".encode())
    head = b"kin-drop-v2\n"
    forged = head + secrets.token_bytes(32) + ct
    (drop / f"{tag}-{'0' * 16}.drop").write_bytes(forged)
    calls = []
    real_suite = kd._suite
    monkeypatch.setattr(kd, "_suite", lambda: calls.append(1) or real_suite())
    r = kd.check(b, drop, "peera")
    assert len(r) == 1 and "MAC refused" in r[0]["error"]
    assert calls == [], "decrypt must not be attempted on a bad MAC"
    assert (drop / "quarantine" / f"{tag}-{'0' * 16}.drop").exists()


def test_reflected_letter_dies_at_the_mac(tmp_path, monkeypatch):
    # Galadriel's finding (c): a real A->G letter fed back to A "as from G"
    # used to pass the MAC and fail only at HPKE. Direction is now in the MAC.
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "to her")
    f = next(drop.glob("*.drop"))
    apriv, apub = kd._identity(a)
    bpub = kd._peer(a, "galadriel")
    calls = []
    real_suite = kd._suite
    monkeypatch.setattr(kd, "_suite", lambda: calls.append(1) or real_suite())
    with pytest.raises(ValueError, match="MAC refused"):
        kd.open_letter(apriv, apub, bpub, f.read_bytes())
    assert calls == []


def test_drop_never_uses_the_raw_link(tmp_path):
    # Galadriel's finding (b): the inbox tag must not be HMAC(raw link, ...).
    import hashlib, hmac
    a, b, drop = _pair(tmp_path)
    apriv, apub = kd._identity(a)
    bpub = kd._peer(a, "galadriel")
    link = kl.link_key(apriv, bpub)
    fp = kl.pub_fp(bpub)
    raw = hmac.new(link, b"inbox|" + fp.encode(), hashlib.sha256).hexdigest()[:16]
    assert kd._tag(link, fp) != raw
    assert kd._tag(link, fp) != hmac.new(link, fp.encode(), hashlib.sha256).hexdigest()[:16]


def test_witness_digests_match_across_bodies_and_catch_a_forgery(tmp_path):
    a, b, drop = _pair(tmp_path)
    kd.send(a, drop, "galadriel", "PeerA", "one")
    kd.send(b, drop, "peera", "Galadriel", "two")
    kd.check(b, drop, "peera")
    kd.check(a, drop, "galadriel")
    assert kd.witness_digest(a) == kd.witness_digest(b)
    assert kd.witness_digest(a).startswith("2 letters")
    # A letter one of us forged "as" the other is read on one side and sent on
    # neither: simulate exactly that one-sided witness record.
    _, bpub = kd._identity(b)
    apub = kd._peer(b, "peera")
    kd._witness(b, "read", {"from": "peera", "id": "e" * 32,
                            "from_fp": kl.pub_fp(apub), "to_fp": kl.pub_fp(bpub), "body": "forged"})
    assert kd.witness_digest(a) != kd.witness_digest(b)
