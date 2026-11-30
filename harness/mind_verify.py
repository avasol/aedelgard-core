"""Ed25519 signing and verification for Route A Mind bundles.

A release is a ``mind-<version>.zip`` plus a manifest naming its size and SHA-256;
whoever serves the zip serves its digest too, so only a signature over the signed
fields makes the artefact believable.  Two tiers: the offline root signs
short-lived delegations that let one operational release key sign manifests, and
``MIND_ROOT_KEYS`` / ``REVOKED_KEY_IDS`` say which roots are trusted and which
keys are recalled.  ``url`` sits outside the signed payload (mirrors move) and is
re-checked where it is used: HTTPS on an allowlisted host.

Everything is offline and fails closed: unsigned is refused, a signature that does
not verify is tampering, a version that does not strictly advance is a downgrade,
and every zip member is validated — traversal, absolute paths, NUL bytes,
symlinks, expansion size — before a single byte is written.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import stat
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


class MindSigningError(Exception):
    """Raised when a Mind key, delegation, manifest, or zip cannot be trusted."""


DOMAIN_MIND_MANIFEST = b"aedelgard-mind-manifest-v1\n"
DOMAIN_MIND_DELEGATION = b"aedelgard-mind-delegation-v1\n"
DELEGATION_PURPOSE = "mind-release"

# root_id -> "ed25519:...".  Empty until the offline root is minted: with no
# trusted root every manifest is refused, the only honest default.  REVOKED_KEY_IDS
# is the recall list — the other half of that policy.
MIND_ROOT_KEYS: dict = {}
REVOKED_KEY_IDS: set = set()

# What a signature covers.  `url` and `signature` are absent on purpose: mirrors
# move, and a signature cannot cover itself.
SIGNED_MANIFEST_FIELDS = ("format", "version", "sha256", "size", "min_shell",
                          "published_at", "source_commit")
ALLOWED_DOWNLOAD_HOSTS = frozenset({"aedelgard-minds.s3.eu-north-1.amazonaws.com",
                                    "downloads.aedelgard.com"})
ENV_TRUST_PUBKEY = "AEDELGARD_MIND_TRUST_PUBKEY"
MAX_EXTRACT_BYTES = 4 * 1024 ** 3   # ceiling on one zip's expansion (bomb guard)
_DELEGATION_FIELDS = ("v", "purpose", "issuer", "key_id", "public",
                      "not_before", "not_after", "sig")
_HEX = frozenset("0123456789abcdef")


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text) -> bytes:
    if not isinstance(text, str):
        raise MindSigningError("expected a base64 string")
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4),
                                altchars=b"-_", validate=True)
    except (binascii.Error, ValueError, TypeError, AttributeError) as exc:
        raise MindSigningError(f"invalid base64 value: {exc}") from exc


def encode_pub(raw) -> str:
    """The wire form of a 32-byte ed25519 public key: ``ed25519:<base64url>``."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 32:
        raise MindSigningError("an ed25519 public key must be 32 bytes")
    return "ed25519:" + _b64e(bytes(raw))


def decode_pub(pub) -> bytes:
    """The 32 raw bytes behind a wire-form ed25519 public key."""
    if not isinstance(pub, str) or not pub.startswith("ed25519:"):
        raise MindSigningError("not an ed25519 public key")
    raw = _b64d(pub[len("ed25519:"):])
    if len(raw) != 32:
        raise MindSigningError("an ed25519 public key must be 32 bytes")
    return raw


def fingerprint(pub: str) -> str:
    """Four groups of four hex digits — short enough for a human to compare."""
    digest = hashlib.sha256(decode_pub(pub)).hexdigest()[:16]
    return "-".join(digest[i:i + 4] for i in range(0, 16, 4))


def generate_key() -> dict:
    """Mint an ed25519 key pair in the shape harness/ext_signing.py uses."""
    priv = Ed25519PrivateKey.generate()
    return {"format": 1, "private": _b64e(priv.private_bytes_raw()),
            "public": encode_pub(priv.public_key().public_bytes_raw())}


