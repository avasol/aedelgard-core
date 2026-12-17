"""Acceptance tests for Phase 1 presigned S3 upload/download in MindSyncClient."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from harness import mind_sync as ms


AEDK = "aedk_test_presigned_sync_key_0123456789"


def _seed_mind(root: Path, soul: str = "I am a test mind.") -> None:
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "memory").mkdir(parents=True, exist_ok=True)
    (root / "config" / "SOUL.md").write_text(soul, encoding="utf-8")
    (root / "memory" / "2026-12-17.md").write_text("day one\n" * 600, encoding="utf-8")


_ORIG_HTTPX_CLIENT = httpx.Client


def _install_mock_transport(monkeypatch, handler):
    class _MockClient(_ORIG_HTTPX_CLIENT):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _MockClient)


def test_presigned_single_put_happy_path(tmp_path: Path, monkeypatch):
    root = tmp_path / "mind"
    _seed_mind(root)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))

    presign_bodies: list[dict] = []
    commit_bodies: list[dict] = []
    s3_puts: list[tuple[str, dict, bytes]] = []
    legacy_calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url_s = str(req.url)
        if req.url.host == "s3.example.test":
            assert req.method == "PUT"
            s3_puts.append((url_s, {k.lower(): v for k, v in req.headers.items()}, req.content))
            return httpx.Response(200, headers={"ETag": '"etag-single-1"'})
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "tok-single"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(200, json={"exists": False})
        if req.url.path == "/v1/sync/mind/presign" and req.method == "POST":
            assert req.headers.get("authorization") == "Bearer tok-single"
            presign_bodies.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "upload_id": "up-single-1",
                    "mode": "single",
                    "url": "https://s3.example.test/staging/up-single-1.bin?X-Amz-Signature=sig1",
                    "expires_in": 900,
                },
            )
        if req.url.path == "/v1/sync/mind/commit" and req.method == "POST":
            assert req.headers.get("authorization") == "Bearer tok-single"
            commit_bodies.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"stored": True, "has_previous": False})
        if req.url.path == "/v1/sync/mind":
            legacy_calls.append(req.method)
            return httpx.Response(500)
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, handler)
    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)
    out = client.push(root)

    assert out["stored"] is True
    assert out["forced"] is False
    assert legacy_calls == []
    assert len(presign_bodies) == 1
    assert len(s3_puts) == 1
    assert len(commit_bodies) == 1

    s3_url, s3_hdrs, s3_body = s3_puts[0]
    assert "X-Amz-Signature=sig1" in s3_url
    assert "authorization" not in s3_hdrs
    assert "x-device-fingerprint" not in s3_hdrs
    assert int(s3_hdrs.get("content-length", "0")) == len(s3_body)
    assert s3_body.startswith(ms.MAGIC_V2)

    sha = hashlib.sha256(s3_body).hexdigest()
    assert presign_bodies[0]["size"] == len(s3_body)
    assert presign_bodies[0]["sha256"] == sha
    assert presign_bodies[0]["format"] == "AEDMIND2"
    assert presign_bodies[0]["base_sha256"] is None
    assert commit_bodies[0]["upload_id"] == "up-single-1"
    assert commit_bodies[0]["sha256"] == sha
    assert commit_bodies[0]["size"] == len(s3_body)
    assert commit_bodies[0]["format"] == "AEDMIND2"

    # Ciphertext is intact and opens locally.
    plain_zip = ms.unseal_mind(AEDK, s3_body)
    with zipfile.ZipFile(io.BytesIO(plain_zip)) as zf:
        assert "config/SOUL.md" in zf.namelist()

    # Temp files cleaned up.
    assert list(scratch.iterdir()) == []


def test_presigned_multipart_upload_happy_path(tmp_path: Path, monkeypatch):
    root = tmp_path / "mind"
    _seed_mind(root, soul="Multipart soul " + ("x" * 2000))

    part_size = 256  # small part size to force >= 3 parts even after zip compression
    part_puts: dict[int, tuple[dict, bytes]] = {}
    commit_bodies: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "s3.example.test":
            assert req.method == "PUT"
            part_num = int(req.url.path.rsplit("/", 1)[-1])
            hdrs = {k.lower(): v for k, v in req.headers.items()}
            part_puts[part_num] = (hdrs, req.content)
            return httpx.Response(200, headers={"ETag": f'"etag-part-{part_num}"'})
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "tok-mp"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(200, json={"exists": False})
        if req.url.path == "/v1/sync/mind/presign" and req.method == "POST":
            body = json.loads(req.content.decode("utf-8"))
            total = int(body["size"])
            n_parts = (total + part_size - 1) // part_size
            assert n_parts >= 3, f"expected >= 3 parts for test, got {n_parts}"
            parts = [
                {
                    "part_number": i + 1,
                    "url": f"https://s3.example.test/mp/{i + 1}?X-Amz-Signature=p{i + 1}",
                }
                for i in range(n_parts)
            ]
            return httpx.Response(
                200,
                json={
                    "upload_id": "up-mp-1",
                    "mode": "multipart",
                    "part_size": part_size,
                    "parts": parts,
                    "expires_in": 900,
                },
            )
        if req.url.path == "/v1/sync/mind/commit" and req.method == "POST":
            commit_bodies.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"stored": True, "has_previous": True})
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, handler)
    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)
    out = client.push(root)

    assert out["stored"] is True
    assert len(part_puts) >= 3
    assembled = bytearray()
    for pnum in sorted(part_puts):
        hdrs, chunk = part_puts[pnum]
        assert "authorization" not in hdrs
        assert "x-device-fingerprint" not in hdrs
        assert int(hdrs.get("content-length", "0")) == len(chunk)
        assembled.extend(chunk)

    expected_sha = hashlib.sha256(bytes(assembled)).hexdigest()
    assert len(commit_bodies) == 1
    assert commit_bodies[0]["upload_id"] == "up-mp-1"
    assert commit_bodies[0]["sha256"] == expected_sha
    assert commit_bodies[0]["size"] == len(assembled)
    assert commit_bodies[0]["parts"] == [
        {"part_number": p, "etag": f'"etag-part-{p}"'} for p in sorted(part_puts)
    ]
    plain_zip = ms.unseal_mind(AEDK, bytes(assembled))
    with zipfile.ZipFile(io.BytesIO(plain_zip)) as zf:
        assert "config/SOUL.md" in zf.namelist()


def test_presigned_404_falls_back_to_legacy_post_and_put(tmp_path: Path, monkeypatch):
    root = tmp_path / "mind"
    _seed_mind(root)
    seen: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "tok-legacy"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(404)
        if req.url.path == "/v1/sync/mind/presign":
            return httpx.Response(404, text="not found")
        if req.url.path == "/v1/sync/mind" and req.method == "POST":
            return httpx.Response(404)
        if req.url.path == "/v1/sync/mind" and req.method == "PUT":
            assert req.content.startswith(ms.MAGIC_V2)
            return httpx.Response(200, json={"stored": True, "has_previous": False})
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, handler)
    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)
    out = client.push(root)

    assert out["stored"] is True
    assert ("POST", "/v1/sync/mind/presign") in seen
    assert ("POST", "/v1/sync/mind") in seen
    assert ("PUT", "/v1/sync/mind") in seen


@pytest.mark.parametrize(
    "stage,err_code,exc_type",
    [
        ("presign", "vault_moved", ms.VaultAhead),
        ("presign", "vault_occupied", ms.VaultOccupied),
        ("commit", "vault_moved", ms.VaultAhead),
    ],
)
def test_presigned_409_conflict_raises_typed_error_and_records_refusal(
    tmp_path: Path, monkeypatch, stage: str, err_code: str, exc_type
):
    root = tmp_path / "mind"
    _seed_mind(root)
    s3_touched = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "s3.example.test":
            s3_touched.append(req.method)
            return httpx.Response(200, headers={"ETag": '"e1"'})
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "tok-409"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(200, json={"exists": False})
        if req.url.path == "/v1/sync/mind/presign":
            if stage == "presign":
                return httpx.Response(409, json={"error": err_code, "message": "conflict"})
            return httpx.Response(
                200,
                json={
                    "upload_id": "up-race",
                    "mode": "single",
                    "url": "https://s3.example.test/staging/up-race.bin",
                    "expires_in": 900,
                },
            )
        if req.url.path == "/v1/sync/mind/commit":
            return httpx.Response(409, json={"error": err_code, "message": "conflict"})
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, handler)
    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)
    with pytest.raises(exc_type):
        client.push(root)

    if stage == "presign":
        assert s3_touched == [], "409 at presign must abort before uploading any bytes to S3"

    receipts = [
        json.loads(line)
        for line in (root / "sync_receipts.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert any(r.get("event") == "push_refused" for r in receipts)


def test_presigned_base_sha256_passed_when_exists_and_omitted_on_force(
    tmp_path: Path, monkeypatch
):
    root = tmp_path / "mind"
    _seed_mind(root)
    local_id = ms.mind_identity(root)
    prev_sha = "a" * 64
    # Record a matching push receipt so vault_is_ahead() is False.
    (root / "sync_receipts.jsonl").write_text(
        json.dumps({"event": "push", "sha256": prev_sha, "mind_id": local_id}) + "\n",
        encoding="utf-8",
    )
    prev_blob = ms.seal_mind(AEDK, ms.build_mind_zip(root))

    recorded_presign: list[dict] = []
    recorded_commit: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "s3.example.test":
            if req.method == "GET":
                return httpx.Response(200, content=prev_blob)
            return httpx.Response(200, headers={"ETag": '"e1"'})
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "tok-base"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(
                200,
                json={"exists": True, "mind_id": local_id, "sha256": prev_sha, "size": len(prev_blob)},
            )
        if req.url.path == "/v1/sync/mind" and req.method == "GET":
            return httpx.Response(
                307, headers={"Location": "https://s3.example.test/vault/prev.bin?sig=1"}
            )
        if req.url.path == "/v1/sync/mind/presign":
            recorded_presign.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "upload_id": f"up-{len(recorded_presign)}",
                    "mode": "single",
                    "url": "https://s3.example.test/staging/blob.bin",
                    "expires_in": 900,
                },
            )
        if req.url.path == "/v1/sync/mind/commit":
            recorded_commit.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"stored": True, "has_previous": True})
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, handler)
    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)

    # Normal push sends base_sha256 == prev_sha.
    client.push(root, force=False)
    assert recorded_presign[0]["base_sha256"] == prev_sha
    assert recorded_commit[0]["base_sha256"] == prev_sha

    # Force push omits base_sha256 (None) and rescues the displaced vault via 307 redirect.
    client.push(root, force=True)
    assert recorded_presign[1]["base_sha256"] is None
    assert recorded_commit[1]["base_sha256"] is None
    rescues = list((root / "vault_rescue").glob("vault_*.sealed"))
    assert len(rescues) == 1
    assert rescues[0].read_bytes() == prev_blob


def test_presigned_500_does_not_fallback_and_s3_error_skips_commit(tmp_path: Path, monkeypatch):
    root = tmp_path / "mind"
    _seed_mind(root)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))

    # Case 1: 500 on presign must NOT fall back to legacy /v1/sync/mind.
    legacy_hit = []

    def handler_500(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "tok-500"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(200, json={"exists": False})
        if req.url.path == "/v1/sync/mind/presign":
            return httpx.Response(500, text="internal error")
        if req.url.path == "/v1/sync/mind":
            legacy_hit.append(req.method)
            return httpx.Response(200, json={"stored": True})
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, handler_500)
    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)
    with pytest.raises(RuntimeError, match="500"):
        client.push(root)
    assert legacy_hit == []
    assert list(scratch.iterdir()) == []

    # Case 2: S3 PUT 403 must NOT call commit and must clean up temp files.
    commit_hit = []

    def handler_s3_fail(req: httpx.Request) -> httpx.Response:
        if req.url.host == "s3.example.test":
            return httpx.Response(403, text="AccessDenied")
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "tok-s3"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(200, json={"exists": False})
        if req.url.path == "/v1/sync/mind/presign":
            return httpx.Response(
                200,
                json={
                    "upload_id": "up-fail",
                    "mode": "single",
                    "url": "https://s3.example.test/staging/up-fail.bin",
                    "expires_in": 900,
                },
            )
        if req.url.path == "/v1/sync/mind/commit":
            commit_hit.append(True)
            return httpx.Response(200, json={"stored": True})
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, handler_s3_fail)
    client2 = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)
    with pytest.raises(RuntimeError, match="403"):
        client2.push(root)
    assert commit_hit == []
    assert list(scratch.iterdir()) == []


def test_download_307_redirect_strips_auth_reports_progress_and_restores(
    tmp_path: Path, monkeypatch
):
    src = tmp_path / "src_mind"
    _seed_mind(src, soul="Redirected soul")
    sealed = ms.seal_mind(AEDK, ms.build_mind_zip(src))

    s3_get_headers: list[dict] = []
    broker_attempts = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "s3.example.test":
            s3_get_headers.append({k.lower(): v for k, v in req.headers.items()})
            return httpx.Response(
                200,
                content=sealed,
                headers={"Content-Length": str(len(sealed))},
            )
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": f"tok-{broker_attempts[0]}"})
        if req.url.path == "/v1/sync/mind" and req.method == "GET":
            broker_attempts[0] += 1
            if broker_attempts[0] == 1:
                return httpx.Response(401, text="expired")
            return httpx.Response(
                307,
                headers={"Location": "https://s3.example.test/vault/latest.bin?X-Amz-Signature=dl1"},
            )
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, handler)
    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)

    ticks: list[tuple] = []
    dst = tmp_path / "dst_mind"
    dst.mkdir()
    out = client.pull(dst, progress=lambda *a: ticks.append(a))

    assert broker_attempts[0] == 2  # 401 -> re-mint -> 307
    assert len(s3_get_headers) == 1
    assert "authorization" not in s3_get_headers[0]
    assert "x-device-fingerprint" not in s3_get_headers[0]

    dl_ticks = [t for t in ticks if t[0] == "downloading"]
    assert dl_ticks[0] == ("downloading", 0, len(sealed))
    assert dl_ticks[-1] == ("downloading", len(sealed), len(sealed))
    assert out["sealed_bytes"] == len(sealed)
    assert (dst / "config" / "SOUL.md").read_text(encoding="utf-8") == "Redirected soul"
