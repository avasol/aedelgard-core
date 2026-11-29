"""Acceptance tests for pinning uv (planner-written, protected)."""
import hashlib
import io
import tarfile
import zipfile

import pytest

from harness import toolshed

PINS = {
    "uv-x86_64-pc-windows-msvc.zip": "ea1397797a0ca15f63516dd0f49c2dde9776db9be5861cab152ebe8ad199894d",
    "uv-aarch64-apple-darwin.tar.gz": "5d714de09501a59393ceca78f4bc232a50478729640d251907160299b2a93ddd",
    "uv-x86_64-apple-darwin.tar.gz": "1b8a5b316883df2daf20fb9a446e5b230e01d947d57aba2694977c5ac5a7e98c",
    "uv-aarch64-unknown-linux-gnu.tar.gz": "6f66a14e8239871fb477f9746c941fedfa77e8fe28a8bc7c07e1dc7f53a66712",
    "uv-x86_64-unknown-linux-gnu.tar.gz": "b9980552309f09c15172b8be828555e375097f16deb459795ce7bfd200380f0b",
}


def test_version_is_pinned():
    assert toolshed.UV_VERSION == "0.12.22"


def test_every_asset_has_its_sha256():
    assert toolshed.UV_SHA256 == PINS


def test_url_names_the_version_never_latest():
    for system, machine in (("Windows", "AMD64"), ("Darwin", "arm64"), ("Linux", "x86_64")):
        url = toolshed._uv_url_for(system, machine)
        assert "/latest/" not in url
        assert url == ("https://github.com/astral-sh/uv/releases/download/0.12.22/"
                       + toolshed._uv_asset_for(system, machine))
    assert "/latest/" not in toolshed._UV_URL and "0.12.22" in toolshed._UV_URL


def _tar_with_uv(payload=b"#!uv"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        info = tarfile.TarInfo("uv-x86_64-unknown-linux-gnu/uv")
        info.size = len(payload)
        t.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


class _Resp:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data


def _patch(monkeypatch, tmp_path, data, asset="uv-x86_64-unknown-linux-gnu.tar.gz"):
    exe = tmp_path / "uv"
    monkeypatch.setattr(toolshed, "UV_EXE", exe)
    monkeypatch.setattr(toolshed, "_UV_ASSET", asset)
    monkeypatch.setattr(toolshed.urllib.request, "urlopen", lambda *a, **k: _Resp(data))
    return exe


def test_a_tampered_download_is_refused_and_nothing_is_written(monkeypatch, tmp_path):
    exe = _patch(monkeypatch, tmp_path, _tar_with_uv(b"evil"))
    with pytest.raises(RuntimeError) as e:
        toolshed.ensure_uv()
    assert "sha256" in str(e.value).lower()
    assert not exe.exists()


def test_a_matching_download_is_installed(monkeypatch, tmp_path):
    data = _tar_with_uv()
    asset = "uv-x86_64-unknown-linux-gnu.tar.gz"
    monkeypatch.setitem(toolshed.UV_SHA256, asset, hashlib.sha256(data).hexdigest())
    exe = _patch(monkeypatch, tmp_path, data, asset)
    toolshed.ensure_uv()
    assert exe.read_bytes() == b"#!uv"


def test_an_unknown_asset_is_refused(monkeypatch, tmp_path):
    exe = _patch(monkeypatch, tmp_path, _tar_with_uv(), "uv-riscv64-unknown-linux-gnu.tar.gz")
    with pytest.raises(RuntimeError):
        toolshed.ensure_uv()
    assert not exe.exists()
