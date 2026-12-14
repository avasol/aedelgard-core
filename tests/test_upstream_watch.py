"""The harness watches upstream mempalace for the maintainer (harness/upstream_watch.py).

Divergence is detected and offered with options; offline keeps the last answer;
a machine that has not opted in shows nothing and asks PyPI nothing; nothing
reaches the model or rides a mind archive; it never upgrades.
"""
import json
from pathlib import Path

import pytest
from flask import Flask

from harness import mind_sync, upstream_watch as uw
from tower.upstream_routes import register_upstream

ROOT = Path(__file__).resolve().parents[1]


def _found(v="3.12.0"):
    return lambda: {"latest": v, "released": "2026-11-09T00:00:00Z",
                    "notes_url": f"https://pypi.org/project/mempalace/{v}/"}


def _offline():
    raise OSError("network unreachable")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_UPSTREAM_WATCH", raising=False)
    monkeypatch.setattr(uw, "installed_version", lambda: "3.8.0")
    (tmp_path / uw.STATE_FILE).write_text(json.dumps({"enabled": True}), encoding="utf-8")
    return tmp_path


def _log(root):
    return [json.loads(l) for l in (root / uw.LOG_FILE).read_text(encoding="utf-8").splitlines()]


def test_divergence_is_shown_with_options(root):
    uw.check(root, fetch=_found("3.12.0"), now=1000)
    s = uw.status(root, now=1000)
    assert s["show"] and s["divergent"] and s["newer"]
    assert (s["installed"], s["latest"]) == ("3.8.0", "3.12.0")
    o = s["options"]
    assert o["release_notes"].endswith("/3.12.0/")
    assert "--version 3.12.0" in o["upgrade_test"]
    assert o["upgrade"]["supported"] is False and "Not yet supported" in o["upgrade"]["why"]
    assert _log(root)[-1]["event"] == "checked"


def test_same_version_shows_nothing(root):
    uw.check(root, fetch=_found("3.8.0"), now=1000)
    assert uw.status(root, now=1000)["show"] is False


def test_fresh_answer_is_not_refetched(root):
    uw.check(root, fetch=_found("3.12.0"), now=1000)
    uw.check(root, fetch=lambda: pytest.fail("fetched while fresh"), now=1000 + uw.CHECK_EVERY - 1)


def test_offline_keeps_last_known_and_logs(root):
    uw.check(root, fetch=_found("3.12.0"), now=1000)
    uw.check(root, fetch=_offline, now=1000 + uw.CHECK_EVERY + 1)
    s = uw.status(root, now=1000 + uw.CHECK_EVERY + 1)
    assert s["offline"] and s["latest"] == "3.12.0" and s["show"]
    assert _log(root)[-1]["event"] == "check_failed"


def test_offline_with_nothing_known_shows_nothing(root):
    uw.check(root, fetch=_offline, now=1000)
    s = uw.status(root, now=1000)
    assert s["offline"] and s["latest"] is None and s["show"] is False


def test_snooze_and_ignore_are_per_version_and_logged(root):
    uw.check(root, fetch=_found("3.12.0"), now=1000)
    uw.decide(root, "snooze", "3.12.0", now=1000)
    assert uw.status(root, now=1001)["show"] is False
    assert uw.status(root, now=1000 + uw.SNOOZE_FOR + 1)["show"] is True
    uw.decide(root, "ignore", "3.12.0", now=1000)
    assert uw.status(root, now=1000 + uw.SNOOZE_FOR + 1)["show"] is False
    uw.check(root, fetch=_found("3.13.0"), now=1000 + uw.CHECK_EVERY + 1)
    assert uw.status(root, now=1000 + uw.CHECK_EVERY + 1)["show"] is True  # a new release asks again
    assert [e["action"] for e in _log(root) if e["event"] == "decision"] == ["snooze", "ignore"]
    with pytest.raises(ValueError):
        uw.decide(root, "upgrade", "3.12.0")   # there is no auto-upgrade action


def test_not_opted_in_shows_nothing_and_never_asks_pypi(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_UPSTREAM_WATCH", raising=False)
    monkeypatch.setattr(uw, "fetch_pypi", lambda: pytest.fail("asked PyPI"))
    app = Flask(__name__)
    register_upstream(app, tmp_path, start_thread=False)
    c = app.test_client()
    assert c.get("/api/upstream/mempalace").get_json() == {"enabled": False, "show": False}
    assert c.post("/api/upstream/mempalace/check").status_code == 404
    assert c.post("/api/upstream/mempalace/decision",
                  json={"action": "ignore", "version": "3.12.0"}).status_code == 404
    assert not (tmp_path / uw.LOG_FILE).exists()


def test_routes_for_the_opted_in_maintainer(root, monkeypatch):
    monkeypatch.setattr(uw, "fetch_pypi", _found("3.12.0"))
    app = Flask(__name__)
    register_upstream(app, root, start_thread=False)
    c = app.test_client()
    assert c.get("/api/upstream/mempalace").get_json()["show"] is True
    r = c.post("/api/upstream/mempalace/decision", json={"action": "ignore", "version": "3.12.0"})
    assert r.status_code == 200 and r.get_json()["show"] is False
    assert c.post("/api/upstream/mempalace/decision", json={"action": "ignore"}).status_code == 400


def test_env_var_opts_in(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_UPSTREAM_WATCH", "1")
    assert uw.enabled(tmp_path)
    monkeypatch.setenv("AEDELGARD_UPSTREAM_WATCH", "false")
    assert not uw.enabled(tmp_path)


def test_state_never_rides_a_mind_archive(root):
    uw.check(root, fetch=_found("3.12.0"), now=1000)
    (root / "config").mkdir()
    (root / "config" / "SOUL.md").write_text("# soul\n", encoding="utf-8")
    import io, zipfile
    names = zipfile.ZipFile(io.BytesIO(mind_sync.build_mind_zip(root))).namelist()
    assert not any("upstream_watch" in n for n in names)


def test_nothing_reaches_the_model():
    """Harness UI only: no tool, prompt or agent module imports the watch."""
    for path in (ROOT / "harness").glob("*.py"):
        if path.name == "upstream_watch.py":
            continue
        assert "upstream_watch" not in path.read_text(encoding="utf-8"), path.name


def test_notice_script_writes_text_only():
    js = (ROOT / "tower" / "static" / "signal-upstream.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "/api/upstream/mempalace" in js


def test_upgrade_test_verdict():
    from importlib import util
    spec = util.spec_from_file_location("mut", ROOT / "scripts" / "mempalace_upgrade_test.py")
    m = util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.verdict({"drawers": 10, "hits": 3}, {"drawers": 12, "hits": 3})[0] is True
    assert m.verdict({"drawers": 10, "hits": 3}, {"drawers": 9, "hits": 3})[0] is False
    assert m.verdict({"drawers": 10, "hits": 3}, {"drawers": 10, "hits": 0})[0] is False
    assert m.verdict({"drawers": 10}, {"error": "boom"})[0] is False


@pytest.mark.parametrize("latest, supported", [("3.8.1", True), ("3.9.0", False), ("3.8.0", False)])
def test_upgrade_offered_only_for_a_patch_of_the_running_minor(root, latest, supported):
    uw.check(root, fetch=_found(latest), now=1000)
    assert uw.status(root, now=1000)["options"]["upgrade"]["supported"] is supported
