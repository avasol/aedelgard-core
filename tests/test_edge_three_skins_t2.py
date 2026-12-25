"""Verify Tower ships the three canonical built-in Edge skins: aedelgard, galadriel, t2."""
import json
import zipfile
from pathlib import Path

from harness import edge_skins


def test_builtin_skins_are_aedelgard_galadriel_and_t2():
    skins = edge_skins.builtin_skins()
    assert [s["id"] for s in skins] == [
        "builtin:aedelgard",
        "builtin:galadriel",
        "builtin:t2",
    ]


def test_build_t2_widget_package_from_body():
    entry = edge_skins.find(None, "builtin:t2")
    assert entry is not None
    fname, raw = edge_skins.build_widget(entry)
    ver = json.loads((Path(__file__).resolve().parents[1] / "tower" / "edge_widget" / "manifest.json").read_text(encoding="utf-8"))["version"]
    assert fname == f"t2_edge_v{ver}.icuewidget"
    with zipfile.ZipFile(__import__("io").BytesIO(raw)) as zf:
        man = json.loads(zf.read("manifest.json"))
        assert man["id"] == "com.aedelgard.edge.t2"
        assert man["version"] == ver
        assert "resources/icon.png" in zf.namelist()
        assert "resources/portrait.png" in zf.namelist()
        assert b'"id": "t2"' in zf.read("index.html")