def _private(key) -> Ed25519PrivateKey:
    if not isinstance(key, dict) or key.get("format") != 1:
        raise MindSigningError("not an ed25519 key")
    raw = _b64d(key.get("private"))
    if len(raw) != 32:
        raise MindSigningError("an ed25519 private key must be 32 bytes")
    priv = Ed25519PrivateKey.from_private_bytes(raw)
    if encode_pub(priv.public_key().public_bytes_raw()) != key.get("public"):
        raise MindSigningError("the key's public half does not match its private half")
    return priv


def _check(pub_str, sig_str, message: bytes) -> bool:
    """True only if `sig_str` is a valid signature of `message` under `pub_str`."""
    raw_sig = _b64d(sig_str)
    if len(raw_sig) != 64:
        raise MindSigningError("an ed25519 signature must be 64 bytes")
    try:
        Ed25519PublicKey.from_public_bytes(decode_pub(pub_str)).verify(
            raw_sig, message)
    except InvalidSignature:
        return False
    return True


def canonical_json(obj: dict) -> bytes:
    """The canonical bytes a signature covers: sorted, compact, ASCII."""
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True).encode("ascii")
    except (TypeError, ValueError) as exc:
        raise MindSigningError(f"cannot canonicalise this object: {exc}") from exc


def _instant(stamp, what: str) -> datetime:
    if not isinstance(stamp, str) or not stamp.strip():
        raise MindSigningError(f"{what} must be an ISO-8601 timestamp")
    text = stamp.strip()
    try:
        when = datetime.fromisoformat(
            text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError as exc:
        raise MindSigningError(f"{what} is not an ISO-8601 timestamp: {exc}") from exc
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def version_key(version) -> tuple:
    """Numeric sort key: ``1.28.100-mind`` above ``1.28.99-mind``; suffix last."""
    if not isinstance(version, str) or not version.strip():
        raise MindSigningError("a Mind version must be a non-empty string")
    core, _, suffix = version.strip().partition("-")
    chunks = core.split(".")
    if not all(chunk.isdigit() for chunk in chunks):
        raise MindSigningError(f"not a numeric Mind version: {version!r}")
    return (tuple(int(chunk) for chunk in chunks), suffix)


def sign_delegation(root_key: dict, *, root_id: str, key_id: str,
                    public_key: str, not_before: str, not_after: str) -> dict:
    """The offline root signs one operational release key, for a window."""
    if not all(isinstance(v, str) and v for v in (root_id, key_id)):
        raise MindSigningError("a delegation needs a root id and a key id")
    decode_pub(public_key)
    if _instant(not_before, "not_before") > _instant(not_after, "not_after"):
        raise MindSigningError("the delegation window ends before it begins")
    cert = {"v": 1, "purpose": DELEGATION_PURPOSE, "issuer": root_id,
            "key_id": key_id, "public": public_key,
            "not_before": not_before, "not_after": not_after}
    cert["sig"] = _b64e(_private(root_key).sign(
        DOMAIN_MIND_DELEGATION + canonical_json(cert)))
    return cert


def verify_delegation(cert, root_keys=None, at=None) -> str:
    """Verify a delegation against a trusted root; return the delegated key."""
    roots = MIND_ROOT_KEYS if root_keys is None else root_keys
    if not isinstance(cert, dict) or set(cert) != set(_DELEGATION_FIELDS):
        raise MindSigningError("malformed Mind delegation")
    if cert["v"] != 1 or cert["purpose"] != DELEGATION_PURPOSE:
        raise MindSigningError("unsupported Mind delegation (version or purpose)")
    for field in ("issuer", "key_id", "public", "not_before", "not_after", "sig"):
        if not isinstance(cert[field], str) or not cert[field]:
            raise MindSigningError("malformed Mind delegation")
    decode_pub(cert["public"])
    if not isinstance(roots, dict) or cert["issuer"] not in roots:
        raise MindSigningError(f"unknown Mind root {cert['issuer']!r}")
    unsigned = {k: v for k, v in cert.items() if k != "sig"}
    if not _check(roots[cert["issuer"]], cert["sig"],
                  DOMAIN_MIND_DELEGATION + canonical_json(unsigned)):
        raise MindSigningError("the delegation signature does not match")
    if at is None:
        return cert["public"]
    # `at` is the reference instant: verify_manifest passes the manifest's signed
    # published_at, so the window never depends on this machine's clock.
    when = at if isinstance(at, datetime) else _instant(at, "reference time")
    if not (_instant(cert["not_before"], "not_before") <= when
            <= _instant(cert["not_after"], "not_after")):
        raise MindSigningError(
            f"the delegation for {cert['key_id']} is outside its validity window")
    return cert["public"]


def signed_manifest_payload(manifest) -> bytes:
    """The bytes a manifest signature covers (url and signature excluded)."""
    if not isinstance(manifest, dict):
        raise MindSigningError("a Mind manifest must be an object")
    return DOMAIN_MIND_MANIFEST + canonical_json(
        {k: manifest[k] for k in SIGNED_MANIFEST_FIELDS if k in manifest})


def sign_manifest(manifest, key, *, key_id: str, delegation=None) -> dict:
    """Sign a manifest.  Returns a copy carrying a ``signature`` block."""
    if not isinstance(manifest, dict):
        raise MindSigningError("a Mind manifest must be an object")
    if not isinstance(key_id, str) or not key_id:
        raise MindSigningError("a manifest signature needs a key id")
    signed = {k: v for k, v in manifest.items() if k != "signature"}
    block = {"key_id": key_id,
             "sig": _b64e(_private(key).sign(signed_manifest_payload(signed)))}
    if delegation is not None:
        block["delegation"] = delegation
    signed["signature"] = block
    return signed


def _check_manifest_shape(manifest: dict) -> None:
    """The signed fields must all be present, well typed, and plausible."""
    missing = [f for f in SIGNED_MANIFEST_FIELDS if f not in manifest]
    if missing:
        raise MindSigningError("the Mind manifest is missing " + ", ".join(missing))
    if manifest["format"] != 1:
        raise MindSigningError("unsupported Mind manifest format")
    for field in ("version", "min_shell", "published_at", "source_commit"):
        if not isinstance(manifest[field], str):
            raise MindSigningError(f"the Mind manifest {field} must be a string")
    version_key(manifest["version"])
    digest, size = manifest["sha256"], manifest["size"]
    if len(digest) != 64 or set(digest.lower()) - _HEX:
        raise MindSigningError("the Mind manifest sha256 is malformed")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise MindSigningError("the Mind manifest size is malformed")
    _instant(manifest["published_at"], "published_at")


def check_download_url(url) -> str:
    """HTTPS on an allowlisted host, or MindSigningError.  Returns the host."""
    if not isinstance(url, str) or not url:
        raise MindSigningError("the Mind manifest has no download url")
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError as exc:
        raise MindSigningError(f"unparseable download url: {exc}") from exc
    if parts.scheme != "https" or port not in (None, 443):
        raise MindSigningError("the Mind download url is not https on port 443")
    if host not in ALLOWED_DOWNLOAD_HOSTS:
        raise MindSigningError(f"the Mind download host {host!r} is not allowlisted")
    return host


def _trusted_root(key_id: str, root_keys, env):
    if root_keys is None:
        override = (os.environ if env is None else env).get(ENV_TRUST_PUBKEY)
        if override:
            decode_pub(override)  # a malformed override must refuse, not trust
            return override
        root_keys = MIND_ROOT_KEYS
    return root_keys.get(key_id) if isinstance(root_keys, dict) else None


def verify_manifest(manifest, *, local_version=None, root_keys=None,
                    revoked_key_ids=None, env=None) -> dict:
    """Verify a Mind manifest: signature, key trust, url, and anti-downgrade."""
    if not isinstance(manifest, dict):
        raise MindSigningError("a Mind manifest must be an object")
    block = manifest.get("signature")
    if not isinstance(block, dict):
        raise MindSigningError("the Mind manifest is unsigned")
    key_id, sig = block.get("key_id"), block.get("sig")
    if not isinstance(key_id, str) or not key_id or not isinstance(sig, str):
        raise MindSigningError("malformed Mind manifest signature")
    if key_id in (REVOKED_KEY_IDS if revoked_key_ids is None else revoked_key_ids):
        raise MindSigningError(f"Mind signing key {key_id} is revoked")
    _check_manifest_shape(manifest)
    check_download_url(manifest["url"])
    delegation = block.get("delegation")
    if delegation is not None and not isinstance(delegation, dict):
        raise MindSigningError("malformed Mind manifest signature")
    pub = _trusted_root(key_id, root_keys, env)
    delegated = pub is None
    if delegated:
        if delegation is None:
            raise MindSigningError(f"Mind signer {key_id!r} is not trusted")
        pub = verify_delegation(delegation, root_keys, at=manifest["published_at"])
        if delegation["key_id"] != key_id:
            raise MindSigningError("the delegation does not match the signing key id")
    if not _check(pub, sig, signed_manifest_payload(manifest)):
        raise MindSigningError(
            "the Mind manifest signature does not match; it was altered")
    version = manifest["version"]
    if local_version is not None and version_key(version) <= version_key(local_version):
        raise MindSigningError(
            f"Mind {version} does not advance past the installed {local_version}; "
            "refusing a downgrade")
    return {"verified": True, "version": version, "key_id": key_id,
            "delegated": delegated, "fingerprint": fingerprint(pub),
            "published_at": manifest["published_at"]}


def verify_zip_bytes(zip_bytes, manifest) -> dict:
    """Byte-exact size + SHA-256 check of the zip against the signed manifest."""
    if not isinstance(manifest, dict):
        raise MindSigningError("a Mind manifest must be an object")
    _check_manifest_shape(manifest)
    if not isinstance(zip_bytes, (bytes, bytearray)) or not zip_bytes:
        raise MindSigningError("the Mind zip is empty")
    blob = bytes(zip_bytes)
    if len(blob) != manifest["size"]:
        raise MindSigningError(
            f"the Mind zip is {len(blob)} bytes, the manifest says {manifest['size']}")
    digest = hashlib.sha256(blob).hexdigest()
    if digest != manifest["sha256"].lower():
        raise MindSigningError("the Mind zip does not match the signed sha256")
    return {"sha256": digest, "size": len(blob)}


def verify_manifest_and_zip(manifest, zip_bytes, *, local_version=None,
                            root_keys=None, revoked_key_ids=None, env=None) -> dict:
    """Verify the manifest, then prove the zip is exactly the signed artefact."""
    result = verify_manifest(manifest, local_version=local_version,
                             root_keys=root_keys,
                             revoked_key_ids=revoked_key_ids, env=env)
    result.update(verify_zip_bytes(zip_bytes, manifest))
    return result


def _plan_members(archive, root: Path) -> list:
    """Validate every member BEFORE any write; return the (rel, info) to extract."""
    planned, total = [], 0
    for info in archive.infolist():
        # ZipInfo.filename is truncated at a NUL, so a name that carried one
        # survives only in orig_filename; checking both refuses the classic
        # "name\0name" worm trick instead of silently renaming it.
        for name in (info.filename, info.orig_filename):
            unsafe = (not isinstance(name, str) or not name or "\\" in name
                      or "\x00" in name or name.startswith("/")
                      or (len(name) > 1 and name[1] == ":"))
            if unsafe:
                raise MindSigningError(f"unsafe member name in Mind zip: {name!r}")
        rel = Path(info.filename)
        if rel.is_absolute() or not rel.parts or ".." in rel.parts:
            raise MindSigningError(f"unsafe member name in Mind zip: {info.filename!r}")
        if stat.S_ISLNK((info.external_attr >> 16) & 0o170000):
            raise MindSigningError(f"the Mind zip carries a symlink: {info.filename!r}")
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            raise MindSigningError(
                f"the Mind zip member escapes the staging root: {info.filename!r}")
        if not info.is_dir():
            total += max(0, info.file_size)
            planned.append((rel, info))
        if total > MAX_EXTRACT_BYTES:
            raise MindSigningError("the Mind zip expands past the extraction ceiling")
    return planned


def safe_extract_zip(zip_bytes, dest) -> list:
    """Extract a Mind zip under `dest`, refusing anything that could escape it.

    Every member is validated before the first write, so a hostile archive
    leaves no partial file behind.  Returns the relative names written.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(bytes(zip_bytes)))
    except (zipfile.BadZipFile, OSError, ValueError, TypeError) as exc:
        raise MindSigningError(f"not a readable Mind zip: {exc}") from exc
    root, written = Path(dest).resolve(), []
    with archive:
        planned = _plan_members(archive, root)
        root.mkdir(parents=True, exist_ok=True)
        for rel, info in planned:
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink():
                raise MindSigningError(
                    f"the staging root already holds a symlink at {rel.as_posix()}")
            target.write_bytes(archive.read(info))
            written.append(rel.as_posix())
    return written
