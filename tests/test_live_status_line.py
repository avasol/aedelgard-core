"""UI-1 · THE LIVE STATUS LINE (docs/SPEC_live_status_line.md)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEMPLATE = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


class _Loop:
    def __init__(self, running=True):
        self._r = running

    def is_running(self):
        return self._r


class _Sched:
    def __init__(self, loop):
        self._loop = loop


def _check(**kw):
    from harness import readiness
    # A healthy disk unless a test says otherwise: the real runner's disk
    # (85% used on a CI runner) must not decide memory/dreams/tools tests.
    from collections import namedtuple
    usage = namedtuple("usage", "total used free")(100 * 1024 ** 3, 10 * 1024 ** 3, 90 * 1024 ** 3)
    args = dict(palace_path=None, palace_off=False, scheduler=None, tool_defs=[],
                disk_usage=lambda _root: usage)
    args.update(kw)
    return readiness.check(**args)


# ── harness/readiness.py ────────────────────────────────────────────────

def test_all_ready(tmp_path):
    r = _check(palace_path=str(tmp_path), scheduler=_Sched(_Loop()), tool_defs=[{}] * 42)
    assert r["ready"] is True
    assert [c["name"] for c in r["checks"]] == ["memory", "scheduler", "tools", "disk"]
    assert all(c["ok"] for c in r["checks"])
    assert r["summary"] == "memory, scheduler, tools and disk ready"
    tools = r["checks"][2]
    assert tools["detail"] == "42 tools"


def test_missing_palace_names_itself(tmp_path):
    r = _check(palace_path=str(tmp_path / "nope"), scheduler=_Sched(_Loop()), tool_defs=[{}])
    assert r["ready"] is False
    assert r["checks"][0] == {"name": "memory", "ok": False, "detail": "palace missing"}
    assert r["summary"] == "not ready: memory (palace missing)"


def test_palace_off_by_choice(tmp_path):
    r = _check(palace_path=str(tmp_path), palace_off=True, scheduler=_Sched(_Loop()), tool_defs=[{}])
    assert r["checks"][0]["detail"] == "off by choice"
    assert r["summary"] == "not ready: memory (off by choice)"


def test_no_scheduler_and_stopped_loop():
    for sched in (None, _Sched(None), _Sched(_Loop(False))):
        r = _check(palace_path=str(ROOT), scheduler=sched, tool_defs=[{}])
        d = r["checks"][1]
        assert d["ok"] is False and d["detail"] == "rhythms not running"


def test_no_tools_and_multiple_failures():
    r = _check(palace_path=None, scheduler=None, tool_defs=[])
    assert r["ready"] is False
    assert r["checks"][2]["detail"] == "no tools"
    assert r["summary"].startswith("not ready: memory (")
    assert "scheduler (rhythms not running)" in r["summary"]
    assert r["summary"].endswith("tools (no tools)")


def test_check_never_raises():
    class Boom:
        @property
        def _loop(self):
            raise RuntimeError("x")

    class BadDefs:
        def __len__(self):
            raise RuntimeError("y")

    r = _check(palace_path=12345, scheduler=Boom(), tool_defs=BadDefs())
    assert r["ready"] is False
    assert r["checks"][1]["detail"] == "check failed"
    assert r["checks"][2]["detail"] == "check failed"


# ── GET /api/readiness ─────────────────────────────────────────────────

def test_api_readiness(tmp_path, monkeypatch):
    from tower.app import create_tower
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path))

    class Bare:
        model = "m"

    app = create_tower(agent=Bare(), scheduler=None)
    app.config["TESTING"] = True
    resp = app.test_client().get("/api/readiness")
    assert resp.status_code == 200
    d = resp.get_json()
    assert set(d) >= {"ready", "checks", "summary"}
    names = [c["name"] for c in d["checks"]]
    assert names == ["memory", "scheduler", "tools", "disk"]
    assert d["checks"][1]["ok"] is False  # no scheduler in this tower
    assert d["ready"] is False


# ── the window ─────────────────────────────────────────────────────────

def _line():
    i = TEMPLATE.index('id="statusLine"')
    start = TEMPLATE.rindex("<div", 0, i)
    end = TEMPLATE.index("</div>", i)
    return TEMPLATE[start:end]


def test_status_line_markup():
    line = _line()
    assert 'class="ephemeral"' in line
    assert 'role="status"' in line
    for el in ("slDot", "slOnline", "slHost", "slReady", "slWhose"):
        assert f'id="{el}"' in line, el
    assert re.search(r'<button[^>]*id="slMore"[^>]*aria-label="Open the status report"', line)


def test_static_claim_is_gone_but_privacy_sentence_kept_as_title():
    assert "\u26a1 served by your own body at 127.0.0.1" not in TEMPLATE
    line = _line()
    host = re.search(r'<[^>]*id="slHost"[^>]*>', line).group(0)
    assert "title=" in host and "nothing leaves this machine" in host


def test_host_comes_from_location():
    assert re.search(r"slHost[^;]*\n?[^;]*location\.host", TEMPLATE) or \
        re.search(r"getElementById\('slHost'\)[\s\S]{0,120}location\.host", TEMPLATE)


def test_readiness_is_polled_slowly():
    assert "function loadReadiness" in TEMPLATE
    assert "/api/readiness" in TEMPLATE
    m = re.search(r"setInterval\(\s*loadReadiness\s*,\s*(\d+)\s*\)", TEMPLATE)
    assert m and int(m.group(1)) >= 15000
    body = TEMPLATE.split("function loadReadiness", 1)[1][:1200]
    assert "slReady" in body and "not-ready" in body


def test_whose_move_reaches_the_line():
    body = TEMPLATE.split("function applyWhoseMove", 1)[1].split("function loadActivity", 1)[0]
    assert "slWhose" in body


def test_online_and_offline():
    body = TEMPLATE.split("function loadActivity", 1)[1][:1500]
    assert "Online" in body and "Offline" in body
    assert "'online'" in body and "'offline'" in body


def test_more_button_opens_status_report():
    assert re.search(r"slMore[\s\S]{0,200}showStatus", TEMPLATE)


def test_line_never_wraps():
    m = re.search(r"#statusLine\s*\{([^}]*)\}", TEMPLATE)
    assert m, "#statusLine CSS rule missing"
    css = m.group(1).replace(" ", "")
    for rule in ("white-space:nowrap", "overflow:hidden", "text-overflow:ellipsis"):
        assert rule in css, rule
