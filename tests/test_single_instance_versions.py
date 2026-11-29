"""The single-instance guard never silently surfaces an OLDER body (2026-10-02).

Field Mac: a v0.26.7 process survived a reinstall and kept serving 8080;
the new app "surfaced" it, so a fresh install with a fresh key ran old code.
"""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packaging" / "common"))
import body_launch as bl  # noqa: E402

NEW = {"shell": "0.26.8", "mind": "1.27.29-mind"}


@pytest.mark.parametrize("running,older", [
    ({}, True),                                            # pre-guard body: says nothing
    ({"shell": "", "mind": ""}, True),
    ({"shell": "0.26.7", "mind": "1.27.29-mind"}, True),    # older shell
    ({"shell": "0.26.8", "mind": "1.27.28-mind"}, True),    # same shell, older mind
    ({"shell": "0.26.8", "mind": "1.27.29-mind"}, False),   # same
    ({"shell": "0.26.9", "mind": "1.27.1-mind"}, False),    # newer shell wins over mind
    ({"shell": "0.26.8", "mind": "1.27.30-mind"}, False),   # newer mind
])
def test_running_is_older(running, older):
    assert bl._running_is_older(running, NEW) is older


def test_unknown_self_never_claims_to_be_newer():
    assert bl._running_is_older({}, {"shell": "", "mind": ""}) is False


def test_version_key_parses_both_schemes():
    assert bl._version_key("1.27.28-mind") == (1, 27, 28)
    assert bl._version_key("v0.26.8") == (0, 26, 8)
    assert bl._version_key("1.27.10") > bl._version_key("1.27.9")   # numeric, not lexical
    assert bl._version_key("garbage") is None


def test_healthz_names_its_versions(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "mind").mkdir()
    (tmp_path / "mind" / ".version").write_text("1.27.29-mind\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.26.8")
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    j = app.test_client().get("/healthz").get_json()
    assert j["service"] == "aedelgard-body" and j["status"] == "ok"
    assert j["shell"] == "0.26.8" and j["mind"] == "1.27.29-mind"


def test_header_shows_shell_beside_mind():
    # 2026-10-02: an old DMG reinstalled was invisible behind "v1.27.28-mind".
    from flask import render_template
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    with app.test_request_context("/chat"):
        html = render_template("chat.html", body_version="1.27.29-mind", shell_version="0.26.7")
        bare = render_template("chat.html", body_version="1.27.29-mind", shell_version="")
    assert "v1.27.29-mind \u00b7 shell 0.26.7" in html
    assert "shell " not in bare.split('class="ae-ver"', 1)[1].split("</span>", 1)[0]
    src = (REPO / "tower" / "app.py").read_text(encoding="utf-8")
    assert 'shell_version=os.environ.get("AEDELGARD_BODY_VERSION", "")' in src


def test_retire_waits_for_the_port(monkeypatch):
    calls = []
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=0: calls.append(req.full_url) or _Resp())
    states = iter([True, True, False])
    monkeypatch.setattr(bl, "_port_in_use", lambda p: next(states))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert bl._retire_older_body(8080, wait_s=5) is True
    assert calls == ["http://127.0.0.1:8080/api/quit"]


def test_retire_gives_up_and_says_so(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("refused")))
    monkeypatch.setattr(bl, "_port_in_use", lambda p: True)
    t = iter(range(0, 1000))
    monkeypatch.setattr("time.time", lambda: next(t))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert bl._retire_older_body(8080, wait_s=3) is False


def test_guard_is_wired_before_the_harness_starts():
    src = (REPO / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")
    guard = src.index("_running_is_older(running, mine)")
    assert src.index("_retire_older_body(port)") > guard
    assert guard < src.index("import main as harness_main")


class _Resp:
    def read(self, *a):
        return b'{"status":"stopping"}'


def test_healthz_names_the_mind_it_RUNS_not_the_one_on_disk(tmp_path, monkeypatch):
    """2026-10-10 field report (Windows, Shell 0.27.0): a second launch's Shell
    swapped Mind 1.27.56 onto disk under a body still running older code; /healthz
    read .version from disk, claimed 1.27.56, the single-instance guard saw 'not
    older' and surfaced it: new templates (a Media button), old routes (/media 404).
    The version a body names is the one it loaded at start."""
    (tmp_path / "config").mkdir()
    (tmp_path / "mind").mkdir()
    vf = tmp_path / "mind" / ".version"
    vf.write_text("1.27.54-mind\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.27.0")
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    vf.write_text("1.27.56-mind\n", encoding="utf-8")      # a Shell swapped the Mind on disk
    c = app.test_client()
    assert c.get("/healthz").get_json()["mind"] == "1.27.54-mind"
    import body_launch as bl
    assert bl._running_is_older({"shell": "0.27.0", "mind": "1.27.54-mind"},
                                {"shell": "0.27.0", "mind": "1.27.56-mind"}) is True
