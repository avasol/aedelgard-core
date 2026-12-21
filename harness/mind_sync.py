"""The blind mind vault — body side (sync-under-encryption).

The body seals its WHOLE mind locally and ships only ciphertext. The broker
(aedelgard-service /v1/sync/mind) stores bytes it cannot open and refuses
anything without a valid AEDMIND magic — blindness by construction, both ends.

Sealed formats (the service contract accepts either — the broker only checks
the magic; the aedk-holder alone can open the payload either way):

    AEDMIND1 || salt(16) || nonce(12) || AES-256-GCM ciphertext(entire zip)

    AEDMIND2 || salt(16) || chunk_size_be32(4) || num_chunks_be32(4)
             || repeated for i in [0, num_chunks):
                    nonce_i(12) || ct_len_be32(4) || ciphertext_i

v2 is the chunked envelope shipped in the AEDMIND2 cut (2026-08-01). Each
chunk is its own AEAD frame (fresh nonce, plaintext ≤ ~64 MiB), so the
AES-GCM ≤2 GiB-per-frame ceiling that stalled minds larger than the palace's
own SQLite file is retired. The AAD binds salt + chunk_size + num_chunks +
chunk-index into every frame, so tampering with order, count, geometry, or
splicing chunks between different seals fails auth loudly rather than
silently returning wrong plaintext.

Old seals keep opening: a body pushed under AEDMIND1 by a v0.24.x machine
can still be pulled and restored by this code. From this cut on we only
WRITE v2.

Key derivation: HKDF-SHA256(ikm=aedk, salt=salt, info=<per-version info>).
Different info strings per version keep keys format-separated so a v1 blob
and a v2 blob (even salted identically) cannot cross-decrypt.

Two keys, two jobs (Wave 6 B1): the aedk authenticates this body to the
broker (POST /v1/sessions) and never wraps a blob once the body holds a
vault key (`generate_vault_key()`, 'aedv_' + 256 bits, local only,
AEDELGARD_VAULT_KEY). The broker is told the aedk; it is never told the
vault key — so a broker that keeps every registration key still cannot open
a single seal. `derive_broker_auth_token()` (HKDF-SHA256,
info='aedelgard-broker-auth-v1', salt='aedelgard-auth-salt-v1') is the
domain-separated token that may be shown to a broker where an auth secret
is wanted rather than the key itself. Unsealing tries the vault key first
and falls back to the aedk, so every pre-split seal keeps opening.

Torn-copy fix (same cut): SQLite databases inside the mind
(chroma.sqlite3, kg.sqlite3, ...) are no longer raw-copied while live; they
are snapshotted through SQLite's own backup API into a coherent temp copy,
then zipped. A palace corrupting under hard-kill mid-write no longer rides
into the seal that way.

The plaintext is the mind zip (config + memory + palace + skills; secrets
and recovery artefacts excluded) — the same artifact as the Tower's
"Download your whole mind" export.

Streaming push (2026-10-03): a live mind zips to multiple GB, so a push no
longer builds the zip and the seal as in-memory byte strings (which held the
whole mind in RAM twice over and swapped the event loop out mid-turn on a
busy machine). build_mind_zip_to_file() writes the same archive straight to
disk through the same single walker, seal_mind_file() seals it chunk by
chunk into the identical AEDMIND2 envelope while hashing the ciphertext
incrementally, and _FileStream uploads the sealed temp file as a re-iterable
streaming HTTP body (so the POST-to-PUT fallback and the 401 retry replay
the same bytes). Peak RAM is O(chunk_size); the temp files live in a
TemporaryDirectory that is dropped on success and on failure alike.
"""

from __future__ import annotations

import hashlib
import io
import re
import secrets
import sqlite3
import struct
import tempfile
import time
import uuid
import json
import os
import zipfile
from datetime import datetime
from pathlib import Path

from . import palace_engine as _palace_engine
from . import palace_io as _palace_io
from . import mind_sync_presign as _presign

# Kept as `MAGIC` for back-compat with older imports (tests) — readers still
# accept it. New writes are always AEDMIND2.
MAGIC = b"AEDMIND1"
MAGIC_V1 = b"AEDMIND1"
MAGIC_V2 = b"AEDMIND2"
_SALT_LEN = 16
_NONCE_LEN = 12
_HKDF_INFO = b"aedelgard-mind-vault-v1"       # legacy alias (kept for older callers)
_HKDF_INFO_V1 = b"aedelgard-mind-vault-v1"
_HKDF_INFO_V2 = b"aedelgard-mind-vault-v2"
# 64 MiB per chunk: two decimal orders of magnitude under the AES-GCM
# per-frame ceiling; small enough to keep progress ticks meaningful, large
# enough that per-chunk overhead (16-byte tag + 16 bytes nonce/length)
# stays negligible against the payload.
_CHUNK_SIZE = 64 * 1024 * 1024

# What travels and what stays — identical policy to the Tower export.
_INCLUDE_AREAS = ("config", "memory", "palace", "skills", "commands", "tower", "extensions")
# Root-level files that MAKE the mind but live one floor above the areas.
# The temporal knowledge graph is co-located BESIDE palace/ (palace._kg_path
# puts it at <data>/knowledge_graph.sqlite3 so it never collides with
# Chroma's own files). Correct floor for the writer, invisible to a walker
# that only descends into the areas: every push before 2026-09-10 sealed a
# mind with no graph (the "root-KG omission", incident 2026-09-07). Named
# here, it rides — snapshotted through the same SQLite backup API.
# corridors.json is the Compass registry (harness/compass.py) — it lives one
# floor above the areas too, beside the palace dir. Named here so the corridors
# a mind has walked ride in every mind_sync pack and come home on restore.
_INCLUDE_ROOT_FILES = ("knowledge_graph.sqlite3", "bodies.json",
                       "corridors.json")
_EXCLUDE_NAMES = {".env", "keyring.json", "keyring.enc", "sanctified_recipes.json",
                  ".local-keyring-secret", "local-keyring.enc",
                  "pending_restore.aedmind", "pending_restore_rescue.zip",
                  ".body-data.lock",
                  "capability_manifest.cache.json", "window_child.pid",
                  "device_fingerprint", "sync_receipts.jsonl",
                  "sync_state.json",
                  # KIN LINK (2026-09-30): the private X25519 identity is a key -
                  # it never rides. peers.json (public keys) may; a restored mind
                  # on a new body gets a new identity and is re-imprinted.
                  "identity.key",
                  # DEAD DROP (2026-10-02, Galadriel): the seen-ledger and the
                  # witness log are THIS body's testimony of what it received;
                  # an adopting body must not inherit them.
                  "drop_seen.json", "drop_witness.jsonl",
                   # BODY IDENTITY (SPEC_extensions.md §12.1): body.json names
                   # THIS body — it never rides and is never restored. The
                   # register (bodies.json) does ride; see _INCLUDE_ROOT_FILES.
                   "body.json"}
# vault_rescue/ is body-local forensic sealed copy — never a seal ingredient.
_EXCLUDE_DIRS = {"webview2", "debug", "chroma_cache", "__pycache__",
                 "vault_rescue",
                 # prompt traces are forensics of this body, not the mind
                 "prompt_trace"}
# Recovery artefacts left behind by chroma self-heal or a human VACUUM safety
# copy. They are FORENSIC snapshots of the live mind — never live mind
# themselves. During the 2026-08-01 diagnosis three `.corrupt-*` dirs (726
# MiB) rode along inside a 2.8 GiB palace, contributing to the ceiling
# breach. The seal must never carry that class of file.
#
# The guard writes TWO shapes: legacy dot-prefixed dirs (.corrupt-<stamp>) and
# the current per-segment rename (<segment>.corrupt-<stamp> /
# <segment>.drift-<stamp>). Matching only the leading dot missed every
# per-segment snapshot — a whole quarantined HNSW segment could ride into the
# seal. So search anywhere in the basename instead of anchoring at the start.
_EXCLUDE_PATTERNS = (
    re.compile(r"\.corrupt-"),            # recovery snapshots (dot- or segment-prefixed)
    re.compile(r"\.drift-"),              # drift-recovery snapshots
    re.compile(r"^pre_vacuum_backup"),    # human VACUUM safety copies
)


