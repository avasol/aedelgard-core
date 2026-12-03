"""Streaming file-backed helpers for Mind Sync (AEDMIND2).

Extracted from ``harness/mind_sync.py`` to keep both modules concise and
well below the code-health line ceiling. Holds:

* ``_read_chunk`` — bounded binary read helper for fixed-size frames.
* ``seal_mind_file_with`` — chunk-by-chunk AEDMIND2 file sealer with
  incremental SHA-256 and O(chunk_size) peak RAM.
* ``_FileStream`` — path-only, re-iterable HTTP body stream so POST->PUT
  fallbacks and 401 retries replay byte-identical ciphertext.
"""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path
from typing import Callable


def _read_chunk(fh, size: int) -> bytes:
    """Read exactly `size` bytes (or up to EOF) from a binary file object.

    A buffered reader normally satisfies this in one call; the loop is the
    honest guard for a short read so a chunk is never silently split into two
    frames. Bounded by `size`, never by the file's length — that is the whole
    point of the streaming seal.
    """
    parts: list[bytes] = []
    remaining = size
    while remaining > 0:
        piece = fh.read(remaining)
        if not piece:
            break
        parts.append(piece)
        remaining -= len(piece)
    if len(parts) == 1:
        return parts[0]
    return b"".join(parts)


def seal_mind_file_with(
    aedk: str,
    src_path: Path,
    dst_path: Path,
    *,
    chunk_size: int,
    derive_key: Callable[[str, bytes, bytes], bytes],
    magic_v2: bytes,
    salt_len: int,
    nonce_len: int,
    hkdf_info_v2: bytes,
) -> tuple[str, int]:
    """Seal a FILE under AEDMIND2 without holding plaintext or ciphertext in RAM.

    Byte-for-byte the envelope `seal_mind` writes:

        AEDMIND2 || salt(16) || chunk_size_be32(4) || num_chunks_be32(4)
                 || repeated for i in [0, num_chunks):
                        nonce_i(12) || ct_len_be32(4) || ciphertext_i

    with the same per-chunk AAD binding (magic + salt + geometry + index) and
    the same key derivation. Peak RAM is O(chunk_size), not O(mind).
    Returns `(sha256_hexdigest, sealed_bytes)`.
    """
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not aedk:
        raise ValueError("cannot seal the mind without the Aedelgard key (aedk)")
    if chunk_size <= 0 or chunk_size > 2**31 - 1:
        raise ValueError("chunk_size out of range")
    src_path = Path(src_path)
    dst_path = Path(dst_path)
    size = src_path.stat().st_size
    n = max(1, (size + chunk_size - 1) // chunk_size)
    salt = os.urandom(salt_len)
    aead = AESGCM(derive_key(aedk, salt, hkdf_info_v2))
    geom = struct.pack(">II", chunk_size, n)
    digest = hashlib.sha256()
    written = 0
    read_total = 0
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with src_path.open("rb") as fin, dst_path.open("wb") as fout:
            head = magic_v2 + salt + geom
            fout.write(head)
            digest.update(head)
            written += len(head)
            for i in range(n):
                chunk = _read_chunk(fin, chunk_size)
                read_total += len(chunk)
                nonce = os.urandom(nonce_len)
                aad = magic_v2 + salt + geom + struct.pack(">I", i)
                ct = aead.encrypt(nonce, chunk, aad)
                frame = nonce + struct.pack(">I", len(ct)) + ct
                fout.write(frame)
                digest.update(frame)
                written += len(frame)
            if read_total != size or fin.read(1):
                raise ValueError(
                    "source file changed while it was being sealed "
                    "(expected %d bytes, read %d)" % (size, read_total)
                )
    except BaseException:
        try:
            dst_path.unlink()
        except OSError:
            pass
        raise
    return digest.hexdigest(), written


class _FileStream:
    """A RE-ITERABLE streaming HTTP body over a file on disk.

    httpx accepts any iterable of bytes as a request body, but the retry paths
    in mind_sync send the SAME body more than once: a 404 on POST falls back to
    PUT, and a 401 re-mints the session and replays the request. Holding only
    the PATH means every `iter()` opens the file afresh and uploads identical
    ciphertext at O(chunk_size) RAM.
    """

    __slots__ = ("path", "chunk_size")

    def __init__(self, path: Path, chunk_size: int = 1024 * 1024):
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        self.path = Path(path)
        self.chunk_size = int(chunk_size)

    def __bool__(self) -> bool:
        return True

    def __len__(self) -> int:
        return self.path.stat().st_size

    def __iter__(self):
        with self.path.open("rb") as fh:
            while True:
                chunk = fh.read(self.chunk_size)
                if not chunk:
                    break
                yield chunk

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return f"_FileStream({self.path!s}, chunk_size={self.chunk_size})"
