"""SPEC_drone_kit.md §5 — the consent card and /drone setup (planner-written).

Contract:
- ``harness.ui_approval.ask_consent(title, body, size_bytes, emit=None, hub=None) -> str`` (async):
  same pending registry / resolve() / timeout / fail-closed as ``ask_everywhere``; its
  ``pending()`` row and its ``approval_request`` event carry ``kind="consent"``, ``title``,
  ``body``, ``size_bytes``, ``tier="consent"`` and a one-line ``command``. Ordinary gates keep
  their rows exactly as today.
- ``drone_service.configure(..., ask_consent=None)``: a SYNC callable ``ask(card) -> outcome``.
- ``drone_service._runtime_check(data_root, ask=None) -> list[check]`` (``[]`` when this
  platform has no checked Python): the ``runtime`` check as today, then — only when the pins
  carry a kit for this key — a ``kit`` check and, after an install, a ``browser`` check.
  ``ask`` is called at most ONCE per run and only when the kit or the browsers are not current;
  no ``ask`` wired counts as ``failed``. Anything but ``allowed`` fetches NOTHING.
- ``qualify`` puts those checks first, in order; a kit refusal never changes ``ok``.
- ``commands._check_lines`` shows `` — <detail>`` after runtime/kit/browser checks.
- tower/app.py wires ``ask_consent=`` into ``drone_service.configure``.
"""
import asyncio
import json
from pathlib import Path

import pytest

from harness import drone_kit as dk
from harness import drone_service as ds
from harness import runtime as rt
from harness import ui_approval as ua
from harness import commands as cm

ROOT = Path(__file__).resolve().parent.parent
KEY = "linux-x86_64"


# ── ask_consent ────────────────────────────────────────────────────────────

def _run(coro):
    return asyncio.run(coro)


def test_consent_gate_registers_emits_and_resolves_allowed():
    events = []

    async def go():
        async def emit(**ev):
            events.append(ev)
        task = asyncio.ensure_future(ua.ask_consent("Download the drone kit (≈351 MB)?",
                                                    "what\n\nwhy", 351_000_000, emit=emit))
        for _ in range(100):
            await asyncio.sleep(0.01)
            if ua.pending():
                break
        rows = ua.pending()
        assert len(rows) == 1
        row = rows[0]
        assert row["kind"] == "consent" and row["tier"] == "consent"
        assert row["title"] == "Download the drone kit (≈351 MB)?"
        assert row["body"] == "what\n\nwhy" and row["size_bytes"] == 351_000_000
        assert row["command"] and "\n" not in row["command"]
        json.dumps(rows)
        assert ua.resolve(row["approval_id"], True) is True
        return await task

    assert _run(go()) == "allowed"
    req = [e for e in events if e.get("type") == "approval_request"][0]
    assert req["kind"] == "consent" and req["size_bytes"] == 351_000_000
    assert req["title"].startswith("Download the drone kit") and req["body"] == "what\n\nwhy"
    assert ua.pending() == []


def test_consent_gate_denied():
    async def go():
        task = asyncio.ensure_future(ua.ask_consent("t", "b", 1))
        for _ in range(100):
            await asyncio.sleep(0.01)
            if ua.pending():
                break
        ua.resolve(ua.pending()[0]["approval_id"], False)
        return await task
    assert _run(go()) == "denied"


def test_consent_gate_fails_closed_on_timeout(monkeypatch):
    monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "0.002")
    assert _run(ua.ask_consent("t", "b", 1)) == "timed_out"
    assert ua.pending() == []


def test_consent_gate_fails_closed_when_emit_raises():
    async def emit(**ev):
        raise RuntimeError("pipe broke")
    assert _run(ua.ask_consent("t", "b", 1, emit=emit)) == "failed"
    assert ua.pending() == []


def test_ordinary_gates_keep_their_rows():
    async def go():
        task = asyncio.ensure_future(ua.ask_everywhere("rm -rf /tmp/x", "red"))
        for _ in range(100):
            await asyncio.sleep(0.01)
            if ua.pending():
                break
        row = ua.pending()[0]
        ua.resolve(row["approval_id"], False)
        await task
        return row
    row = _run(go())
    assert set(row) == {
        "approval_id", "command", "tier", "remaining_seconds", "timeout_minutes", "delivered",
    }


# ── _runtime_check ─────────────────────────────────────────────────────────

PINS = {"kit": {KEY: [{"name": "playwright", "filename": "pw.whl", "url": "u", "sha256": "a" * 64,
                       "size": 5}]},
        "browsers": {KEY: [{"name": "chromium", "dir": "chromium-1208", "url": "b",
                            "sha256": "c" * 64, "size": 7}]}}


