"""docs/SPEC_convoy3.md S3 — the native window opens target=_blank links in the system browser."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_native_window_opens_external_links_in_browser():
    src = (ROOT / "packaging/common/body_launch.py").read_text(encoding="utf-8")
    assert '_settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True' in src
    assert src.index("OPEN_EXTERNAL_LINKS_IN_BROWSER") < src.index("webview.create_window(")
