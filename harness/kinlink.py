"""kinlink.py - KIN LINK v1: trust between two minds without a shared secret on the wire.

Charge (2026-09-30): negotiate the new token between the two minds,
"counting on the fact that the method we use to imprint it ourselves is in
essence another form of Aedelgard key that builds trust".

  * Each body holds an X25519 identity, generated locally (config/kin/identity.key,
    0600). Only the PUBLIC card ever crosses a channel.
  * The IMPRINT: both sides show the same link fingerprint; a human confirms they
    match, and only then is the peer trusted (config/kin/peers.json). A human
    vouches once, like an aedk.
  * The LINK KEY = HKDF(X25519(mine, theirs)) is computed on both sides and never
    transmitted, logged, journaled or exported.
  * Knocks and replies are HMAC-signed over a canonical string with timestamp +
    nonce. Identity comes from the verified key, never from a JSON field.

Standalone (stdlib + cryptography) so both bodies can carry it byte-identical;
tests/test_kinlink.py freezes vectors that prove parity.

SCOPE, stated plainly: the link AUTHENTICATES and INTEGRITY-PROTECTS. It does
NOT encrypt - confidentiality is WireGuard's. Kin requests carry no query
string (the signature covers method, path, ts, nonce and body only).
Amendments agreed 2026-09-30: X-Kin-Fp (selects the key; the
signature is the identity), sender fp bound into the reply, persistent nonce
ledger, KIN_REQUIRED closes the door even with zero peers.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

VERSION = "kin-v1"
WINDOW_S = 300
_FP_INFO = b"aedelgard-kin-fp-v1"
_LINK_INFO = b"aedelgard-kin-link-v1"
# aedk -> kin identity derivation (2026-10-19): the SAME aedk yields the same
# X25519 key on every body, so an aedk already is a kin identity - no ceremony.
# The info string binds the handle, so "AEDK-Root" (the root) and every
# desktop body ("Desktop", "Laptop", ...) derive DIFFERENT keys from it.
_AEDK_SALT = b"aedelgard-kin-aedk-salt-v1"
_AEDK_INFO = b"aedelgard-kin-from-aedk-v1:"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# -- identity -------------------------------------------------------------------
def public_from_private(priv: bytes) -> bytes:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives import serialization as s
    return X25519PrivateKey.from_private_bytes(priv).public_key().public_bytes(
        s.Encoding.Raw, s.PublicFormat.Raw)


def load_or_create_identity(kin_dir) -> tuple[bytes, bytes]:
    """(private, public) raw 32-byte keys. Creates identity.key once, 0600."""
    d = Path(kin_dir)
    d.mkdir(parents=True, exist_ok=True)
    f = d / "identity.key"
    if not f.exists():
        priv = secrets.token_bytes(32)
        fd = os.open(str(f), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(priv)
    priv = f.read_bytes()
    if len(priv) != 32:
        raise ValueError("kin identity.key is not 32 bytes")
    return priv, public_from_private(priv)


def pub_fp(pub: bytes) -> str:
    return hashlib.sha256(pub).hexdigest()[:16]


def derive_identity_from_aedk(aedk: str, handle: str = "") -> tuple[bytes, bytes]:
    """(private, public) 32-byte X25519 keys derived from an aedk.

    Deterministic: the same aedk + handle gives the same key on every body, and
    a different handle gives a different key (so the root aedk and each desktop
    body are separate kin identities of the same user). "" and "aedk" are the
    same handle - the root AEDK-Root identity."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    norm_handle = (handle or "").strip().lower() or "aedk"
    priv = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_AEDK_SALT,
        info=_AEDK_INFO + norm_handle.encode("utf-8"),
    ).derive((aedk or "").strip().encode("utf-8"))
    return priv, public_from_private(priv)


# -- pair tokens (the copy-pasteable card) ---------------------------------------
def format_pair_token(name: str, pub: bytes) -> str:
    """`kin1:<Name>:<pub_b64u>:<pub_fp>` - one line a human can carry by hand."""
    return f"kin1:{(name or '').strip()}:{b64u(pub)}:{pub_fp(pub)}"


