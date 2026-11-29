"""EDGE E4 — skins as extensions + the Lodge's Edge pane (SPEC_edge.md §5.3, §7).
Planner-written, protected.

The body carries a verbatim copy of the open widget (tower/edge_widget/, from
avasol/xeneon-edge-companion, named in SOURCE) and builds the owner's widget
package itself, offline. Two skins ship inside the body (aedelgard, the
default, and galadriel). More skins arrive as extensions of kind "skin": data
only, validated by the same rules the widget's build.py enforces, approved like
any other extension. The Lodge lists the skins, remembers the owner's choice,
mints the token, and hands out the package. No package ever carries the token.
"""
import io
import json
import os
import zipfile
from pathlib import Path

import pytest

from harness import extensions as ex

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "tower" / "edge_widget"
TOK = "k" * 43
XSITE = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _skin_ext(root, name="dusk", skin_id="dusk", palette=None, manifest_over=None, extra=None):
    d = root / "extensions" / name
    (d / "skin").mkdir(parents=True, exist_ok=True)
    (d / "skin" / "icon.png").write_bytes(PNG)
    (d / "skin" / "skin.json").write_text(json.dumps({
        "schema": 1, "id": skin_id, "name": "Dusk", "version": "1.0.0",
        "palette": palette or {"pri": "#aa8866", "pri-rgb": "170,136,102"},
        "images": {"icon": "icon.png"}, "strings": {"name": "DUSK"},
    }), encoding="utf-8")
    man = {"name": name, "version": "1.0.0", "title": "Dusk", "description": "a skin",
           "kind": "skin", "contributes": {"skin": "skin"}}
    if manifest_over:
        man.update(manifest_over)
    (d / "extension.json").write_text(json.dumps(man), encoding="utf-8")
    for rel, data in (extra or {}).items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return d


def _state(root, name):
    return {e["name"]: e for e in ex.discover(root)}[name]


# ── the vendored widget ─────────────────────────────────────────────

def test_the_widget_is_vendored_with_its_source():
    for rel in ("build.py", "index.html", "manifest.json", "translation.json", "LICENSE",
                "skins/aedelgard/skin.json", "skins/galadriel/skin.json"):
        assert (VENDOR / rel).is_file(), rel
    src = (VENDOR / "SOURCE").read_text().split()
    assert src[0] == "avasol/xeneon-edge-companion" and len(src[1]) == 40


def test_vendored_copy_is_verbatim():
    """Run with XEC_REPO=<checkout of xeneon-edge-companion> to check byte parity."""
    repo = os.environ.get("XEC_REPO")
    if not repo:
        pytest.skip("XEC_REPO not set")
    import subprocess
    commit = (VENDOR / "SOURCE").read_text().split()[1]
    for f in VENDOR.rglob("*"):
        if f.is_file() and f.name != "SOURCE":
            rel = f.relative_to(VENDOR).as_posix()
            theirs = subprocess.run(["git", "-C", repo, "show", f"{commit}:{rel}"],
                                    capture_output=True, check=True).stdout
            assert f.read_bytes() == theirs, rel


# ── the skin extension kind ─────────────────────────────────────────

def test_a_skin_extension_is_recognised_and_waits_for_approval(tmp_path):
    _skin_ext(tmp_path)
    rec = _state(tmp_path, "dusk")
    assert rec["kind"] == "skin" and rec["error"] in (None, "")
    assert rec["state"] == "awaiting_approval" and rec["prompt_tokens"] == 0
    ex.approve(tmp_path, "dusk")
    assert _state(tmp_path, "dusk")["state"] == "enabled"


def test_a_bad_skin_fails_with_the_field_named(tmp_path):
    _skin_ext(tmp_path, palette={"pri": "red;}body{x:url(y)"})
    rec = _state(tmp_path, "dusk")
    assert rec["state"] == "failed" and "palette.pri" in rec["error"]


