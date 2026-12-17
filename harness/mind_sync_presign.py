"""Presigned S3 transfer helpers for Mind Sync (SPEC_presigned_s3_sync.md).

Phase 1 of direct-to-storage sync: the broker signs, S3 holds the bytes, the
broker only commits. Kept in its own module so `harness/mind_sync.py` stays
under the code-health line ceiling.

What lives here:

* ``_FileSliceStream`` — a re-iterable body over ONE ``[offset, offset+length)``
  slice of a file on disk, so a multipart part goes on the wire with an explicit
  Content-Length and peak RAM stays ``O(chunk_size)``.
* ``presigned_upload`` — ``POST /v1/sync/mind/presign`` -> direct S3 single or
  multipart PUT (NO broker auth headers) -> ``POST /v1/sync/mind/commit``.
* ``redirect_location`` / ``fetch_redirect`` / ``stream_body`` — auth-stripped
  following of 301/302/303/307/308 ``Location`` hops on ``GET /v1/sync/mind``.

``httpx`` is imported LAZILY inside every function that needs it: tests (and the
body at large) monkeypatch ``httpx.Client``, and a module-level import would
capture the unpatched class.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from .mind_sync_stream import _FileStream

PRESIGN_PATH = "/v1/sync/mind/presign"
COMMIT_PATH = "/v1/sync/mind/commit"
MIND_PATH = "/v1/sync/mind"
FORMAT_V2 = "AEDMIND2"

# 301/302/303/307/308 with a Location header: the broker pointing the client at
# a pre-signed object URL instead of proxying the bytes itself.
REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})

_CHUNK = 1 << 20


class _FileSliceStream:
    """A RE-ITERABLE streaming HTTP body over one slice of a file on disk.

    Multipart uploads need each part to be its own request with an explicit
    ``Content-Length``, and a retry must replay byte-identical ciphertext.
    Holding only ``(path, offset, length)`` keeps peak RAM at ``O(chunk_size)``:
    the file is seeked and read afresh on every ``iter()``.
    """

    __slots__ = ("path", "offset", "length", "chunk_size")

    def __init__(self, path: Path, offset: int, length: int,
                 chunk_size: int = _CHUNK):
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        if offset < 0 or length < 0:
            raise ValueError("offset and length must be non-negative")
        self.path = Path(path)
        self.offset = int(offset)
        self.length = int(length)
        self.chunk_size = int(chunk_size)

    def __bool__(self) -> bool:
        return True

    def __len__(self) -> int:
        return self.length

    def __iter__(self):
        remaining = self.length
        with self.path.open("rb") as fh:
            fh.seek(self.offset)
            while remaining > 0:
                chunk = fh.read(min(self.chunk_size, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (f"_FileSliceStream({self.path!s}, offset={self.offset}, "
                f"length={self.length})")


# ── redirects (auth-stripped) ───────────────────────────────────────────────

def redirect_location(r) -> str:
    """The ``Location`` of a redirect response, or ``""`` for anything else.

    Returns "" (never raises) for responses without headers, so a client whose
    ``_request`` is faked with a bare namespace is not forced to grow one.
    """
    if getattr(r, "status_code", 0) not in REDIRECT_CODES:
        return ""
    headers = getattr(r, "headers", None) or {}
    return headers.get("location", "") or ""


def stream_body(r, progress: Callable[..., None] | None = None,
                *, chunk_size: int = _CHUNK) -> bytes:
    """Drain a streamed response into bytes, ticking ``progress`` per chunk."""
    total = int(r.headers.get("content-length") or 0)
    buf = bytearray()
    if progress:
        progress("downloading", 0, total)
    for chunk in r.iter_bytes(chunk_size=chunk_size):
        buf.extend(chunk)
        if progress:
            progress("downloading", len(buf), total)
    return bytes(buf)


def fetch_redirect(location: str, progress: Callable[..., None] | None = None,
                   *, chunk_size: int = _CHUNK, max_hops: int = 5) -> bytes:
    """Fetch a presigned object URL, and any hops after it, WITHOUT our auth.

    The broker Bearer token and the device fingerprint stay behind: a presigned
    URL carries its own signature, S3 rejects foreign auth headers, and the
    broker's token must never cross to an external host.
    """
    import httpx
    url = location
    with httpx.Client(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
        for _ in range(max_hops):
            with client.stream("GET", url) as r:
                nxt = redirect_location(r)
                if nxt:
                    r.read()
                    url = nxt
                    continue
                if r.status_code != 200:
                    r.read()
                    raise RuntimeError(
                        f"pull redirect HTTP {r.status_code}: {r.text[:200]}")
                return stream_body(r, progress, chunk_size=chunk_size)
    raise RuntimeError("pull: too many redirects")


def fetch_vault_blob(client, *, strict: bool = False) -> bytes | None:
    """GET ``/v1/sync/mind`` through the broker, following a 307 to S3.

    ``strict`` keeps the lineage-check behaviour of push(): any status that is
    neither 200 nor 404 is a RuntimeError. Without it (the force-push rescue
    copy) a non-200 simply means "nothing to rescue".
    """
    r = client._request("GET", MIND_PATH)
    location = redirect_location(r)
    if location:
        return fetch_redirect(location)
    if r.status_code == 200:
        return r.content
    if r.status_code == 404 or not strict:
        return None
    raise RuntimeError(f"vault check HTTP {r.status_code}: {r.text[:200]}")


# ── presigned upload ────────────────────────────────────────────────────────

def presigned_upload(client, sealed_path: Path, *, sha: str, sealed_bytes: int,
                     mind_id: str, base_sha256: str | None, data_root: Path,
                     forced: bool = False, legacy_broker: bool = False) -> dict | None:
    """Ship the sealed mind straight to S3 under broker-issued presigned URLs.

    Returns the finished push result dict on success, or ``None`` when this
    broker has no presign route (HTTP 404/405) and the caller must use the
    legacy ``POST``/``PUT /v1/sync/mind`` path. A 409 is the vault guard
    refusing the write (typed error + ``push_refused`` receipt); anything else
    is a hard RuntimeError — never a silent fallback to legacy.
    """
    if not getattr(client, "broker_url", ""):
        # Bare __new__ test doubles that stub only _request without a broker
        # URL stay on the legacy route.
        return None
    payload = {"size": sealed_bytes, "sha256": sha, "mind_id": mind_id,
               "base_sha256": base_sha256, "format": FORMAT_V2}
    r = client._request("POST", PRESIGN_PATH, json=payload)
    if r.status_code in (404, 405):
        return None
    if r.status_code == 409:
        raise _refusal(client, data_root, r, stage="presign",
                       mind_id=mind_id, sha256=sha)
    if r.status_code != 200:
        if legacy_broker and r.status_code >= 500:
            return None
        raise RuntimeError(
            f"push HTTP {r.status_code} (presign): {r.text[:200]}")
    spec = r.json() or {}
    mode = spec.get("mode") or "single"
    parts: list[dict] = []
    with _s3_client() as s3:
        if mode == "multipart":
            parts = _upload_parts(s3, sealed_path, spec, sealed_bytes)
        else:
            _put(s3, spec.get("url", ""), _FileStream(sealed_path), sealed_bytes,
                 extra=spec.get("headers"), what="push S3 PUT")
    commit = {"upload_id": spec.get("upload_id", ""), "sha256": sha,
              "size": sealed_bytes, "mind_id": mind_id,
              "base_sha256": base_sha256, "format": FORMAT_V2}
    if mode == "multipart":
        commit["parts"] = parts
    r = client._request("POST", COMMIT_PATH, read_timeout=300.0, json=commit)
    if r.status_code == 409:
        raise _refusal(client, data_root, r, stage="commit",
                       mind_id=mind_id, sha256=sha)
    if r.status_code != 200:
        raise RuntimeError(f"push commit HTTP {r.status_code}: {r.text[:200]}")
    out = {**(r.json() or {}), "sealed_bytes": sealed_bytes,
           "mind_id": mind_id, "forced": bool(forced)}
    out["receipt"] = client._write_receipt(data_root, "push", {
        "sha256": sha, "sealed_bytes": sealed_bytes, "mind_id": mind_id,
        "envelope": FORMAT_V2, "forced": out["forced"],
        "replaced_previous": bool(out.get("has_previous"))})
    return out


def _s3_client():
    """A CLEAN httpx client for storage hosts: none of our headers, ever."""
    import httpx
    return httpx.Client(timeout=httpx.Timeout(600.0, connect=10.0))


def _put(s3, url: str, body, length: int, *, extra, what: str):
    """One presigned PUT with an explicit Content-Length; non-2xx raises."""
    if not url:
        raise RuntimeError(f"{what}: broker supplied no URL")
    headers = {"Content-Length": str(int(length))}
    headers.update(extra or {})
    r = s3.put(url, content=body, headers=headers)
    if not 200 <= r.status_code < 300:
        raise RuntimeError(f"{what} HTTP {r.status_code}: {r.text[:200]}")
    return r


def _part_ranges(spec: dict, sealed_bytes: int):
    """``(part_number, part, offset, length)`` for each part, in part order."""
    part_size = int(spec.get("part_size") or 0)
    raw = spec.get("parts") or []
    ordered = sorted(raw, key=lambda p: int(p.get("part_number") or 0))
    out = []
    for idx, part in enumerate(ordered, start=1):
        number = int(part.get("part_number") or idx)
        if part.get("offset") is not None:
            offset = int(part["offset"])
        else:
            offset = (number - 1) * part_size if part_size > 0 else 0
        offset = max(0, min(offset, sealed_bytes))
        room = sealed_bytes - offset
        if part.get("length") is not None:
            length = int(part["length"])
        else:
            length = part_size if part_size > 0 else room
        out.append((number, part, offset, max(0, min(length, room))))
    return out


def _upload_parts(s3, sealed_path: Path, spec: dict, sealed_bytes: int) -> list[dict]:
    """PUT every part, returning ``{"part_number", "etag"}`` for the commit."""
    collected: list[dict] = []
    for number, part, offset, length in _part_ranges(spec, sealed_bytes):
        part_extra = {**(spec.get("headers") or {}), **(part.get("headers") or {})}
        r = _put(s3, part.get("url", ""),
                 _FileSliceStream(sealed_path, offset, length), length,
                 extra=part_extra, what=f"push S3 part {number} PUT")
        etag = r.headers.get("etag") or r.headers.get("ETag") or ""
        if not etag:
            raise RuntimeError(f"push S3 part {number} returned no ETag")
        collected.append({"part_number": number, "etag": etag})
    return collected


def _refusal(client, data_root: Path, r, *, stage: str, mind_id: str,
             sha256: str):
    """Record a ``push_refused`` receipt and return the typed vault-guard error."""
    from .mind_sync import VaultAhead, VaultOccupied
    code = ""
    try:
        body = r.json()
    except (ValueError, TypeError):
        body = None
    if isinstance(body, dict):
        code = str(body.get("error") or "")
    client._write_receipt(data_root, "push_refused", {
        "reason": f"vault conflict at {stage}", "local_mind_id": mind_id,
        "sha256": sha256, "broker_error": code or None, "stage": stage})
    if code == "vault_occupied":
        return VaultOccupied(
            "the vault already holds a mind from a different lineage — pull it, "
            "or push again with force to replace it (a sealed rescue copy of "
            "the displaced vault is kept first)")
    return VaultAhead(
        "the vault holds a newer seal of this lineage than this body has a "
        "receipt for — pull it before pushing again")


__all__ = ["_FileSliceStream", "presigned_upload", "fetch_redirect",
           "fetch_vault_blob", "redirect_location", "stream_body",
           "REDIRECT_CODES"]