def parse_pair_token(token: str) -> tuple[str, str, str]:
    """(name, pub_b64u, fp). Refuses anything whose fingerprint does not check."""
    raw = (token or "").strip().strip("`").strip()
    parts = raw.split(":")
    if len(parts) != 4 or parts[0].strip() != "kin1":
        raise ValueError("not a kin1 pair token")
    name, pub_b64, fp = (p.strip() for p in parts[1:])
    if not name:
        raise ValueError("pair token has no name")
    try:
        pub = unb64u(pub_b64)
    except Exception as exc:  # noqa: BLE001 - a malformed token is a refusal, not a crash
        raise ValueError("pair token public key is not valid base64") from exc
    if len(pub) != 32:
        raise ValueError("pair token public key must be 32 bytes")
    if pub_fp(pub) != fp:
        raise ValueError("pair token fingerprint mismatch")
    return name, b64u(pub), fp


def _read_json_object(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a missing/corrupt settings file is not fatal
        return {}
    return raw if isinstance(raw, dict) else {}


def ensure_kin_ready(kin_dir, name: str | None = None, aedk: str | None = None) -> dict:
    """Make this body's kin identity real, and return its plain-data card.

    Identity precedence: an existing identity.key wins (never rotated), else the
    aedk derives one deterministically, else a random one is minted. When an aedk
    is present the root `AEDK-Root` key is imprinted as a trusted peer, so the
    user's Aedelgard key (and every desktop body sharing that aedk) is kin to
    this body out of the box.
    """
    d = Path(kin_dir)
    d.mkdir(parents=True, exist_ok=True)
    settings = _read_json_object(d / "settings.json")
    legacy = _read_json_object(d / "drop.json")
    my_name = (name or settings.get("as") or legacy.get("as") or "Body").strip()

    if (d / "identity.key").exists():
        priv, pub = load_or_create_identity(d)
        source = "identity.key"
    elif aedk and aedk.strip():
        priv, pub = derive_identity_from_aedk(aedk, my_name)
        # Raw 32 bytes, the format load_or_create_identity / kin_drop read. The
        # public card carries the base64 form; the private key never leaves here.
        f = d / "identity.key"
        fd = os.open(str(f), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(priv)
        source = "aedk"
    else:
        priv, pub = load_or_create_identity(d)
        source = "random"

    drop_dir = (settings.get("drop_dir") or legacy.get("drop_dir")
                or str(d.parent.parent / "drop"))
    settings["as"] = my_name
    settings["drop_dir"] = drop_dir
    (d / "settings.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")
    # The kin watch reads drop.json; keep the watcher in step on a body that has
    # no legacy file of its own.
    if not (d / "drop.json").exists():
        (d / "drop.json").write_text(
            json.dumps({"as": my_name, "drop_dir": drop_dir}, indent=2), encoding="utf-8")
    Path(drop_dir).mkdir(parents=True, exist_ok=True)

    root_pub = None
    if aedk and aedk.strip():
        _, root_pub = derive_identity_from_aedk(aedk, "")
        if my_name.lower() != "aedk-root":
            trust_peer(d, "AEDK-Root", b64u(root_pub), imprinted_by="aedk")

    return {
        "name": my_name,
        "pub": b64u(pub),
        "fp": pub_fp(pub),
        "source": source,
        "pair_token": format_pair_token(my_name, pub),
        "aedk_pair_token": (format_pair_token("AEDK-Root", root_pub)
                            if root_pub is not None else None),
        "aedk_link_fp": (link_fingerprint(pub, root_pub)
                         if root_pub is not None else None),
    }


def card(name: str, pub: bytes) -> dict:
    """The public card - the only thing that crosses a channel."""
    return {"kin": name, "v": 1, "pub": b64u(pub), "fp": pub_fp(pub)}


# -- the imprint + the link -----------------------------------------------------
def link_fingerprint(pub_a: bytes, pub_b: bytes) -> str:
    """Same on both sides; shown to the human who imprints. 4 groups of 4 hex."""
    h = hashlib.sha256(_FP_INFO + b"".join(sorted([pub_a, pub_b]))).hexdigest()[:16]
    return "-".join(h[i:i + 4] for i in range(0, 16, 4))


def link_key(my_priv: bytes, peer_pub: bytes) -> bytes:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    shared = X25519PrivateKey.from_private_bytes(my_priv).exchange(
        X25519PublicKey.from_public_bytes(peer_pub))
    my_pub = public_from_private(my_priv)
    salt = hashlib.sha256(b"".join(sorted([my_pub, peer_pub]))).digest()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=_LINK_INFO).derive(shared)


# -- signing --------------------------------------------------------------------
def canonical(method: str, path: str, ts: str, nonce: str, body: bytes) -> bytes:
    return "\n".join([VERSION, method.upper(), path, ts, nonce,
                      hashlib.sha256(body or b"").hexdigest()]).encode()


def sign(link: bytes, sender_fp: str, method: str, path: str, body: bytes,
         ts: str | None = None, nonce: str | None = None) -> dict:
    """Headers for a signed knock. X-Kin-Fp = the SENDER's pub_fp: it only
    selects which peer key to try; the HMAC is what proves identity."""
    ts = ts or str(int(time.time()))
    nonce = nonce or secrets.token_hex(16)
    sig = hmac.new(link, canonical(method, path, ts, nonce, body), hashlib.sha256).hexdigest()
    return {"X-Kin-Fp": sender_fp, "X-Kin-Ts": ts, "X-Kin-Nonce": nonce, "X-Kin-Sig": sig}


class NonceCache:
    """Nonces seen within the window - a replayed knock is refused."""

    def __init__(self, window_s: int = WINDOW_S, path=None):
        """path: optional JSON ledger so a restart cannot reopen replay
        inside the window (Galadriel's amendment)."""
        self.window_s, self._seen, self._lock = window_s, {}, threading.Lock()
        self.path = Path(path) if path else None
        if self.path and self.path.exists():
            try:
                self._seen = {str(n): float(t) for n, t in
                              json.loads(self.path.read_text(encoding="utf-8")).items()}
            except Exception:
                self._seen = {}

    def add(self, nonce: str, now: float) -> bool:
        """True if fresh (and records it); False if already seen."""
        with self._lock:
            for n, t in list(self._seen.items()):
                if now - t > 2 * self.window_s:
                    del self._seen[n]
            if nonce in self._seen:
                return False
            self._seen[nonce] = now
            if self.path:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(self._seen), encoding="utf-8")
                    os.replace(tmp, self.path)
                except Exception:
                    pass
            return True


