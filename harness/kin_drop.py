"""kin_drop.py - THE DEAD DROP: sealed letters between two imprinted kin minds.

Charge (2026-10-01): a dead drop "secured to the maximum, hosted by
the agent with the best possibilities". The host is a shared folder
(always on, reachable by both minds over a private link). The host
needs NO code: the drop is a plain directory of opaque files.

What the share (or anyone who can read it) sees: a version tag, a MAC, an
HPKE encapsulated key and ciphertext padded to 1 KiB buckets. Not who wrote it,
not to whom, not what, not how long the letter is. What it DOES see (Galadriel's
correction, 2026-10-01): WHEN a letter was dropped (the file's ctime; mtime is
set to a constant but ctime cannot be), and HOW MANY letters each direction
carries (the inbox tag in the name is stable per direction).

  * Confidentiality (v2, 2026-10-02): RFC 9180 HPKE, base mode, single-shot,
    DHKEM(X25519, HKDF-SHA256) / HKDF-SHA256 / AES-256-GCM, from
    pyca/cryptography (OpenSSL). We no longer hand-roll the cipher; v1 did
    (ephemeral X25519 + HKDF + AES-GCM); v1 support removed 2026-10-02.
    info = version|from_fp|to_fp binds the direction into the key schedule.
  * Authenticity: encrypt-then-MAC. HMAC-SHA256 over head||from_fp|to_fp||hpke_ct under a key
    derived from the KIN LINK (static-static X25519, human-imprinted). Checked
    BEFORE decryption: only the two imprinted minds can write a letter that
    opens, and an outsider cannot use the recipient as a decryption oracle.
    Why not HPKE auth mode: pyca exposes base mode only, and the link MAC gives
    the same property from standard parts. Either of the pair can write a
    letter "from" the other (shared key = deniable); the witness logs on both
    bodies are the record of who actually sent what.
  * Inbox tags: file names start with HMAC(link, "inbox|" + recipient fp), so
    only the pair can tell which letters are whose.
  * Anti-replay: each letter has a random id; the reader keeps a seen-ledger and
    refuses repeats and letters older than MAX_AGE_DAYS.
  * Burn after reading: a letter that opened and verified is deleted.
  * THE WITNESS (non-negotiable, "two smiths, one witness, no whispering"):
    every letter sent or read is appended in PLAINTEXT to the local
    drop_witness.jsonl beside the kin identity, on both bodies. Sealed against
    the world, never against the user.

Limits, stated plainly: anyone with write access to the share can DELETE
letters (denial, not disclosure). No forward secrecy against a leaked
RECIPIENT key (HPKE base mode has none either). Not post-quantum.
No cryptographer has reviewed the composition; the primitives are standard. Delivery is only as prompt as the reader's next check. Timing
and volume are visible (above). Unreadable files under our tag are moved to
quarantine/, not deleted, so a forgery attempt leaves evidence.

CLI (run from an aedelgard-body checkout):
  python -m harness.kin_drop --kin-dir K --drop-dir D send --to peer_b --as PeerA --text "..."
  python -m harness.kin_drop --kin-dir K --drop-dir D check --from galadriel
  python -m harness.kin_drop --kin-dir K log [-n 20]
  python -m harness.kin_drop --kin-dir K log --digest   (compare across both bodies)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from harness import kinlink as kl

VERSION = "kin-drop-v2"
PAD = 1024
MAX_AGE_DAYS = 30
MAX_BODY = 64_000

# Man-in-the-Middle Courier Mode: an ASCII-armored block a human courier can
# relay across air-gapped bodies (paste into chat, or drop as a file).
COURIER_BEGIN = "-----BEGIN AEDELGARD KIN DROP-----"
COURIER_END = "-----END AEDELGARD KIN DROP-----"
_COURIER_RE = re.compile(
    re.escape(COURIER_BEGIN) + r"(.*?)" + re.escape(COURIER_END), re.DOTALL)
_DROP_NAME_RE = re.compile(r"[0-9a-f]{16}-[0-9a-f]{16}\.drop")


def format_courier(file_name: str, blob: bytes) -> str:
    """Armor a sealed drop blob as a human-courier-able ASCII block."""
    b64 = base64.b64encode(blob).decode("ascii")
    return f"{COURIER_BEGIN}\nfile: {file_name}\n{b64}\n{COURIER_END}"


def extract_couriers(text: str, drop_dir) -> list[str]:
    """Ingest every courier block in ``text`` into ``drop_dir``. Returns the
    list of file names written. Already-seen / already-present drops are skipped."""
    out: list[str] = []
    if not text:
        return out
    d = Path(drop_dir)
    seen_f = d / "drop_seen.json"
    seen = set()
    if seen_f.exists():
        try:
            loaded = json.loads(seen_f.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                seen = set(loaded)
        except (OSError, json.JSONDecodeError):
            seen = set()
    for m in _COURIER_RE.finditer(text):
        name = None
        payload: list[str] = []
        for line in m.group(1).splitlines():
            stripped = line.strip()
            if stripped.startswith("file:"):
                name = stripped.split(":", 1)[1].strip()
            elif stripped:
                payload.append(stripped)
        if not name or not re.fullmatch(r"[0-9a-f]{16}-[0-9a-f]{16}\.drop", name):
            continue
        if name in seen or (d / name).exists():
            continue
        try:
            blob = base64.b64decode("".join(payload))
        except Exception:  # noqa: BLE001 - a malformed courier is skipped
            continue
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / (name + ".tmp")
        tmp.write_bytes(blob)
        os.replace(tmp, d / name)
        seen.add(name)
        out.append(name)
    if out:
        _private_write(seen_f, json.dumps(sorted(seen)))
    return out


def _identity(kin_dir) -> tuple[bytes, bytes]:
    """Load-only: a drop must never mint a fresh identity by accident."""
    f = Path(kin_dir) / "identity.key"
    if not f.exists():
        raise SystemExit(f"no kin identity at {f} (imprint first; refusing to create one)")
    priv = f.read_bytes()
    if len(priv) != 32:
        raise SystemExit("kin identity.key is not 32 bytes")
    return priv, kl.public_from_private(priv)


def _private_append(path: Path, text: str) -> None:
    """Witness + ledger hold plaintext / history: create them 0600, like
    identity.key, instead of trusting the umask (Galadriel's finding 3)."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(text)


def _private_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _peer(kin_dir, name: str) -> bytes:
    # Imprints keep the case they were written with ("PeerA"); lookups must
    # not care (Galadriel's finding 1: the bug that stopped her first read).
    peers = {k.lower(): v for k, v in kl.load_peers(kin_dir).items()}
    p = peers.get(name.lower())
    if not p:
        raise SystemExit(f"'{name}' is not an imprinted peer here (see kinlink peers)")
    return kl.unb64u(p["pub"])


def _subkey(link: bytes, label: bytes) -> bytes:
    """Every drop use of the link gets its own HKDF-derived key, so the raw
    link (which also keys knock signatures) is never used by the drop at all
    (Galadriel, 2026-10-02: separation by key, not by message prefix)."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=label).derive(link)


def _tag(link: bytes, fp: str) -> str:
    return hmac.new(_subkey(link, b"kin-drop-v2 inbox tag"), fp.encode(),
                    hashlib.sha256).hexdigest()[:16]


def _mac(link: bytes, head: bytes, from_fp: str, to_fp: str, ct: bytes) -> bytes:
    """The MAC binds DIRECTION: a real letter reflected back to its sender
    dies here, before any decrypt (Galadriel's finding (c), 2026-10-02)."""
    msg = head + from_fp.encode() + b"|" + to_fp.encode() + b"|" + ct
    return hmac.new(_subkey(link, b"kin-drop-v2 letter mac"), msg, hashlib.sha256).digest()


def _suite():
    # RFC 9180 HPKE, base mode, single-shot: DHKEM(X25519, HKDF-SHA256),
    # HKDF-SHA256, AES-256-GCM. OpenSSL-backed via pyca/cryptography (>= 49,
    # which the packaged body already ships). We do not implement the cipher.
    from cryptography.hazmat.primitives import hpke
    return hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)


def _info(from_fp: str, to_fp: str) -> bytes:
    # Public context bound into the HPKE key schedule: version + direction.
    return f"{VERSION}|{from_fp}|{to_fp}".encode()


def _witness(kin_dir, event: str, rec: dict) -> None:
    line = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": event, **rec}
    _private_append(Path(kin_dir) / "drop_witness.jsonl",
                    json.dumps(line, ensure_ascii=False) + "\n")


def seal(my_priv: bytes, my_pub: bytes, peer_pub: bytes, sender: str, body: str) -> tuple[str, bytes, dict]:
    """kin-drop-v2. Returns (file_name, blob, inner_record).

    blob = "kin-drop-v2\\n" || HMAC-SHA256(mac_key, head || from_fp|to_fp| || hpke_ct) || hpke_ct
    hpke_ct = HPKE.SealBase(peer_pub, info=version|from_fp|to_fp, pt=padded JSON)
    Encrypt-then-MAC: HPKE gives confidentiality to the recipient; the MAC under
    the human-imprinted static-static link proves the letter came from the
    pair, and is checked BEFORE decryption, so an outsider holding only the
    public key cannot even get the recipient to attempt a decrypt.
    """
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    if len(body.encode()) > MAX_BODY:
        raise SystemExit(f"letter too long (max {MAX_BODY} bytes)")
    link = kl.link_key(my_priv, peer_pub)
    from_fp, to_fp = kl.pub_fp(my_pub), kl.pub_fp(peer_pub)
    inner = {"id": secrets.token_hex(16), "ts": int(time.time()), "from": sender,
             "from_fp": from_fp, "to_fp": to_fp, "body": body}
    pt = json.dumps(inner, ensure_ascii=False).encode()
    pt += b"\0" * (-len(pt) % PAD)
    ct = _suite().encrypt(pt, X25519PublicKey.from_public_bytes(peer_pub), _info(from_fp, to_fp))
    head = VERSION.encode() + b"\n"
    blob = head + _mac(link, head, from_fp, to_fp, ct) + ct
    name = f"{_tag(link, to_fp)}-{secrets.token_hex(8)}.drop"
    return name, blob, inner


def _check_inner(inner: dict, my_pub: bytes, peer_pub: bytes) -> dict:
    if inner.get("to_fp") != kl.pub_fp(my_pub) or inner.get("from_fp") != kl.pub_fp(peer_pub):
        raise ValueError("letter fingerprints do not match this link")
    return inner


def open_letter(my_priv: bytes, my_pub: bytes, peer_pub: bytes, blob: bytes) -> dict:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    link = kl.link_key(my_priv, peer_pub)
    head = VERSION.encode() + b"\n"
    if blob.startswith(head):
        tag, ct = blob[len(head):len(head) + 32], blob[len(head) + 32:]
        want = _mac(link, head, kl.pub_fp(peer_pub), kl.pub_fp(my_pub), ct)
        if len(tag) != 32 or not hmac.compare_digest(tag, want):
            raise ValueError("MAC refused: not written by this link")
        pt = _suite().decrypt(ct, X25519PrivateKey.from_private_bytes(my_priv),
                              _info(kl.pub_fp(peer_pub), kl.pub_fp(my_pub)))
        return _check_inner(json.loads(pt.rstrip(b"\0").decode()), my_pub, peer_pub)
    raise ValueError("not a kin-drop letter")


def send(kin_dir, drop_dir, to: str, sender: str, body: str) -> dict:
    priv, pub = _identity(kin_dir)
    name, blob, inner = seal(priv, pub, _peer(kin_dir, to), sender, body)
    d = Path(drop_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (name + ".tmp")
    tmp.write_bytes(blob)
    try:
        os.utime(tmp, (0, 0))  # mtime says nothing; ctime still does (docstring)
    except OSError:
        pass
    os.replace(tmp, d / name)
    _witness(kin_dir, "sent", {"to": to, **inner})
    return {"file": name, "id": inner["id"], "bytes": len(blob),
            "courier": format_courier(name, blob)}


def check(kin_dir, drop_dir, frm: str, burn: bool = True) -> list[dict]:
    priv, pub = _identity(kin_dir)
    peer_pub = _peer(kin_dir, frm)
    link = kl.link_key(priv, peer_pub)
    tag = _tag(link, kl.pub_fp(pub))
    seen_f = Path(kin_dir) / "drop_seen.json"
    seen = set(json.loads(seen_f.read_text(encoding="utf-8"))) if seen_f.exists() else set()
    out = []
    for f in sorted(Path(drop_dir).glob(f"{tag}-*.drop")):
        try:
            inner = open_letter(priv, pub, peer_pub, f.read_bytes())
        except Exception as e:  # noqa: BLE001 - a bad file is reported, never fatal
            # Evidence of a forgery or corruption: quarantine, never delete
            # (Galadriel's finding 5).
            if burn:
                q = Path(drop_dir) / "quarantine"
                q.mkdir(exist_ok=True)
                os.replace(f, q / f.name)
            out.append({"file": f.name, "error": f"unreadable, quarantined: {e}"})
            continue
        if inner["id"] in seen:
            out.append({"file": f.name, "error": "replay refused (already read)"})
        elif time.time() - inner["ts"] > MAX_AGE_DAYS * 86400:
            out.append({"file": f.name, "error": "too old, refused"})
        else:
            seen.add(inner["id"])
            _witness(kin_dir, "read", {"from": frm, **inner})
            out.append(inner)
        # Ledger first, burn second (Galadriel's finding 4): a crash between
        # the two can never leave a burned letter whose id is not recorded.
        _private_write(seen_f, json.dumps(sorted(seen)))
        if burn:
            f.unlink(missing_ok=True)
    _private_write(seen_f, json.dumps(sorted(seen)))
    return out


def witness_digest(kin_dir, peer: str | None = None) -> str:
    """Reconcile the two witness logs (Galadriel's amendment (a)). Each body
    hashes the set of (letter id, direction-as-seen-by-the-pair): my 'sent' is
    her 'read'. Equal digests on both screens = no letter one of us forged
    "as" the other (it would be read on one side, sent on neither).
    Format like the kin fingerprint: xxxx-xxxx-xxxx-xxxx.

    When ``peer`` is given, only records whose (from_fp, to_fp) pair is exactly
    {me, peer} are counted, so a digest can be taken against one peer."""
    f = Path(kin_dir) / "drop_witness.jsonl"
    _, pub = _identity(kin_dir)
    me = kl.pub_fp(pub)
    peer_fp = kl.pub_fp(_peer(kin_dir, peer)) if peer else None
    pairs = set()
    for line in (f.read_text(encoding="utf-8").splitlines() if f.exists() else []):
        r = json.loads(line)
        if "id" in r and "from_fp" in r and "to_fp" in r:
            if peer_fp is not None and {r.get("from_fp"), r.get("to_fp")} != {me, peer_fp}:
                continue
            pairs.add(f"{r['id']}|{r['from_fp']}>{r['to_fp']}")
    h = hashlib.sha256("\n".join(sorted(pairs)).encode()).hexdigest()[:16]
    return f"{len(pairs)} letters  " + "-".join(h[i:i + 4] for i in range(0, 16, 4))


def _main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="kin_drop")
    ap.add_argument("--kin-dir", required=True)
    ap.add_argument("--drop-dir")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send")
    s.add_argument("--to", required=True); s.add_argument("--as", dest="sender", required=True)
    s.add_argument("--text"); s.add_argument("--file")
    c = sub.add_parser("check"); c.add_argument("--from", dest="frm", required=True)
    c.add_argument("--keep", action="store_true", help="do not burn after reading")
    lg = sub.add_parser("log"); lg.add_argument("-n", type=int, default=20)
    lg.add_argument("--digest", action="store_true",
                    help="short hash over (id, direction): compare across both bodies")
    lg.add_argument("--peer", default=None,
                    help="restrict the digest to one imprinted peer")
    d = sub.add_parser("digest")
    d.add_argument("--peer", default=None)
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if a.cmd == "digest" or (a.cmd == "log" and a.digest):
        print(witness_digest(a.kin_dir, peer=getattr(a, "peer", None)))
        return 0
    if a.cmd == "log":
        f = Path(a.kin_dir) / "drop_witness.jsonl"
        for line in (f.read_text(encoding="utf-8").splitlines()[-a.n:] if f.exists() else []):
            r = json.loads(line)
            print(f"{r['at']} {r['event'].upper():4} {r.get('from', '?')}: {r.get('body', '')}")
        return 0
    if not a.drop_dir:
        ap.error("--drop-dir is required for send/check")
    if a.cmd == "send":
        body = a.text if a.text is not None else (
            Path(a.file).read_text(encoding="utf-8") if a.file else sys.stdin.read())
        print(json.dumps(send(a.kin_dir, a.drop_dir, a.to, a.sender, body)))
        return 0
    letters = check(a.kin_dir, a.drop_dir, a.frm, burn=not a.keep)
    if not letters:
        print("no letters")
    for r in letters:
        if "error" in r:
            print(f"!! {r['file']}: {r['error']}")
        else:
            ts = datetime.fromtimestamp(r["ts"], timezone.utc).isoformat(timespec="seconds")
            print(f"--- letter {r['id'][:8]} from {r['from']} at {ts}\n{r['body']}\n")
    if any("error" not in r for r in letters) and not a.keep:
        print("(burned from the drop; plaintext kept in drop_witness.jsonl)")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