# THE LINEAGE ID (config/mind_id) travels INSIDE the mind: it is what makes a
# restored mind the SAME mind to the vault guard instead of a newborn. It is
# identity, not content — restored like the manifest, never counted as a mind
# file (see restore_mind_zip) and resolved before the pack walk (see
# _write_mind_zip), so two exports of one mind always agree on their contents.
_MIND_ID_REL = Path("config") / "mind_id"


def _is_excluded(rel: Path) -> bool:
    """One place, one policy: name / dir / recovery-pattern excludes."""
    # EXTENSIONS (SPEC_extensions.md §7): trust.json is a per-body approval
    # record — it never rides the mind. Only the exact extensions/trust.json
    # path is excluded; other files named trust.json elsewhere still travel.
    if rel.parts == ("extensions", "trust.json"):
        return True
    # EXTENSIONS (SPEC_extensions.md §12.3): local/ is this body's state only —
    # never packed, never restored. Only extensions/<name>/local/ is excluded;
    # extensions/placement.json (mind-wide homes) still rides.
    if (len(rel.parts) >= 3 and rel.parts[0] == "extensions"
            and rel.parts[2] == "local"):
        return True
    # EXTENSIONS (SPEC_extensions.md §12.3): __pycache__/ and *.pyc under
    # extensions/ are machine caches written by importing extension.py — never
    # mind, never packed, never restored.
    if rel.parts and rel.parts[0] == "extensions":
        if "__pycache__" in rel.parts or rel.suffix == ".pyc":
            return True
    if rel.name in _EXCLUDE_NAMES:
        return True
    for part in rel.parts:
        if part in _EXCLUDE_DIRS:
            return True
        for pat in _EXCLUDE_PATTERNS:
            if pat.search(part):
                return True
    return False


# Already-compressed media/archive suffixes: deflating them buys nothing.
_STORED_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".ogg", ".wav",
    ".m4a", ".mp4", ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".aedmind",
})


def _zip_compression(rel: Path):
    """Per-entry compression: store HNSW index binaries and already-compressed
    media/archives; deflate everything else at the fastest level."""
    suffix = rel.suffix.lower()
    if suffix == ".bin" and rel.parts and rel.parts[0] == "palace":
        return zipfile.ZIP_STORED, None
    if suffix in _STORED_SUFFIXES:
        return zipfile.ZIP_STORED, None
    return zipfile.ZIP_DEFLATED, 1


# ── Crypto ───────────────────────────────────────────────────────────────

def _derive_key(aedk: str, salt: bytes, info: bytes = _HKDF_INFO_V1) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=info).derive(aedk.encode("utf-8"))


# ── Two keys, two jobs (Wave 6 B1) ────────────────────────────────────────
#
# The aedk proves WHO this body is to the broker (POST /v1/sessions). The
# vault key is what the sealed mind is encrypted under, and it never leaves
# the machine: if the broker's copy of the aedk opened the blob, the blind
# vault would not be blind — the operator holds that key too.
#
# Domain separation is by HKDF info AND salt: a broker-auth token, a v1 mind
# key, and a v2 mind key derived from the same aedk are unrelated 32-byte
# values, so leaking one (the token crosses the wire every session) can never
# open a seal. The vault key is not derived at all — it is minted locally with
# its own prefix so it can never be mistaken for an aedk or a token.
_HKDF_INFO_BROKER_AUTH = b"aedelgard-broker-auth-v1"
_HKDF_SALT_BROKER_AUTH = b"aedelgard-auth-salt-v1"
_VAULT_KEY_PREFIX = "aedv_"


def derive_broker_auth_token(aedk: str) -> str:
    """The registration/authorisation token the broker may see.

    HKDF-SHA256(ikm=aedk, salt=b"aedelgard-auth-salt-v1",
    info=_HKDF_INFO_BROKER_AUTH) as 64 hex chars. Deterministic per aedk,
    distinct per aedk, and distinct from every mind-vault derivation — it
    opens nothing that lives on this machine.
    """
    if not aedk:
        raise ValueError("cannot derive a broker auth token without the aedk")
    return _derive_key(aedk, _HKDF_SALT_BROKER_AUTH,
                       _HKDF_INFO_BROKER_AUTH).hex()


def generate_vault_key() -> str:
    """Mint a fresh LOCAL vault-wrapping key: 256 bits of entropy behind the
    'aedv_' prefix, so a vault key is never confused with an aedk (which the
    broker knows) or with a derived broker-auth token (which crosses the
    wire)."""
    return _VAULT_KEY_PREFIX + secrets.token_urlsafe(32)


def _seal_v2(aedk: str, plaintext: bytes,
              chunk_size: int = _CHUNK_SIZE) -> bytes:
    """Seal under AEDMIND2 — chunked AEAD, no per-frame ceiling.

    Each chunk gets its own random nonce. The AAD for chunk i binds the
    version magic, the salt, the geometry (chunk_size, num_chunks) and the
    chunk index itself — so a chunk cannot be reordered, dropped, replayed
    from another seal, or silently reinterpreted under a different geometry
    without failing InvalidTag."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not aedk:
        raise ValueError("cannot seal the mind without the Aedelgard key (aedk)")
    if chunk_size <= 0 or chunk_size > 2**31 - 1:
        raise ValueError("chunk_size out of range")
    salt = os.urandom(_SALT_LEN)
    aead = AESGCM(_derive_key(aedk, salt, _HKDF_INFO_V2))
    n = max(1, (len(plaintext) + chunk_size - 1) // chunk_size)
    geom = struct.pack(">II", chunk_size, n)
    out = bytearray(MAGIC_V2 + salt + geom)
    for i in range(n):
        nonce = os.urandom(_NONCE_LEN)
        aad = MAGIC_V2 + salt + geom + struct.pack(">I", i)
        chunk = plaintext[i * chunk_size:(i + 1) * chunk_size]
        ct = aead.encrypt(nonce, chunk, aad)
        out += nonce + struct.pack(">I", len(ct)) + ct
    return bytes(out)


def _unseal_v2(aedk: str, blob: bytes) -> bytes:
    """Open an AEDMIND2 blob. Any tamper → InvalidTag → ValueError."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    head = len(MAGIC_V2) + _SALT_LEN + 4 + 4
    if len(blob) < head or not blob.startswith(MAGIC_V2):
        raise ValueError("not a v2 sealed mind (missing AEDMIND2 header)")
    salt = blob[len(MAGIC_V2):len(MAGIC_V2) + _SALT_LEN]
    chunk_size, n = struct.unpack(
        ">II", blob[len(MAGIC_V2) + _SALT_LEN:head])
    if chunk_size <= 0 or n == 0:
        raise ValueError("v2 header: bad chunk_size or num_chunks")
    geom = struct.pack(">II", chunk_size, n)
    aead = AESGCM(_derive_key(aedk, salt, _HKDF_INFO_V2))
    out = bytearray()
    off = head
    for i in range(n):
        if off + _NONCE_LEN + 4 > len(blob):
            raise ValueError("v2 blob truncated at chunk header")
        nonce = blob[off:off + _NONCE_LEN]
        off += _NONCE_LEN
        (ct_len,) = struct.unpack(">I", blob[off:off + 4])
        off += 4
        if off + ct_len > len(blob):
            raise ValueError("v2 blob truncated at chunk body")
        ct = blob[off:off + ct_len]
        off += ct_len
        aad = MAGIC_V2 + salt + geom + struct.pack(">I", i)
        try:
            out += aead.decrypt(nonce, ct, aad)
        except InvalidTag:
            raise ValueError(
                "this Aedelgard key does not open this mind — wrong key, or "
                "the blob is corrupt or tampered. The vault stores a previous "
                "generation too."
            )
    if off != len(blob):
        raise ValueError("v2 blob has trailing bytes")
    return bytes(out)