@pytest.mark.parametrize("over,extra", [
    ({"contributes": {"skin": "skin", "layers": [{"file": "l.md"}]}}, {"l.md": "x"}),
    ({"contributes": {"skin": "skin", "tools": ["t"]}}, None),
    ({"contributes": {"skin": "skin", "routes": ["r"]}}, None),
    ({"contributes": {"skin": "skin", "hooks": ["h"]}}, None),
    ({"contributes": {"skin": "skin", "mcp": {"command": "x"}}}, None),
    ({"contributes": {"skin": "skin", "channel": {"server": "s.py"}}}, None),
    ({"keyring_slots": [{"slot": "x"}]}, None),
    ({"contributes": {"skin": "../elsewhere"}}, None),
    ({"contributes": {}}, None),
    (None, {"extension.py": "print(1)"}),
    (None, {"skin/evil.svg": "<svg onload=alert(1)/>"}),
])
def test_a_skin_carries_only_its_skin(tmp_path, over, extra):
    _skin_ext(tmp_path, manifest_over=over, extra=extra)
    assert _state(tmp_path, "dusk")["state"] == "failed"


def test_a_skin_hash_change_needs_approval_again(tmp_path):
    d = _skin_ext(tmp_path)
    ex.approve(tmp_path, "dusk")
    (d / "skin" / "skin.json").write_text(
        (d / "skin" / "skin.json").read_text().replace("#aa8866", "#bb8866"), encoding="utf-8")
    assert _state(tmp_path, "dusk")["state"] == "awaiting_approval"


# ── the Lodge's Edge pane ───────────────────────────────────────────

@pytest.fixture()
def make(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))

    def _make(token=TOK):
        from tower.app import create_tower
        app = create_tower(agent=None, scheduler=None)
        app.edge.saver = lambda tok: None
        app.edge.data_root = tmp_path
        if token:
            app.edge.set_token(token)
        return app
    return _make


def _ids(state):
    return [s["id"] for s in state["skins"]]


def test_lodge_lists_the_shipped_skins_with_aedelgard_chosen(make):
    st = make().test_client().get("/api/lodge/edge").get_json()
    assert _ids(st)[:2] == ["builtin:aedelgard", "builtin:galadriel"]
    assert st["skin"] == "builtin:aedelgard"
    a = st["skins"][0]
    assert a["name"] == "Aedelgard" and a["version"] and a["source"] == "builtin"


def test_only_enabled_valid_skin_extensions_are_listed(make, tmp_path):
    _skin_ext(tmp_path)
    _skin_ext(tmp_path, name="broken", skin_id="broken", palette={"pri": "url(x)"})
    c = make().test_client()
    assert "ext:dusk" not in _ids(c.get("/api/lodge/edge").get_json())
    ex.approve(tmp_path, "dusk")
    ids = _ids(c.get("/api/lodge/edge").get_json())
    assert "ext:dusk" in ids and "ext:broken" not in ids


def test_choosing_a_skin_is_remembered_and_told_to_the_widget(make):
    app = make()
    c = app.test_client()
    r = c.post("/api/lodge/edge/skin", json={"skin": "builtin:galadriel"})
    assert r.status_code == 200
    assert c.get("/api/lodge/edge").get_json()["skin"] == "builtin:galadriel"
    hello = c.get("/api/edge/hello", headers={"X-Edge-Token": TOK}).get_json()
    assert hello["skin"] == "galadriel"
    c2 = make().test_client()                          # a new Tower, same data root
    assert c2.get("/api/lodge/edge").get_json()["skin"] == "builtin:galadriel"


@pytest.mark.parametrize("bad", ["builtin:nope", "ext:dusk", "", None, "../x", 5])
def test_unknown_or_unapproved_skins_are_refused(make, tmp_path, bad):
    _skin_ext(tmp_path)                                # present but not approved
    r = make().test_client().post("/api/lodge/edge/skin", json={"skin": bad})
    assert r.status_code == 400


def test_skin_choice_refuses_cross_site(make):
    r = make().test_client().post("/api/lodge/edge/skin", json={"skin": "builtin:galadriel"},
                                  headers=XSITE)
    assert r.status_code == 403