class World:
    """Spies on every network-touching call; nothing here may fetch unless consent was given."""

    def __init__(self, monkeypatch, *, installed=True, kit_current=False, browsers=False,
                 kit_unavailable=(), pins=PINS, install_error=None, probe="ok"):
        self.installs, self.browser_installs, self.probes, self.asked = [], [], [], []
        self.state = {"installed": installed, "supported": True, "current": installed,
                      "kit_current": kit_current, "kit": [], "kit_unavailable": list(kit_unavailable),
                      "exe": "/rt/python3" if installed else None}
        self._browsers = browsers
        monkeypatch.setattr(rt, "load_pins", lambda *a, **k: pins)
        monkeypatch.setattr(rt, "platform_key", lambda *a, **k: KEY)
        monkeypatch.setattr(rt, "status", lambda *a, **k: dict(self.state))

        def install(data_root, *a, **k):
            self.installs.append(k.get("with_kit", False))
            if install_error:
                raise rt.RuntimeRefusal(install_error)
            self.state.update(installed=True, current=True, exe="/rt/python3")
            if k.get("with_kit"):
                self.state["kit_current"] = True
            return dict(self.state)
        monkeypatch.setattr(rt, "install", install)
        monkeypatch.setattr(dk, "browsers_current", lambda *a, **k: self._browsers)

        def install_browsers(*a, **k):
            self.browser_installs.append(1)
            self._browsers = True
            return ["chromium-1208"]
        monkeypatch.setattr(dk, "install_browsers", install_browsers)

        def launch_probe(exe, bdir, *a, **k):
            self.probes.append(exe)
            return probe
        monkeypatch.setattr(dk, "launch_probe", launch_probe)

    def ask(self, outcome):
        def _ask(card):
            self.asked.append(card)
            return outcome
        return _ask


def _by_name(checks):
    return {c["name"]: c for c in checks}


def test_allowed_installs_the_kit_and_browsers_then_probes(tmp_path, monkeypatch):
    w = World(monkeypatch)
    checks = ds._runtime_check(tmp_path, ask=w.ask("allowed"))
    assert [c["name"] for c in checks] == ["runtime", "kit", "browser"]
    assert len(w.asked) == 1 and w.asked[0] == dk.card(PINS, KEY)
    assert w.installs == [True] and w.browser_installs == [1] and w.probes == ["/rt/python3"]
    c = _by_name(checks)
    assert c["kit"]["status"] == "ok" and c["browser"]["status"] == "ok"
    assert c["browser"]["detail"] == "ok"


@pytest.mark.parametrize("outcome", ["denied", "timed_out", "failed"])
def test_anything_but_allowed_fetches_nothing(tmp_path, monkeypatch, outcome):
    w = World(monkeypatch)
    checks = ds._runtime_check(tmp_path, ask=w.ask(outcome))
    assert len(w.asked) == 1
    assert w.installs == [] and w.browser_installs == [] and w.probes == []
    c = _by_name(checks)
    assert c["runtime"]["status"] == "ok"
    assert c["kit"] == {"name": "kit", "status": "warn", "detail": dk.DENIED}
    assert "browser" not in c


def test_no_ask_wired_counts_as_failed(tmp_path, monkeypatch):
    w = World(monkeypatch)
    c = _by_name(ds._runtime_check(tmp_path))
    assert c["kit"]["detail"] == dk.DENIED and w.installs == [] and w.browser_installs == []


def test_a_current_kit_is_not_asked_again_and_still_probed(tmp_path, monkeypatch):
    w = World(monkeypatch, kit_current=True, browsers=True)
    c = _by_name(ds._runtime_check(tmp_path, ask=w.ask("allowed")))
    assert w.asked == [] and w.installs == [] and w.browser_installs == []
    assert c["kit"]["status"] == "ok" and w.probes == ["/rt/python3"]


def test_browsers_missing_alone_still_asks_and_installs_only_browsers(tmp_path, monkeypatch):
    w = World(monkeypatch, kit_current=True, browsers=False)
    ds._runtime_check(tmp_path, ask=w.ask("allowed"))
    assert len(w.asked) == 1 and w.installs == [] and w.browser_installs == [1]


def test_a_missing_runtime_installs_core_first_then_asks_for_the_kit(tmp_path, monkeypatch):
    w = World(monkeypatch, installed=False)
    checks = ds._runtime_check(tmp_path, ask=w.ask("allowed"))
    assert w.installs == [False, True]
    assert [c["name"] for c in checks] == ["runtime", "kit", "browser"]


def test_a_core_refusal_does_not_ask_for_the_kit(tmp_path, monkeypatch):
    w = World(monkeypatch, installed=False, install_error="offline")
    checks = ds._runtime_check(tmp_path, ask=w.ask("allowed"))
    assert w.asked == [] and [c["name"] for c in checks] == ["runtime"]
    assert checks[0]["status"] == "warn" and "offline" in checks[0]["detail"]