def seal_mind(aedk: str, plaintext: bytes) -> bytes:
    """Seal the mind. From v0.25.0 on we always write AEDMIND2 — the chunked
    envelope has no ~2 GiB per-frame ceiling and is what the shadow, manual
    export, and vault push all use. Readers still accept AEDMIND1."""
    return _seal_v2(aedk, plaintext)


from .mind_sync_stream import _FileStream, seal_mind_file_with


def seal_mind_file(aedk: str, src_path: Path, dst_path: Path,
                   chunk_size: int = _CHUNK_SIZE) -> tuple[str, int]:
    """Seal a FILE under AEDMIND2 without holding plaintext or ciphertext in RAM."""
    return seal_mind_file_with(
        aedk, src_path, dst_path,
        chunk_size=chunk_size,
        derive_key=_derive_key,
        magic_v2=MAGIC_V2,
        salt_len=_SALT_LEN,
        nonce_len=_NONCE_LEN,
        hkdf_info_v2=_HKDF_INFO_V2,
    )


def unseal_mind(aedk: str, blob: bytes) -> bytes:
    """Open a sealed mind, whichever version it was written under."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    if blob.startswith(MAGIC_V2):
        return _unseal_v2(aedk, blob)
    if blob.startswith(MAGIC_V1):
        head = len(MAGIC_V1) + _SALT_LEN + _NONCE_LEN
        if len(blob) <= head:
            raise ValueError("not a sealed mind (v1 header too short)")
        salt = blob[len(MAGIC_V1):len(MAGIC_V1) + _SALT_LEN]
        nonce = blob[len(MAGIC_V1) + _SALT_LEN:head]
        try:
            return AESGCM(_derive_key(aedk, salt, _HKDF_INFO_V1)).decrypt(
                nonce, blob[head:], MAGIC_V1)
        except InvalidTag:
            raise ValueError(
                "this Aedelgard key does not open this mind — wrong key, or "
                "the blob is corrupt. The vault stores a previous generation "
                "too."
            )
    raise ValueError("not a sealed mind (missing AEDMIND1/AEDMIND2 header)")


def unseal_mind_with_fallback(blob: bytes, *, vault_key: str | None = None,
                              aedk: str | None = None) -> bytes:
    """Open a sealed mind with whichever key this body holds.

    The vault key is tried FIRST — it is what this cut seals under — and the
    aedk is the fallback, so every blob sealed before the split (and every
    vault pushed by a body that has no vault key yet) still comes home. That
    ordering is the migration path, not a second security story: each key is
    tried once, deduplicated, and a failure on both raises the last honest
    'does not open' ValueError rather than a bare exception.
    """
    tried: list[str] = []
    last_error: Exception | None = None
    for key in (vault_key, aedk):
        if not key or key in tried:
            continue
        tried.append(key)
        try:
            return unseal_mind(key, blob)
        except ValueError as e:
            last_error = e
    if last_error is not None:
        raise last_error
    raise ValueError("cannot unseal this mind: neither a vault key nor an aedk "
                     "was supplied")


class VaultOccupied(RuntimeError):
    """The vault holds a mind this body is not the descendant of. The seed is
    never overwritten by default (base law, 2026-07-07): pull & restore, or
    force deliberately — a rescue copy of the vault blob is kept either way."""


class VaultAhead(VaultOccupied):
    """THE ONE PEN (2026-10-02). The vault holds THIS lineage, but a newer
    seal than any this body has a receipt for (possibly its own, lost after
    the wire). An adopted body carries the vault's lineage id, so the
    lineage check alone no longer separates two bodies, and the last writer
    would silently win. Until per-body op logs exist (ONE_MIND P2), the body
    that is behind does not push: bring the newer mind home first, or replace
    it deliberately (force)."""


def _last_lineage_receipt(data_root: Path) -> dict | None:
    """The newest custody receipt that joined this body to the vault."""
    try:
        lines = (Path(data_root) / "sync_receipts.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for ln in reversed(lines):
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if rec.get("event") in _LINEAGE_EVENTS:
            return rec
    return None


def _recoverable_pending(data_root: Path, meta: dict) -> dict | None:
    """The NEWEST receipt if it is a durable push_pending matching meta exactly."""
    try:
        lines = (Path(data_root) / "sync_receipts.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    try:
        rec = json.loads(lines[-1]) if lines else {}
    except ValueError:
        return None
    sha, mid, size = rec.get("sha256"), rec.get("mind_id"), rec.get("sealed_bytes")
    if (rec.get("event") == "push_pending" and isinstance(sha, str)
            and re.fullmatch(r"[0-9a-fA-F]{64}", sha) and isinstance(mid, str)
            and mid.strip() and sha == meta.get("sha256")
            and mid == meta.get("mind_id") and type(size) is int and size > 0
            and type(meta.get("size")) is int and meta.get("size") == size):
        return rec
    return None


def vault_is_ahead(data_root: Path, meta: dict) -> bool:
    """True if the vault's current seal is not one this body wrote or read.
    Receipts carry `vault_sha256` (pull/adopt/restore) or `sha256` (push), the
    same digest the broker computes server-side. A body whose last lineage
    event is a pull/adopt WITHOUT a digest (receipts from before this guard)
    cannot prove it is current, so it is treated as behind; a pusher without
    one is the writer of record (the old single-body case) and may continue."""
    vault_sha = meta.get("sha256")
    if not meta.get("exists") or not vault_sha:
        return False
    rec = _last_lineage_receipt(data_root)
    if rec is None:
        return False  # never joined: the lineage check decides, not this one
    seen = rec.get("vault_sha256") or (rec.get("sha256") if rec.get("event") == "push" else None)
    if seen:
        return seen != vault_sha
    return rec.get("event") != "push"


def _ahead_words(meta: dict) -> str:
    when = meta.get("updated_at") or meta.get("uploaded_at")
    if isinstance(when, (int, float)):
        when = datetime.fromtimestamp(when).astimezone().strftime("%Y-%m-%d %H:%M")
    return (f"Backup paused: the cloud holds a NEWER copy of this same mind "
            f"(saved {when or 'earlier'}) than this body has a receipt for. "
            "Pushing from here would replace it with this body's older state. "
            "Bring the newer mind home first (Restore from vault), or replace "
            "the cloud copy deliberately; a sealed copy of it is kept on this machine.")


def mind_identity(data_root: Path) -> str:
    """A stable lineage id for THIS mind. Minted on first need, and it travels
    INSIDE the sealed zip (config/mind_id) — so a restored mind keeps its
    lineage on any device, while a newborn mints its own. The vault guard
    tells them apart without the broker seeing anything."""
    p = Path(data_root) / _MIND_ID_REL
    try:
        mid = p.read_text(encoding="utf-8").strip()
        if mid:
            return mid
    except OSError:
        pass
    mid = uuid.uuid4().hex
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(mid + "\n", encoding="utf-8")
    return mid


def never_spoken_to(data_root: Path) -> bool:
    """True if no human has ever written to this mind (2026-10-02).

    "palace/ has no files" was the old test for an empty mind, and it was
    wrong: the first launch mines the config files and mints an index before
    anyone says a word, so a body that only ever showed its setup screen
    counted as a living mind and the homecoming was skipped in silence
    (field report, 2026-10-02). The journal is the truth: a mind has been
    spoken to iff it holds a user turn that is not a scheduler prompt."""
    # Conservative on every count (Galadriel's R2): the journal only exists
    # since 2026-07-07, so an older mind has daily logs and a KG but no
    # journal. Any ONE sign of a life means spoken to; empty means empty on
    # every count. Getting this wrong in the safe direction only costs a
    # question to the human.
    root = Path(data_root)
    try:
        return not (_journal_has_human(root) or _daily_log_has_life(root)
                    or _kg_has_rows(root) or _palace_has_agent_drawers(root))
    except Exception:  # noqa: BLE001 - unreadable: assume a life
        return False


_SCHEDULER_LOG = re.compile(
    r"^- \*\*\d\d:\d\d:\*\* (\*\*THE CRIER|\[chat:(morning|goodnight|reflection|heartbeat)\])")


def _journal_has_human(root: Path) -> bool:
    jdir = root / "memory" / "journal"
    if not jdir.is_dir():
        return False
    for f in jdir.glob("*.jsonl"):
        for ln in f.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(ln)
            except ValueError:
                continue
            if item.get("role") != "user":
                continue
            text = item.get("content") or ""
            if isinstance(text, str) and text.lstrip().startswith("[SYSTEM:"):
                continue
            return True
    return False


def _daily_log_has_life(root: Path) -> bool:
    """A daily-log entry that is not a scheduler line (the Crier, or a
    morning/goodnight/reflection/heartbeat prompt)."""
    mdir = root / "memory"
    if not mdir.is_dir():
        return False
    for f in mdir.glob("*.md"):
        for ln in f.read_text(encoding="utf-8").splitlines():
            if ln.startswith("- **") and not _SCHEDULER_LOG.match(ln):
                return True
    return False


def _kg_has_rows(root: Path) -> bool:
    db = root / "knowledge_graph.sqlite3"
    if not db.is_file():
        return False
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        return "triples" in tables and con.execute("select 1 from triples limit 1").fetchone() is not None
    finally:
        con.close()


@_palace_io.locked
def _palace_has_agent_drawers(root: Path) -> bool:
    """Any drawer not mined at first run: filed by the agent, gleaned from a
    conversation, mined from an archive, or a diary entry."""
    db = root / "palace" / "chroma.sqlite3"
    if not db.is_file():
        return False
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        row = con.execute(
            "select 1 from embedding_metadata where "
            "(key='added_by' and string_value != 'first-run') or "
            "(key='type' and string_value='diary_entry') limit 1").fetchone()
        return row is not None
    except sqlite3.DatabaseError:
        return True  # a palace we cannot read is not proof of emptiness
    finally:
        con.close()


_LINEAGE_EVENTS = ("push", "pull", "restore", "adopt")


def lineage_established(data_root: Path) -> bool:
    """Has THIS body ever been joined to the vault's lineage? True once it
    has pushed successfully (it founded or continues the lineage) or pulled
    / adopted the vault's mind. Read from the per-body custody ledger, which
    never rides in the sealed zip."""
    path = Path(data_root) / "sync_receipts.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for ln in lines:
        try:
            if json.loads(ln).get("event") in _LINEAGE_EVENTS:
                return True
        except ValueError:
            continue
    return False


# ── SQLite live-snapshot (torn-copy fix, 2026-08-01) ────────────────────

def _is_sqlite_file(f: Path) -> bool:
    """SQLite by extension AND magic. Any stray file just ending .sqlite3
    should not be handed to the backup API; a real DB with a hot writer
    should be. Only the header is read (16 bytes)."""
    if f.suffix not in (".sqlite", ".sqlite3", ".db"):
        return False
    try:
        with f.open("rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


@_palace_io.locked
def _sqlite_snapshot_bytes(src: Path) -> bytes | None:
    """Snapshot a live SQLite file via its own backup API into a temp DB and
    return the coherent bytes. Returns None if snapshotting fails — the
    caller falls back to raw copy so we never fail the seal for a marginal
    case.

    This is the fix for the torn-copy wound (2026-08-01): a raw copy of a
    hot palace `chroma.sqlite3` mid-write yields bytes that need palace-side
    recovery on unseal. The backup API produces a self-consistent DB
    regardless of what the source is doing, at the cost of a temp-file
    write of the DB's size."""
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
                prefix="mindsync_snap_", suffix=".sqlite3",
                delete=False) as tmpf:
            tmp_path = Path(tmpf.name)
        src_con = sqlite3.connect(f"file:{src.as_posix()}?mode=ro",
                                  uri=True, timeout=30.0)
        try:
            dst_con = sqlite3.connect(tmp_path.as_posix())
            try:
                src_con.backup(dst_con)
            finally:
                dst_con.close()
        finally:
            src_con.close()
        return tmp_path.read_bytes()
    except (sqlite3.DatabaseError, sqlite3.OperationalError, OSError):
        return None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