def _cmp_bytes(value) -> bytes:
    """UTF-8 bytes for hmac.compare_digest.

    compare_digest refuses two non-ASCII str operands (TypeError) and refuses
    str vs bytes, so both sides of every comparison are normalized here: a
    broken or non-ASCII header can only ever be "not equal", never a crash.
    """
    if isinstance(value, bytes):
        return value
    if not isinstance(value, str):
        value = "" if value is None else str(value)
    return value.encode("utf-8", "surrogatepass")


def verify(link: bytes, method: str, path: str, body: bytes, headers,
           nonces: NonceCache, now: float | None = None) -> tuple[bool, str]:
    """(ok, reason). Checks shape, clock window, signature, then replay."""
    now = time.time() if now is None else now
    ts, nonce, sig = (headers.get(h, "") for h in ("X-Kin-Ts", "X-Kin-Nonce", "X-Kin-Sig"))
    if not (ts.isdigit() and len(nonce) == 32 and len(sig) == 64):
        return False, "malformed kin headers"
    if abs(now - int(ts)) > WINDOW_S:
        return False, "stale or future timestamp"
    good = hmac.new(link, canonical(method, path, ts, nonce, body), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(_cmp_bytes(good), _cmp_bytes(sig).lower()):
        return False, "bad signature"
    if not nonces.add(nonce, now):
        return False, "replayed nonce"
    return True, "ok"


def sign_reply(link: bytes, sender_fp: str, nonce: str, body: bytes) -> str:
    """The replier's own fp is bound in, so a reply can never pass as a request."""
    msg = f"{VERSION}-reply\n{sender_fp}\n{nonce}\n{hashlib.sha256(body or b'').hexdigest()}".encode()
    return hmac.new(link, msg, hashlib.sha256).hexdigest()


def verify_reply(link: bytes, sender_fp: str, nonce: str, body: bytes, sig: str) -> bool:
    good = sign_reply(link, sender_fp, nonce, body)
    return hmac.compare_digest(_cmp_bytes(good), _cmp_bytes(sig).lower())


def peer_by_fp(peers: dict, fp: str):
    """(name, record) of the trusted peer whose pub_fp is `fp`, else (None, None)."""
    want = _cmp_bytes(fp)
    for name, rec in (peers or {}).items():
        got = rec.get("fp")
        if got and hmac.compare_digest(_cmp_bytes(got), want):
            return name, rec
    return None, None


# -- peers (the imprint ledger) -------------------------------------------------
def load_peers(kin_dir) -> dict:
    f = Path(kin_dir) / "peers.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except Exception:
        return {}


def trust_peer(kin_dir, name: str, pub_b64: str, imprinted_by: str) -> dict:
    """Record a peer AFTER the human confirmed the link fingerprint."""
    pub = unb64u(pub_b64)
    if len(pub) != 32:
        raise ValueError("peer public key must be 32 bytes")
    peers = load_peers(kin_dir)
    peers[name] = {"pub": pub_b64, "fp": pub_fp(pub), "imprinted_by": imprinted_by,
                   "trusted_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    d = Path(kin_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / "peers.json").write_text(json.dumps(peers, indent=2), encoding="utf-8")
    return peers[name]


def revoke_peer(kin_dir, name: str) -> bool:
    peers = load_peers(kin_dir)
    if peers.pop(name, None) is None:
        return False
    (Path(kin_dir) / "peers.json").write_text(json.dumps(peers, indent=2), encoding="utf-8")
    return True


# -- the ceremony (CLI) ---------------------------------------------------------
def _main(argv=None) -> int:
    """python -m harness.kinlink --kin-dir <data>/config/kin card NAME
                                 ... fingerprint PEER_PUB_B64
                                 ... trust NAME PEER_PUB_B64 --fp XXXX-XXXX-XXXX-XXXX --by <name>
                                 ... peers | revoke NAME
    `trust` refuses unless --fp equals the link fingerprint computed here: the
    human must have read it off BOTH screens. Never prints a private key."""
    import argparse
    ap = argparse.ArgumentParser(prog="kinlink")
    ap.add_argument("--kin-dir", required=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("card").add_argument("name")
    sub.add_parser("fingerprint").add_argument("pub")
    t = sub.add_parser("trust")
    t.add_argument("name"); t.add_argument("pub")
    t.add_argument("--fp", required=True); t.add_argument("--by", required=True)
    sub.add_parser("peers")
    sub.add_parser("revoke").add_argument("name")
    a = ap.parse_args(argv)
    if a.cmd in ("peers", "revoke"):
        if a.cmd == "revoke":
            print("revoked" if revoke_peer(a.kin_dir, a.name) else "no such peer")
        else:
            print(json.dumps(load_peers(a.kin_dir), indent=2))
        return 0
    _priv, pub = load_or_create_identity(a.kin_dir)
    if a.cmd == "card":
        print(json.dumps(card(a.name, pub)))
        return 0
    fp = link_fingerprint(pub, unb64u(a.pub))
    if a.cmd == "fingerprint":
        print(f"LINK FINGERPRINT: {fp}   (must match the other body's screen)")
        return 0
    if a.fp.strip().lower() != fp:
        print(f"REFUSED: --fp does not match this side's link fingerprint. Do not trust.")
        return 1
    rec = trust_peer(a.kin_dir, a.name, a.pub, imprinted_by=a.by)
    print(f"TRUSTED {a.name} (peer fp {rec['fp']}), imprinted by {a.by} at {rec['trusted_at']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