def test_a_kit_refusal_after_consent_is_a_warn_and_no_browsers(tmp_path, monkeypatch):
    w = World(monkeypatch)
    def boom(*a, **k):
        raise rt.RuntimeRefusal("The drone kit package playwright did not match its checksum")
    monkeypatch.setattr(rt, "install", boom)
    c = _by_name(ds._runtime_check(tmp_path, ask=w.ask("allowed")))
    assert c["kit"]["status"] == "warn" and "did not match" in c["kit"]["detail"]
    assert w.browser_installs == [] and "browser" not in c


def test_a_browser_that_cannot_launch_is_a_named_warn(tmp_path, monkeypatch):
    w = World(monkeypatch, probe="cannot launch: missing system library libnss3.so")
    c = _by_name(ds._runtime_check(tmp_path, ask=w.ask("allowed")))
    assert c["browser"] == {"name": "browser", "status": "warn",
                            "detail": "cannot launch: missing system library libnss3.so"}


def test_unavailable_packages_are_named_in_the_kit_check(tmp_path, monkeypatch):
    w = World(monkeypatch, kit_current=True, browsers=True, kit_unavailable=["cryptography"])
    c = _by_name(ds._runtime_check(tmp_path, ask=w.ask("allowed")))
    assert c["kit"]["status"] == "ok" and "cryptography" in c["kit"]["detail"]


def test_pins_without_a_kit_for_this_key_add_no_kit_check(tmp_path, monkeypatch):
    w = World(monkeypatch, pins={"kit": {}, "browsers": {}})
    checks = ds._runtime_check(tmp_path, ask=w.ask("allowed"))
    assert [c["name"] for c in checks] == ["runtime"] and w.asked == []


def test_an_unsupported_platform_gives_no_checks(tmp_path, monkeypatch):
    w = World(monkeypatch)
    w.state["supported"] = False
    w.state["installed"] = False
    assert ds._runtime_check(tmp_path, ask=w.ask("allowed")) == []
    assert w.asked == [] and w.installs == []


def test_runtime_check_never_raises(tmp_path, monkeypatch):
    w = World(monkeypatch)
    def explode(card):
        raise RuntimeError("card broke")
    c = _by_name(ds._runtime_check(tmp_path, ask=explode))
    assert c["kit"]["detail"] == dk.DENIED and w.installs == []


# ── qualify + the /drone setup text ────────────────────────────────────────

def test_configure_accepts_ask_consent_and_qualify_uses_it(tmp_path, monkeypatch):
    from harness import drone_setup
    seen = []
    ds.configure(tmp_path, lambda s: None, auto_runtime=True, ask_consent=lambda card: "denied")
    drone_setup.QualificationStore(tmp_path / "drone_state.json").select("openai", "m1")
    monkeypatch.setattr(ds.drone_setup, "onboard",
                        lambda *a, **k: {"ok": True, "checks": [{"name": "tool_calls", "status": "ok"}]})
    try:
        def fake_check(data_root, ask=None):
            seen.append(ask)
            return [{"name": "runtime", "status": "ok", "detail": "checked Python ready"},
                    {"name": "kit", "status": "warn", "detail": dk.DENIED}]
        monkeypatch.setattr(ds, "_runtime_check", fake_check)
        report = ds.qualify(trial=False)
        assert seen and seen[0]({"title": "t"}) == "denied"
        assert [c["name"] for c in report["checks"]] == ["runtime", "kit", "tool_calls"]
        assert report["ok"] is True                 # a refused kit never blocks qualification
    finally:
        ds.configure(None, lambda s: None)


def test_check_lines_show_the_detail_for_runtime_kit_and_browser():
    report = {"checks": [
        {"name": "runtime", "status": "ok", "detail": "checked Python ready"},
        {"name": "kit", "status": "warn", "detail": dk.DENIED},
        {"name": "browser", "status": "warn", "detail": "cannot launch: missing system library libnss3.so"},
        {"name": "tool_calls", "status": "ok", "detail": "fine"},
    ]}
    lines = cm._check_lines(report)
    assert lines[0] == "✓ runtime — checked Python ready"
    assert lines[1] == f"✗ kit — {dk.DENIED}"
    assert lines[2] == "✗ browser — cannot launch: missing system library libnss3.so"
    assert lines[3] == "✓ tool_calls"


def test_the_tower_wires_the_consent_card_into_drone_setup():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    i = src.index("drone_service.configure(_data_root()")
    call = src[i:src.index(")", src.index("auto_runtime", i)) + 1]
    assert "ask_consent=" in call
    assert "ui_approval.ask_consent(" in src