# ── The mind zip (shared with the Tower export) ─────────────────────────

def iter_mind_files(data_root: Path):
    """Yield (path, rel) for every file that MAKES the mind — the include
    areas plus the root-level allowlist — with the one exclude policy
    applied. Every consumer (seal, mtime scan, footprint, Tower export)
    walks through here so a new area or root file travels everywhere in
    one line, and no walker can quietly miss a floor again."""
    data_root = Path(data_root).resolve()
    for name in _INCLUDE_ROOT_FILES:
        f = data_root / name
        if f.is_file():
            yield f, Path(name)
    for area in _INCLUDE_AREAS:
        base = data_root / area
        if not base.is_dir():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(data_root)
            if _is_excluded(rel):
                continue
            yield f, rel


def _write_mind_zip(data_root: Path, z: zipfile.ZipFile) -> None:
    """Walk the mind ONCE and write every travelling file plus MANIFEST.json
    into an already-open ZipFile.

    The one walker behind both the in-memory export (`build_mind_zip`) and the
    file-backed streaming export (`build_mind_zip_to_file`): the exclude
    policy, the SQLite live-snapshot, the per-entry compression and the
    manifest shape are written here and nowhere else, so the two shapes can
    never drift apart.
    """
    data_root = Path(data_root).resolve()
    # Resolve the lineage id BEFORE the walk: mind_identity() mints
    # config/mind_id on first need, and a walker that ran first would pack a
    # mind without the very file that carries its lineage — and pack it on the
    # second run but not the first, so two exports of the same mind would
    # disagree on their own contents.
    mind_id = mind_identity(data_root)
    count = 0
    sqlite_snapshots = 0
    largest_name, largest_bytes = "", 0
    for f, rel in iter_mind_files(data_root):
        try:
            try:
                size = f.stat().st_size
            except OSError:
                size = 0
            if size > largest_bytes:
                largest_name, largest_bytes = rel.as_posix(), size
            ct, cl = _zip_compression(rel)
            if _is_sqlite_file(f):
                snap = _sqlite_snapshot_bytes(f)
                if snap is not None:
                    z.writestr(rel.as_posix(), snap,
                               compress_type=ct, compresslevel=cl)
                    sqlite_snapshots += 1
                    count += 1
                    continue
                # snapshot failed → fall through to raw copy so the
                # seal never fails for a marginal DB. Zero silent
                # data loss; worst case matches pre-cut behaviour.
            z.write(f, arcname=rel.as_posix(),
                    compress_type=ct, compresslevel=cl)
            count += 1
        except OSError:
            pass  # live sqlite lock etc. — skip, never fail the seal
    z.writestr("MANIFEST.json", json.dumps({
        "mind_id": mind_id,
        "exported_at": datetime.now().astimezone().isoformat(),
        "body_version": os.environ.get("AEDELGARD_BODY_VERSION", "dev"),
        "files": count,
        "sqlite_snapshots": sqlite_snapshots,
        "largest_file": largest_name,
        "largest_file_bytes": largest_bytes,
        "contents": list(_INCLUDE_AREAS) + list(_INCLUDE_ROOT_FILES),
        "envelope": "AEDMIND2",
        "excluded": "keys, credentials, and recovery artefacts — the "
                    "mind travels, the locks stay, forensics stay local",
    }, indent=2))


