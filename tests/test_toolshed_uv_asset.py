import pytest
from harness.toolshed import _uv_asset_for

@pytest.mark.parametrize("system,machine,asset", [
    ("Windows", "AMD64", "uv-x86_64-pc-windows-msvc.zip"),
    ("Darwin", "arm64", "uv-aarch64-apple-darwin.tar.gz"),
    ("Darwin", "x86_64", "uv-x86_64-apple-darwin.tar.gz"),
    ("Linux", "aarch64", "uv-aarch64-unknown-linux-gnu.tar.gz"),
    ("Linux", "x86_64", "uv-x86_64-unknown-linux-gnu.tar.gz"),
])
def test_uv_asset_for(system, machine, asset):
    assert _uv_asset_for(system, machine) == asset

def test_mac_never_gets_linux_binary():
    for m in ("arm64", "x86_64"):
        assert "linux" not in _uv_asset_for("Darwin", m)
