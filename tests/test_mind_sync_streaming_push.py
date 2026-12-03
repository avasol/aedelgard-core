"""Acceptance tests for streaming MindSyncClient.push() (AEDMIND2 file-backed).

Guards against multi-GB RAM spikes and event-loop stalls during Living Shadow
pushes by ensuring build_mind_zip_to_file(), seal_mind_file(), and
MindSyncClient.push() stream through temporary files with O(chunk_size) RAM,
produce byte-valid AEDMIND2 ciphertext with matching SHA-256 and Content-Length,
survive 401/404 retries via re-iterable streaming bodies, and clean up temp
files on both success and failure.
"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

import harness.mind_sync as ms


AEDK = "aedk_stream_test_key_0123456789abcdef"


def _make_mind(root: Path, payload_size: int = 128 * 1024) -> Path:
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "memory").mkdir(parents=True, exist_ok=True)
    (root / "config" / "SOUL.md").write_text("# Test Mind\n", encoding="utf-8")
    (root / "memory" / "2026-12-02.md").write_text("x" * payload_size, encoding="utf-8")
    return root


def test_build_mind_zip_to_file_matches_in_memory_structure(tmp_path: Path):
    mind_dir = _make_mind(tmp_path / "mind", payload_size=32 * 1024)
    out_zip = tmp_path / "out.zip"
    ret = ms.build_mind_zip_to_file(mind_dir, out_zip)
    assert ret == out_zip
    assert out_zip.is_file() and out_zip.stat().st_size > 0

    mem_bytes = ms.build_mind_zip(mind_dir)
    with zipfile.ZipFile(out_zip) as zf_file, zipfile.ZipFile(io.BytesIO(mem_bytes)) as zf_mem:
        assert sorted(zf_file.namelist()) == sorted(zf_mem.namelist())
        for name in zf_file.namelist():
            if name == "MANIFEST.json":
                m1 = json.loads(zf_file.read(name))
                m2 = json.loads(zf_mem.read(name))
                assert m1["mind_id"] == m2["mind_id"]
                assert m1["files"] == m2["files"]
                assert m1["envelope"] == "AEDMIND2"
            else:
                assert zf_file.read(name) == zf_mem.read(name)


@pytest.mark.parametrize("size,chunk_size", [
    (0, 1024),
    (1024, 1024),
    (1024 * 3 + 77, 1024),
])
def test_seal_mind_file_roundtrips_with_unseal_mind(tmp_path: Path, size: int, chunk_size: int):
    src = tmp_path / "plain.bin"
    dst = tmp_path / "sealed.bin"
    raw = bytes((i * 31) % 251 for i in range(size))
    src.write_bytes(raw)

    sha, sealed_bytes = ms.seal_mind_file(AEDK, src, dst, chunk_size=chunk_size)
    blob = dst.read_bytes()
    assert sealed_bytes == len(blob)
    assert sha == hashlib.sha256(blob).hexdigest()
    assert blob.startswith(ms.MAGIC_V2)
    assert ms.unseal_mind(AEDK, blob) == raw


def test_seal_mind_file_validates_inputs(tmp_path: Path):
    src = tmp_path / "p.bin"
    src.write_bytes(b"hello")
    dst = tmp_path / "s.bin"
    with pytest.raises(ValueError):
        ms.seal_mind_file("", src, dst)
    with pytest.raises(ValueError):
        ms.seal_mind_file(AEDK, src, dst, chunk_size=0)


def test_push_streams_without_in_memory_zip_or_seal_and_survives_401_and_404(tmp_path: Path, monkeypatch):
    mind_dir = _make_mind(tmp_path / "mind", payload_size=64 * 1024)

    # Guarantee push() does NOT call the in-memory BytesIO / bytes sealers
    def _forbid(*_a, **_kw):
        raise AssertionError("push() must stream via file helpers, not in-memory bytes")

    monkeypatch.setattr(ms, "build_mind_zip", _forbid)
    monkeypatch.setattr(ms, "seal_mind", _forbid)

    calls: list[tuple[str, str, dict, bytes]] = []
    state = {"put_attempts": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": f"tok-{len(calls)}"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(404)
        if req.url.path == "/v1/sync/mind" and req.method == "POST":
            calls.append((req.method, req.url.path, dict(req.headers), req.content))
            # Force fallback to PUT
            return httpx.Response(404)
        if req.url.path == "/v1/sync/mind" and req.method == "PUT":
            state["put_attempts"] += 1
            calls.append((req.method, req.url.path, dict(req.headers), req.content))
            if state["put_attempts"] == 1:
                # Force 401 token refresh + full body replay
                return httpx.Response(401)
            return httpx.Response(200, json={"stored": True, "has_previous": False})
        return httpx.Response(500)

    orig_client = httpx.Client

    class _MockClient(orig_client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    monkeypatch.setattr(httpx, "Client", _MockClient)

    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)
    out = client.push(mind_dir)

    assert out["stored"] is True
    assert len(calls) == 3  # POST(404) -> PUT(401) -> PUT(200)
    # Every attempt must carry the exact same non-empty body, SHA-256, and Content-Length
    bodies = [c[3] for c in calls]
    assert bodies[0] == bodies[1] == bodies[2]
    expected_sha = hashlib.sha256(bodies[0]).hexdigest()
    assert out["sealed_bytes"] == len(bodies[0])
    for _method, _path, hdrs, body in calls:
        assert hdrs.get("x-mind-sha256") == expected_sha
        assert int(hdrs.get("content-length", "0")) == len(body)

    # Uploaded ciphertext unseals cleanly to a valid mind zip
    plain_zip = ms.unseal_mind(AEDK, bodies[0])
    with zipfile.ZipFile(io.BytesIO(plain_zip)) as zf:
        assert "config/SOUL.md" in zf.namelist()
        assert "MANIFEST.json" in zf.namelist()


def test_push_cleans_up_temp_files_on_http_error(tmp_path: Path, monkeypatch):
    mind_dir = _make_mind(tmp_path / "mind", payload_size=8 * 1024)
    scratch = tmp_path / "scratch_tmp"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))
    monkeypatch.setattr("tempfile.tempdir", str(scratch))

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "tok"})
        if req.url.path == "/v1/sync/mind/meta":
            return httpx.Response(404)
        return httpx.Response(500, text="boom")

    orig_client = httpx.Client

    class _MockClient(orig_client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    monkeypatch.setattr(httpx, "Client", _MockClient)

    client = ms.MindSyncClient(broker_url="https://hq.example.test", aedk=AEDK)
    with pytest.raises(RuntimeError, match="push HTTP 500"):
        client.push(mind_dir)

    assert list(scratch.iterdir()) == []