def build_mind_zip(data_root: Path) -> bytes:
    """Zip everything that MAKES the mind, nothing that unlocks it."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        _write_mind_zip(Path(data_root).resolve(), z)
    return buf.getvalue()


def build_mind_zip_to_file(data_root: Path, dest_path: Path) -> Path:
    """Zip the mind straight to `dest_path` — the streaming twin of
    `build_mind_zip`.

    Identical bytes-into-zip structure (same walker, same excludes, same
    per-entry compression, same manifest) but the archive never lives in RAM:
    a multi-GB palace streams through zipfile at O(1) memory instead of a
    multi-GB BytesIO plus its getvalue() copy. Returns `dest_path`.
    """
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(dest_path, "w", zipfile.ZIP_DEFLATED,
                             compresslevel=1) as z:
            _write_mind_zip(Path(data_root).resolve(), z)
    except BaseException:
        # never leave a half-written zip behind for a caller to seal
        try:
            dest_path.unlink()
        except OSError:
            pass
        raise
    return dest_path


# Packing IS sealing's first half: one walker, one policy. This alias exists so
# callers that speak of "pack / restore" the mind (and older imports) reach the
# same function the seal and the Tower export use — never a second walker.
pack_mind_zip = build_mind_zip


def restore_mind_zip(data_root: Path, zip_bytes: bytes) -> int:
    """Extract a mind zip into data_root. Path-safe: only files under the
    known areas, no traversal, secrets never restored (they were never
    packed). Returns the number of mind CONTENT files written — the pack's
    lineage id (config/mind_id) is inherited identity, laid down like the
    manifest and never counted as content. Restart the body after."""
    data_root = Path(data_root).resolve()
    written = 0
    had_ledger = False
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        # Validate all destinations before the first write. Existing symlinks
        # must never redirect an archive entry outside the chosen memory root.
        for entry in z.infolist():
            rel = Path(entry.filename)
            if rel.is_absolute() or ".." in rel.parts or "\\" in entry.filename:
                raise ValueError("unsafe path in mind zip")
            target = data_root / rel
            if target != data_root and data_root not in target.resolve().parents:
                raise ValueError("restore destination escapes memory root")
            if any(part.is_symlink() for part in [target, *target.parents] if part != data_root and data_root in part.parents):
                raise ValueError("restore destination contains a symlink")
        # A palace written by a newer memory library must not land in this
        # body: refuse before the first write (harness/palace_engine.py).
        marker = f"palace/{_palace_engine.MARKER}"
        if marker in z.namelist():
            try:
                found = json.loads(z.read(marker))
            except ValueError:
                found = None
            message = _palace_engine.refusal(found if isinstance(found, dict) else None)
            if message:
                raise ValueError(message)
        else:
            found = None
        # Nor may an older archive overwrite a palace a newer library wrote.
        if any(n.startswith("palace/") and not n.endswith("/") for n in z.namelist()):
            message = _palace_engine.restore_refusal(
                found if isinstance(found, dict) else None,
                _palace_engine.read_marker(data_root / "palace"))
            if message:
                raise ValueError(message)
        for info in z.infolist():
            if info.is_dir() or info.filename == "MANIFEST.json":
                continue
            rel = Path(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"unsafe path in mind zip: {info.filename}")
            is_root_file = (len(rel.parts) == 1
                            and rel.parts[0] in _INCLUDE_ROOT_FILES)
            if not is_root_file and rel.parts[0] not in _INCLUDE_AREAS:
                continue
            if _is_excluded(rel):
                continue
            if rel == Path("memory") / "gleaned_logs.json":
                had_ledger = True
            dest = data_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(info))
            try:
                stamp = time.mktime(tuple(info.date_time) + (0, 0, -1))
                os.utime(dest, (stamp, stamp))
            except Exception:
                pass
            if rel != _MIND_ID_REL:
                # The lineage id is the pack's IDENTITY, not one of its content
                # files. It is laid down on every restore (an adopting body
                # inherits the vault's lineage — that is how a restored mind
                # stays the SAME mind to the vault guard, not a newborn), but
                # it is never counted as a restored mind file.
                written += 1
    if not had_ledger:
        try:
            memory_dir = data_root / "memory"
            ledger = {}
            if memory_dir.is_dir():
                for f in sorted(memory_dir.iterdir()):
                    if re.match(r"^\d{4}-\d{2}-\d{2}\.md$", f.name) and f.is_file():
                        ledger[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
            memory_dir.mkdir(parents=True, exist_ok=True)
            tmp = memory_dir / "gleaned_logs.json.tmp"
            tmp.write_text(json.dumps(ledger), encoding="utf-8")
            os.replace(tmp, memory_dir / "gleaned_logs.json")
        except Exception:
            pass
    return written


# _FileStream is re-exported from harness/mind_sync_stream.py above.


# ── The courier — talks to the broker's blind vault ─────────────────────

class MindSyncClient:
    """Push/pull the sealed mind. Auth = the same device-token session the
    AedelgardProvider uses (minted from the aedk via POST /v1/sessions).

    TWO KEYS (Wave 6 B1): the aedk is what the broker authenticates (it is the
    only key that ever reaches /v1/sessions), while the blob is sealed under
    `self._seal_secret` — the local vault key when this body has one, else the
    aedk so pre-split bodies keep working unchanged. The vault key is never
    placed in a request body or header."""

    def __init__(self, *, broker_url: str | None = None,
                 aedk: str | None = None,
                 device_fingerprint: str | None = None,
                 vault_key: str | None = None,
                 previous_key: str | None = None):
        # The previous Aedelgard key, after a regeneration: used ONLY to open a
        # backup still sealed under it. Never sealed with, never sent
        # (SPEC_key_regeneration.md 4.8).
        self.previous_key = previous_key or None
        self.broker_url = (broker_url
                           or os.environ.get("AEDELGARD_BROKER_URL", "")).rstrip("/")
        self.aedk = aedk or os.environ.get("AEDELGARD_AEDK", "")
        # TWO KEYS, TWO JOBS (Wave 6 B1). The aedk is the broker REGISTRATION
        # secret; the vault key is the LOCAL wrapping secret and must never be
        # put on the wire (it is sent to /v1/sessions if it is mistaken for an
        # aedk — which is exactly how the blind vault would stop being blind).
        # Refuse the misuse loudly instead of shipping the wrapping key.
        if self.aedk.startswith(_VAULT_KEY_PREFIX):
            raise ValueError(
                "AEDELGARD_AEDK holds a VAULT key ('aedv_...'): the vault key "
                "wraps the sealed mind and must never be used as the broker "
                "registration key. Pass it as vault_key=/AEDELGARD_VAULT_KEY "
                "and keep the real aedk in AEDELGARD_AEDK."
            )
        if not self.broker_url or not self.aedk:
            raise RuntimeError(
                "Mind sync needs AEDELGARD_BROKER_URL and AEDELGARD_AEDK — the "
                "blind vault is part of the Aedelgard key. A BYO-provider body "
                "can still export its mind locally (Tower → Download your mind)."
            )
        if device_fingerprint is None:
            from harness.providers import AedelgardProvider
            device_fingerprint = AedelgardProvider._stable_fingerprint()
        self.device_fingerprint = device_fingerprint
        # The vault key is resolved once, here: explicit argument first, then
        # the body's own environment. No vault key means a pre-split body, which
        # keeps sealing under the aedk exactly as it always did.
        self.vault_key = (vault_key
                          or os.environ.get("AEDELGARD_VAULT_KEY")
                          or None)
        self._seal_secret = self.vault_key or self.aedk
        self._token = ""

    def _seal_key(self) -> str:
        """The key the vault blob is sealed under (never sent to the broker).

        `_seal_secret` is set in __init__; fakes/subclasses that predate the
        split only carry `aedk`, and keep sealing with it — that is the
        backwards-compatible reading, and it is also the legacy behaviour.
        """
        return getattr(self, "_seal_secret", "") or self.aedk

    def _known_vault_key(self) -> str | None:
        """The local vault key, if this client has one (fakes have none)."""
        return getattr(self, "vault_key", None)

    # -- session ----------------------------------------------------------
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token}",
                "X-Device-Fingerprint": self.device_fingerprint}

    def _mint(self, client) -> None:
        # registration_key is the AEDK — never the vault key. This payload is
        # the only place a secret of ours crosses the wire, and it must be the
        # one the broker may know: an aedkp_ key goes as its token (device_key).
        from harness import device_key
        r = client.post(f"{self.broker_url}/v1/sessions",
                        json={"registration_key": device_key.wire(self.aedk),
                              "device_fingerprint": self.device_fingerprint})
        from harness import key_rotation
        if r.status_code != 200:
            if r.status_code in (401, 403):
                key_rotation.note_refused(key=self.aedk)
            raise RuntimeError(f"session mint HTTP {r.status_code}: {r.text[:160]}")
        key_rotation.note_accepted(key=self.aedk)
        self._token = r.json().get("device_token", "")
        if not self._token:
            raise RuntimeError("broker returned no device_token")

    def _request(self, method: str, path: str, read_timeout: float = 120.0, **kw):
        """Make an authenticated request. `read_timeout` controls how long to
        wait for the server's FIRST response byte — callers that upload large
        payloads (push) should set this to match the server's write window."""
        import httpx
        # Caller headers (X-Mind-SHA256 / X-Mind-Id on push) are popped ONCE,
        # before the first request: popping inside each request() call made the
        # second pop return {} and silently dropped the integrity + lineage
        # stamps on the 401 retry — the broker then could not verify the push
        # body or the lineage it claimed (F10, 2026-10-02).
        extra_headers = dict(kw.pop("headers", None) or {})
        with httpx.Client(
                timeout=httpx.Timeout(read_timeout, connect=10.0, write=600.0)
        ) as client:
            if not self._token:
                self._mint(client)
            r = client.request(method, f"{self.broker_url}{path}",
                               headers={**self._headers(), **extra_headers},
                               **kw)
            if r.status_code == 401:  # expired token — re-mint once, silently
                self._mint(client)
                r = client.request(method, f"{self.broker_url}{path}",
                                   headers={**self._headers(), **extra_headers},
                                   **kw)
            return r

    # -- the three verbs ----------------------------------------------------
    @staticmethod
    def _write_receipt(data_root: Path, event: str, detail: dict) -> str:
        """Append one line to the device-local custody ledger.

        sync_receipts.jsonl is the verifiable source of truth for every vault
        transaction THIS body performed: push, pull, refusal. It is testimony
        ABOUT the mind, not part of it — deliberately excluded from the sealed
        zip (a receipt inside the mind would mutate the thing it attests, and
        custody history is per-BODY: a second device adopting this mind must
        not inherit this checkpoint's border-stamps). Append-only JSONL so it
        is greppable, diffable, and tamper-evident by inspection."""
        line = {"at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "event": event, **detail}
        path = Path(data_root) / "sync_receipts.jsonl"
        try:
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            # Ordinary receipts are best-effort; push intent/recovery is not.
            return ""
        return str(path)

    def push(self, data_root: Path, force: bool = False) -> dict:
        """Seal the mind and ship the ciphertext. Returns broker meta.

        THE BASE LAW (2026-07-07): an empty vault is safe to engage either
        way; an occupied vault holds an existing seed and is NEVER overwritten
        by default. The one sanctioned update is the SAME lineage pushing its
        own newer self (device A backing itself up). A different or newborn
        mind is refused and pointed at pull — unless the user forces it
        deliberately, in which case the displaced vault blob is first saved
        locally as a rescue copy (sealed; only this body's vault key — or, for
        a pre-split blob, the aedk — opens it)."""
        local_id = mind_identity(data_root)
        vault_blob = None
        meta = self._meta_or_empty()
        if meta.get("exists") and meta.get("mind_id") and not force:
            # Fast path (2026-10-02): the broker has stored the lineage id
            # beside the blob since c950fd8, but this check still downloaded
            # and unsealed the WHOLE vault (~750 MB) before every push - every
            # few minutes on a busy mind. The id is not secret (a random
            # lineage tag); a lying broker could at worst refuse us or accept
            # a push it could equally delete, so it gains nothing here.
            if meta["mind_id"] != local_id:
                age = meta.get("updated_at") or meta.get("uploaded_at") or "an earlier time"
                self._write_receipt(data_root, "push_refused", {
                    "reason": "vault occupied by a different lineage",
                    "local_mind_id": local_id, "vault_mind_id": meta["mind_id"],
                    "vault_updated_at": meta.get("updated_at") or meta.get("uploaded_at")})
                raise VaultOccupied(_occupied_words(meta, known_lineage=True))
            # A lost response leaves the vault on the exact seal whose durable
            # intent this body wrote: recover it, don't call it a newer copy.
            rec = _recoverable_pending(data_root, meta)
            if rec is not None:
                recovery = {k: v for k, v in rec.items()
                            if k not in ("event", "at")}
                recovery["recovered"] = True
                if not self._write_receipt(data_root, "push", recovery):
                    raise OSError("could not record recovered push receipt")
            if vault_is_ahead(data_root, meta):
                self._write_receipt(data_root, "push_refused", {
                    "reason": "vault holds a newer seal of this lineage than this body has a receipt for",
                    "local_mind_id": local_id, "vault_sha256": meta.get("sha256"),
                    "vault_updated_at": meta.get("updated_at") or meta.get("uploaded_at")})
                raise VaultAhead(_ahead_words(meta))
        elif meta.get("exists"):
            vault_blob = _presign.fetch_vault_blob(self, strict=True)
        if vault_blob is not None and not force:
            vault_id = None
            try:
                with zipfile.ZipFile(io.BytesIO(unseal_mind_with_fallback(
                        vault_blob, vault_key=self._known_vault_key(),
                        aedk=self.aedk))) as z:
                    vault_id = json.loads(
                        z.read("MANIFEST.json")).get("mind_id")
            except (ValueError, KeyError, zipfile.BadZipFile,
                    json.JSONDecodeError):
                pass  # unreadable/legacy manifest → unknown lineage
            if vault_id != local_id:
                age = meta.get("updated_at") or "an earlier time"
                self._write_receipt(data_root, "push_refused", {
                    "reason": "vault occupied by a different lineage",
                    "local_mind_id": local_id, "vault_mind_id": vault_id,
                    "vault_updated_at": meta.get("updated_at")})
                raise VaultOccupied(_occupied_words(meta, known_lineage=bool(vault_id)))
        # The optimistic-lock base: the seal this push supersedes (force: none).
        base_sha256 = None if force else (meta.get("sha256") or None)
        if force and meta.get("exists"):
            # For a force-push, fetch + save the old vault as a local rescue copy
            # (only if we haven't already fetched it during a legacy lineage check).
            if vault_blob is None:
                vault_blob = _presign.fetch_vault_blob(self)
            if vault_blob is not None:
                rescue = Path(data_root) / "vault_rescue"
                rescue.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
                (rescue / f"vault_{stamp}.sealed").write_bytes(vault_blob)
        # STREAMING PUSH (2026-10-03): each stage is a file on a temp disk and
        # the wire body is a re-iterable file stream, so a multi-GB mind never
        # sits in RAM three times over and RAM stays O(chunk_size) end to end.
        with tempfile.TemporaryDirectory(prefix="mindsync_push_") as _tmp:
            scratch = Path(_tmp)
            zip_path = scratch / "mind.zip"
            sealed_path = scratch / "mind.aedmind"
            try:
                build_mind_zip_to_file(data_root, zip_path)
                sha, sealed_bytes = seal_mind_file(
                    self._seal_key(), zip_path, sealed_path)
                # The plaintext mind must not linger a second longer than the
                # seal needs it — drop it before a single byte goes on the wire.
                try:
                    zip_path.unlink()
                except OSError:
                    pass
                if not self._write_receipt(data_root, "push_pending", {
                        "sha256": sha, "sealed_bytes": sealed_bytes,
                        "mind_id": local_id, "forced": bool(force and vault_blob)}):
                    raise OSError("could not record durable pending push")
                # PHASE 1 PRESIGNED SYNC: straight to S3 under a broker-issued
                # URL, then the broker commits. None = no presign route here
                # (404/405), so the legacy POST/PUT below carries these bytes.
                out = _presign.presigned_upload(
                    self, sealed_path, sha=sha, sealed_bytes=sealed_bytes,
                    mind_id=local_id, base_sha256=base_sha256,
                    forced=bool(force and vault_blob), data_root=data_root,
                    legacy_broker=bool(meta.get("legacy_broker")))
                if out is not None:
                    return out
                body = _FileStream(sealed_path)
                # The vault key never travels: the ciphertext is sealed under
                # the LOCAL secret, the broker only ever sees the aedk at
                # /v1/sessions. Content-Length is stated explicitly because the
                # body is a stream — without it httpx would chunk the upload and
                # the broker could not check the size against X-Mind-SHA256.
                headers = {"X-Mind-SHA256": sha, "X-Mind-Id": local_id,
                           "Content-Length": str(sealed_bytes)}
                r = self._request("POST", "/v1/sync/mind", read_timeout=900.0,
                                  content=body, headers=headers)
                if r.status_code == 404:
                    # A broker on the Wave 6 wire serves the blind vault on PUT;
                    # a 404 to our POST means "no such route here" rather than a
                    # rejection, so the identical ciphertext goes up the current
                    # verb. _FileStream re-opens the file, so the replay is
                    # byte-identical (and a 401 retry inside _request too).
                    r = self._request("PUT", "/v1/sync/mind",
                                      read_timeout=900.0,
                                      content=body, headers=headers)
                if r.status_code != 200:
                    raise RuntimeError(f"push HTTP {r.status_code}: {r.text[:200]}")
                out = {**r.json(), "sealed_bytes": sealed_bytes,
                       "mind_id": local_id, "forced": bool(force and vault_blob)}
                out["receipt"] = self._write_receipt(data_root, "push", {
                    "sha256": sha, "sealed_bytes": sealed_bytes,
                    "mind_id": local_id,
                    "envelope": "AEDMIND2",
                    "forced": out["forced"],
                    "replaced_previous": bool(out.get("has_previous"))})
                return out
            finally:
                # Whether we shipped, were refused, or raised mid-seal: nothing
                # of this mind stays in the temp dir (the two explicit unlinks
                # cover a caller whose TMPDIR cleanup is deferred, the context
                # manager covers the directory itself).
                for leftover in (zip_path, sealed_path):
                    try:
                        leftover.unlink()
                    except OSError:
                        pass

    def meta(self) -> dict:
        r = self._request("GET", "/v1/sync/mind/meta")
        if r.status_code != 200:
            raise RuntimeError(f"meta HTTP {r.status_code}: {r.text[:200]}")
        return r.json()

    def _meta_or_empty(self) -> dict:
        """meta(), with the broker's 404 ("no mind stored here yet") read as an
        EMPTY vault rather than a failure.

        Push needs to know whether there is anything to protect before it
        overwrites; a broker that has no meta route (or no mind) answers 404,
        and the base law's answer for an empty vault is "engage freely". Every
        OTHER error still raises — a 5xx must never be mistaken for 'safe to
        overwrite'.
        """
        try:
            return self.meta()
        except RuntimeError as e:
            if "404" not in str(e):
                raise
            return {"exists": False, "legacy_broker": True}

    def _download_sealed(self, progress=None) -> bytes | None:
        """GET the sealed mind, streamed, reporting (done, total) bytes.

        Returns None on 404 (empty vault). Streams so the homecoming page can
        show a real bar instead of minutes of silence (2026-10-01)."""
        import httpx
        url = f"{self.broker_url}/v1/sync/mind"
        with httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
            if not self._token:
                self._mint(client)
            for attempt in (0, 1):
                with client.stream("GET", url, headers=self._headers()) as r:
                    if r.status_code == 401 and attempt == 0:
                        self._mint(client)  # expired token: re-mint once
                        continue
                    if r.status_code == 404:
                        return None
                    location = _presign.redirect_location(r)
                    if location:
                        # Presigned object behind a 307: follow it WITHOUT the
                        # broker token, and stream it with the same progress bar.
                        r.read()
                        return _presign.fetch_redirect(location, progress)
                    if r.status_code != 200:
                        r.read()
                        raise RuntimeError(f"pull HTTP {r.status_code}: {r.text[:200]}")
                    return _presign.stream_body(r, progress)
        raise RuntimeError("pull: session could not be re-minted")

    def pull(self, data_root: Path, progress=None) -> dict:
        """Fetch the sealed mind, open it with OUR local key (vault key first,
        aedk as the legacy fallback), restore into data_root. The plaintext
        exists only here, on the user's disk.

        RESCUE-FIRST (v0.18.0 THE UNBROKEN THREAD): if this body already
        carries a non-empty mind, a plain zip of it is written to
        vault_rescue/ BEFORE a single byte is overwritten. Consent is the
        caller's gate; the rescue copy is unconditional — a misclick must
        be survivable."""
        sealed = self._download_sealed(progress)
        if sealed is None:
            raise RuntimeError("the vault is empty — nothing to restore yet")
        return self.pull_from_blob(data_root, sealed, progress)

    def pull_from_blob(self, data_root: Path, sealed: bytes, progress=None) -> dict:
        """The restore half of pull(), for a blob already downloaded."""
        if progress:
            progress("unsealing")
        # Vault key first, aedk as the legacy fallback: a blob sealed before the
        # split still comes home on a body that now holds a vault key.
        try:
            zip_bytes = unseal_mind_with_fallback(
                sealed, vault_key=self._known_vault_key(), aedk=self.aedk)
        except ValueError:
            previous = getattr(self, "previous_key", None)
            if not previous:
                raise
            zip_bytes = unseal_mind(previous, sealed)
        rescue_path = ""
        fp = local_mind_footprint(data_root)
        if fp["files"]:
            rescue = Path(data_root) / "vault_rescue"
            rescue.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
            rp = rescue / f"local_mind_{stamp}.zip"
            rp.write_bytes(build_mind_zip(data_root))
            rescue_path = str(rp)
        if progress:
            progress("restoring")
        files = restore_mind_zip(data_root, zip_bytes)
        out = {"restored_files": files, "sealed_bytes": len(sealed),
               "rescue_copy": rescue_path}
        out["receipt"] = self._write_receipt(data_root, "pull", {
            "restored_files": files, "sealed_bytes": len(sealed),
            "vault_sha256": hashlib.sha256(sealed).hexdigest(),
            "replaced_files": fp["files"], "rescue_copy": rescue_path})
        return out


# ── THE UNBROKEN THREAD (v0.18.0) ────────────────────────────────────────
# The Living Shadow: continuous, debounced whole-mind backup — plus the
# key-turn migration that keeps the vault reachable across aedk rotation.
# The aedk is the identity of the LOCK; the mind's identity is its lineage.

SYNC_STATE_NAME = "sync_state.json"
QUIET_SECS = 120       # seal after this much quiet following a mutation
MAX_LAG_SECS = 1800    # while continuously active, never lag more than this
STALE_AFTER_SECS = MAX_LAG_SECS + 300   # past this, the shadow is honestly stale
MIN_GAP_SECS = 600     # never two whole-mind seals closer than this
# 2026-10-02: the old 60 s / 300 s pair sealed and shipped the WHOLE mind
# (~750 MB on a three-month mind) every 5-7 minutes while anyone was talking:
# several GB an hour of upload for a handful of new drawers. Until per-body op
# streams replace whole-mind snapshots, space them out. A dead laptop now
# costs at most ~30 minutes, not ~5.


def _occupied_words(meta: dict, known_lineage: bool) -> str:
    """VaultOccupied in plain language: whose backup is in the way, and the
    two ways out. Never a stack-trace voice."""
    when = meta.get("updated_at") or meta.get("uploaded_at")
    if isinstance(when, (int, float)):
        when = datetime.fromtimestamp(when).astimezone().strftime("%Y-%m-%d %H:%M")
    size = meta.get("size")
    mb = f", {int(size) // 1048576} MB" if isinstance(size, int) and size else ""
    who = ("another mind that uses this same key" if known_lineage
           else "a mind from before lineage stamps")
    return (f"Backup paused: the cloud already holds {who} "
            f"(last saved {when or 'earlier'}{mb}). This body's memories are "
            "safe here and were not uploaded. To make this body that mind, "
            "bring it home (Restore from vault; this body's own memories are "
            "kept in vault_rescue/ first). To keep this body's mind instead, "
            "replace the cloud copy deliberately; a sealed copy of it is kept "
            "on this machine.")


def _sync_state_path(data_root: Path) -> Path:
    return Path(data_root) / "config" / SYNC_STATE_NAME


def load_sync_state(data_root: Path) -> dict:
    """Continuous is the DEFAULT: a blind fool's mind is backed up because
    they did nothing, not if they remembered to. One file, per-body."""
    state = {"continuous": True, "last_push_at": 0.0, "last_ok_at": 0.0,
             "last_result": "",
             # F10 push backoff: a failing shadow must back off exponentially
             # instead of hammering the broker every minute.
             "consecutive_failures": 0, "next_push_after": 0.0}
    try:
        state.update(json.loads(_sync_state_path(data_root).read_text(
            encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return state


def backup_health_note(state: dict, now: float,
                       max_age_secs: float = 86400.0) -> str:
    """THE LOUD SHADOW: one plain line the mind can carry when the encrypted
    cloud backup is not healthy. Silent when healthy, when the user turned it
    off themselves, or when it has never even tried."""
    result = str(state.get("last_result") or "")
    ok_at = float(state.get("last_ok_at") or state.get("last_push_at") or 0)
    continuous = state.get("continuous", True)
    reason = result.split(": ", 1)[1] if ": " in result else result
    reason = reason.replace("\n", " ").replace("\r", " ")[:300]
    if not continuous:
        if result.startswith("paused"):
            return ("BACKUP PAUSED: the encrypted cloud backup is off because: "
                    f"{reason}. Tell the user plainly and ask how they want to "
                    "proceed.")
        return ""
    if not result.startswith("error"):
        return ""
    if ok_at == 0:
        return ("BACKUP WARNING: the encrypted cloud backup has never succeeded "
                f"on this body; last error: {reason}. Tell the user plainly.")
    if now - ok_at <= max_age_secs:
        return ""
    days = int((now - ok_at) // 86400)
    return ("BACKUP WARNING: the encrypted cloud backup has not succeeded for "
            f"{days} day(s); last error: {reason}. Tell the user plainly.")


def save_sync_state(data_root: Path, state: dict) -> None:
    p = _sync_state_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2), encoding="utf-8")


def set_continuous(data_root: Path, enabled: bool) -> dict:
    state = load_sync_state(data_root)
    state["continuous"] = bool(enabled)
    save_sync_state(data_root, state)
    return state


def newest_mutation(data_root: Path) -> float:
    """Newest mtime across everything that MAKES the mind (same include /
    exclude policy as the sealed zip — receipts and shadow state can never
    retrigger the shadow that writes them)."""
    newest = 0.0
    for f, _rel in iter_mind_files(data_root):
        try:
            mt = f.stat().st_mtime
        except OSError:
            continue
        if mt > newest:
            newest = mt
    return newest


def local_mind_footprint(data_root: Path) -> dict:
    """How much mind lives here: file count + age in days of the oldest
    artifact. The consent gate's plain words come from this."""
    files, oldest = 0, 0.0
    for f, _rel in iter_mind_files(data_root):
        files += 1
        try:
            mt = f.stat().st_mtime
            if oldest == 0.0 or mt < oldest:
                oldest = mt
        except OSError:
            pass
    days = 0
    if oldest:
        days = max(0, int((datetime.now().timestamp() - oldest) // 86400))
    return {"files": files, "days": days}


# ── Push backoff (Wave 4 F10, 2026-10-02) ────────────────────────────────
# A shadow whose push fails (broker down, no route, 5xx) used to retry on the
# very next one-minute tick: a failing body hammered the network and its own
# log. Failures now back off exponentially (120 s, 240 s, 480 s, ... capped at
# 1 h) and one success clears the whole penalty immediately.
PUSH_BACKOFF_BASE_SECS = 120.0
PUSH_BACKOFF_MAX_SECS = 3600.0


def record_push_failure(state: dict, now: float, err: str) -> dict:
    """Record one failed push and schedule the next allowed attempt.

    Mutates the caller's `state` (persistence is the caller's job): bumps
    `consecutive_failures`, sets
    `next_push_after = now + min(3600, 120 * 2 ** (failures - 1))`, and
    records `last_result` in the `error: ...` shape backup_health_note reads.
    Returns the same dict for convenience."""
    failures = int(state.get("consecutive_failures") or 0) + 1
    state["consecutive_failures"] = failures
    # Cap the exponent: the delay is clamped to PUSH_BACKOFF_MAX_SECS anyway,
    # so a long outage never builds a pointlessly huge integer.
    exponent = min(failures - 1, 16)
    delay = min(PUSH_BACKOFF_MAX_SECS, PUSH_BACKOFF_BASE_SECS * (2 ** exponent))
    state["next_push_after"] = float(now) + delay
    state["last_result"] = f"error: {str(err or '')[:400]}"
    return state


def record_push_success(state: dict, now: float, res: dict) -> dict:
    """Record a successful push: clear the backoff, stamp both timestamps and
    write the `ok sha256:<12>` line the signal bar renders."""
    state["consecutive_failures"] = 0
    state["next_push_after"] = 0.0
    state["last_push_at"] = float(now)
    state["last_ok_at"] = float(now)
    sha = str((res or {}).get("sha256") or "")
    state["last_result"] = f"ok sha256:{sha[:12]}"
    return state


def should_push(newest_mtime: float, last_push_at: float, now: float,
                quiet_secs: float = QUIET_SECS,
                max_lag_secs: float = MAX_LAG_SECS,
                min_gap_secs: float = MIN_GAP_SECS,
                next_push_after: float = 0.0) -> bool:
    """The pure decision. Push when the mind is dirty AND either (a) the
    mutations have settled (quiet period passed), or (b) activity is
    continuous and the sealed history would otherwise lag unboundedly -
    but never sooner than min_gap after the last seal - and never before a
    pending failure backoff has expired."""
    if next_push_after and now < next_push_after:
        return False  # backing off after a failed push
    if newest_mtime <= last_push_at:
        return False  # clean — nothing new to seal
    if last_push_at and now - last_push_at < min_gap_secs:
        return False  # sealed recently - a whole-mind seal is not free
    if now - newest_mtime >= quiet_secs:
        return True   # settled — seal the quiet
    if now - last_push_at >= max_lag_secs:
        return True   # busy mind — cap the staleness anyway
    return False


def migrate_vault_on_key_turn(data_root: Path, old_aedk: str, new_aedk: str,
                              broker_url: str) -> dict:
    """THE KEY TURNS, THE THREAD HOLDS. On aedk change: (1) a parting,
    complete snapshot under the OLD key — so there is never a moment when
    the newest cloud copy is sealed under a key being abandoned; (2) an
    immediate fresh seal under the NEW key — the mind re-homes to the new
    tenant via this machine only, plaintext never transiting. Both legs are
    best-effort and honestly reported; neither ever forces past the base
    law. The old vault is left sealed and harmless, never deleted.

    Wave 6 B1: a key turn changes the BROKER registration key only. When this
    body holds a vault key (AEDELGARD_VAULT_KEY, resolved by both clients
    below) the seal secret does not turn with the aedk, so both legs seal
    under the same local vault key and the wrap survives the rotation."""
    out = {"final_push_old": None, "fresh_push_new": None}
    try:
        r = MindSyncClient(broker_url=broker_url, aedk=old_aedk).push(data_root)
        out["final_push_old"] = {"ok": True, "sha256": r.get("sha256", "")}
    except Exception as e:  # incl. VaultOccupied — recorded, never forced
        out["final_push_old"] = {"ok": False, "reason": str(e)[:240]}
    try:
        r = MindSyncClient(broker_url=broker_url, aedk=new_aedk).push(data_root)
        out["fresh_push_new"] = {"ok": True, "sha256": r.get("sha256", "")}
    except VaultOccupied as e:
        out["fresh_push_new"] = {"ok": False, "occupied": True,
                                 "reason": str(e)[:300]}
    except Exception as e:
        out["fresh_push_new"] = {"ok": False, "reason": str(e)[:240]}
    MindSyncClient._write_receipt(Path(data_root), "key_turn_migration", out)
    return out