def _zip(resp):
    return zipfile.ZipFile(io.BytesIO(resp.get_data()))


def test_get_the_widget_builds_the_chosen_skin_without_the_token(make):
    app = make()
    c = app.test_client()
    r = c.get("/api/lodge/edge/widget")
    assert r.status_code == 200
    assert "aedelgard_edge_v" in r.headers["Content-Disposition"]
    assert r.headers["Content-Disposition"].startswith("attachment")
    z = _zip(r)
    man = json.loads(z.read("manifest.json"))
    assert man["id"] == "com.aedelgard.edge.aedelgard"
    for n in z.namelist():
        assert TOK.encode() not in z.read(n), n
    c.post("/api/lodge/edge/skin", json={"skin": "builtin:galadriel"})
    z2 = _zip(c.get("/api/lodge/edge/widget"))
    assert json.loads(z2.read("manifest.json"))["id"] == "com.aedelgard.edge.galadriel"


def test_get_the_widget_for_a_named_skin_and_an_extension_skin(make, tmp_path):
    _skin_ext(tmp_path)
    ex.approve(tmp_path, "dusk")
    c = make().test_client()
    z = _zip(c.get("/api/lodge/edge/widget?skin=ext:dusk"))
    assert json.loads(z.read("manifest.json"))["id"] == "com.aedelgard.edge.dusk"
    assert c.get("/api/lodge/edge/widget?skin=builtin:nope").status_code == 404
    assert c.get("/api/lodge/edge/widget?skin=ext:missing").status_code == 404


def test_widget_build_writes_nothing_into_the_body(make, tmp_path):
    before = sorted(p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*"))
    make().test_client().get("/api/lodge/edge/widget")
    assert sorted(p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*")) == before


def test_without_a_data_root_the_shipped_skins_still_work(make):
    app = make()
    app.edge.data_root = None
    c = app.test_client()
    assert _ids(c.get("/api/lodge/edge").get_json())[:2] == ["builtin:aedelgard", "builtin:galadriel"]
    assert c.get("/api/lodge/edge/widget").status_code == 200


# ── the pane itself ─────────────────────────────────────────────────

def test_the_lodge_has_an_edge_pane_in_three_columns():
    html = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert 'data-tab="edge"' in html and 'data-pane="edge"' in html
    for col in ("New to this", "I use keys daily", "How and why it works"):
        assert col in html, col
    for route in ("/api/lodge/edge/widget/save", "/api/lodge/edge/token", "/api/lodge/edge/skin"):
        assert route in html, route


# The native window can't download files (pywebview without ALLOW_DOWNLOADS),
# so the Lodge asks the body to save the package into the owner's Downloads.

def test_save_the_widget_into_downloads(make, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Downloads").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    c = make().test_client()
    r = c.post("/api/lodge/edge/widget/save", json={"skin": "builtin:galadriel"})
    assert r.status_code == 200
    p = Path(r.get_json()["path"])
    assert p.parent == home / "Downloads" and p.name.startswith("galadriel_edge_v")
    assert json.loads(zipfile.ZipFile(p).read("manifest.json"))["id"] == "com.aedelgard.edge.galadriel"
    again = c.post("/api/lodge/edge/widget/save", json={"skin": "builtin:galadriel"})
    assert again.status_code == 200 and Path(again.get_json()["path"]) == p   # replaced, not piled up


def test_save_falls_back_to_home_and_refuses_bad_input(make, tmp_path, monkeypatch):
    home = tmp_path / "home2"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    c = make().test_client()
    r = c.post("/api/lodge/edge/widget/save", json={})
    assert r.status_code == 200 and Path(r.get_json()["path"]).parent == home
    assert c.post("/api/lodge/edge/widget/save", json={"skin": "builtin:nope"}).status_code == 404
    assert c.post("/api/lodge/edge/widget/save", json={"skin": "builtin:aedelgard"},
                  headers=XSITE).status_code == 403
