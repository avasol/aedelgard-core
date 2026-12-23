"""Verify Tower ships the three canonical built-in Edge skins: aedelgard, galadriel, t2."""
import json
import zipfile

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
    assert fname == "t2_edge_v1.4.14.icuewidget"
    with zipfile.ZipFile(__import__("io").BytesIO(raw)) as zf:
        man = json.loads(zf.read("manifest.json"))
        assert man["id"] == "com.aedelgard.edge.t2"
        assert man["version"] == "1.4.14"
        assert "resources/icon.png" in zf.namelist()
        assert "resources/portrait.png" in zf.namelist()
        assert b'"id": "t2"' in zf.read("index.html")
