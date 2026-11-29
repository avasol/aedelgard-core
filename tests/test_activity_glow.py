"""THE WATCHING LIGHTS (2026-10-23) — which mind is thinking, and a window
that tells the truth again after the machine slept.

Findings that earned this cut (palace: aedelgard-body-optimization-findings-
glow-threads-standby):
  A1  the only in-flight flag was the browser's `busy` var — blind to a
      SCHEDULED turn (morning/reflection/heartbeat/goodnight) that runs while
      no tab is watching. A glow driven off `busy` would sit DARK while the
      mind genuinely weaves.
  A2  brain state lived client-side, drone state on its own poll — two clocks.
  B1  thinking is ONE event loop; the drone is a SEPARATE process. Both can be
      true at once ("or both").
  C1  nothing refreshed the UI when the machine woke from standby: `busy`
      stays true, the history poll stays paused, no reconnect fires → a frozen
      window needing a manual reload.

The answer is one server-side signal, read by both pills, and a wake handler:

* GET /api/activity -> {"brain_busy", "drone_running", "drone_waiting"}.
  Derived from the harness's OWN live state — the agent's `_running_turns`
  (maintained for halt; every path funnels through Agent.respond) and the
  drone service's `_running`. One endpoint, one truth. No new state.
* The pill glows are CLASS TOGGLES on the existing pills — no new markup, no
  layout (the "bubbles never move layout" law).
* On visibilitychange -> visible (+ the online event): re-fetch activity, and
  if a turn the browser thought was live is actually dead, clear `busy`,
  re-run the live-stream reconnect, and reload history.

The endpoint must NOT spam logs: it is polled ~2.5s, so its 2xx must be
swallowed by the werkzeug poll filter (harness/stdio_guard.py), exactly like
/api/history and /api/usage already are. That is tested here by SUBSTANCE —
the filter is exercised, not merely asserted to mention the path.
"""
from __future__ import annotations

import importlib
import logging
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tower.app import create_tower  # noqa: E402

CHAT = ROOT / "tower" / "templates" / "chat.html"
H = CHAT.read_text(encoding="utf-8")
HC = H.replace(" ", "").replace("\n", "")   # whitespace-insensitive matcher


# ── the endpoint: one truth from the harness's own live state ──────────────

def _mock_agent(running_turns=()):
    # A MagicMock agent with just enough shape for create_tower(): the drone
    # configure() step reads agent.memory.memory_dir to resolve the data root,
    # and the activity route reads agent._running_turns (the harness's own
    # live set, maintained for halt). A plain SimpleNamespace is NOT enough —
    # it has no .memory, so create_tower's drone bootstrap raises and the
    # route under test never sees a configured service.
    a = MagicMock()
    a._running_turns = set(running_turns)
    root = Path(tempfile.mkdtemp(prefix="ae-activity-"))
    (root / "config").mkdir(exist_ok=True)
    (root / "memory").mkdir(exist_ok=True)
    a.memory.config_dir = str(root / "config")
    a.memory.memory_dir = str(root / "memory")
    return a


def test_activity_endpoint_shape_and_truth():
    """Both flags, always present, honest booleans/ints — never a 500 even
    with no agent and no drone configured."""
    # (a) nothing running, no agent at all → honest idle, no crash
    r = create_tower(agent=None, scheduler=None).test_client().get("/api/activity")
    assert r.status_code == 200
    d = r.get_json()
    assert {"brain_busy", "drone_running", "drone_waiting", "next_action"} <= set(d)  # N3c
    assert d["brain_busy"] is False
    assert isinstance(d["drone_running"], int) and isinstance(d["drone_waiting"], int)

    # (b) an agent mid-turn is reported busy — the signal busy-var never had
    r = create_tower(agent=_mock_agent({"abc123"}),
                     scheduler=None).test_client().get("/api/activity")
    assert r.get_json()["brain_busy"] is True

    # (c) idle agent → idle brain
    r = create_tower(agent=_mock_agent(set()),
                     scheduler=None).test_client().get("/api/activity")
    assert r.get_json()["brain_busy"] is False


def test_activity_reports_drone_running(monkeypatch):
    """The drone half comes from drone_service.state() — a real concurrent
    process, so it can be true independently of the brain (the "or both" case)."""
    from harness import drone_service
    monkeypatch.setattr(drone_service, "activity_snapshot",
                        lambda: {"selected": None, "running": 2, "waiting": 1,
                                 "qualified": False, "keyed": False})
    d = create_tower(agent=_mock_agent(set()),
                     scheduler=None).test_client().get("/api/activity").get_json()
    assert d["brain_busy"] is False
    assert d["drone_running"] == 2 and d["drone_waiting"] == 1


def test_activity_reads_the_harness_live_set_not_a_shadow():
    """The endpoint must be a view of `Agent._running_turns`, the set halt
    already relies on — not a parallel counter that can drift from it."""
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    i = src.find("def api_activity")
    assert i != -1, "no /api/activity handler"
    body = src[i:i + 1400]
    assert "_running_turns" in body, (
        "activity must derive brain_busy from the agent's own _running_turns")
    assert "drone_service" in body and "activity_snapshot" in body, (
        "activity must read the drone's live state from drone_service.state()")


# ── no log spam: exercised by substance, not asserted by mention ───────────

def test_activity_2xx_is_filtered_from_logs():
    """A NEW poller must not re-spam body.log — the whitelist that failed in
    v0.21.2. The werkzeug filter drops every successful access line; prove it
    for /api/activity specifically by running a real LogRecord through it."""
    sg = importlib.import_module("harness.stdio_guard")
    filt = sg._WerkzeugPollFilter()
    rec = logging.LogRecord(
        "werkzeug", logging.INFO, __file__, 1,
        '127.0.0.1 - - [23/Oct/2026 09:00:00] "GET /api/activity HTTP/1.1" 200 -',
        None, None)
    assert filt.filter(rec) is False, (
        "GET /api/activity 200 must be filtered out of body.log")
    # An ERROR on the same path is signal and must survive the filter.
    err = logging.LogRecord(
        "werkzeug", logging.INFO, __file__, 1,
        '127.0.0.1 - - [23/Oct/2026 09:00:00] "GET /api/activity HTTP/1.1" 500 -',
        None, None)
    assert filt.filter(err) is True, "a 5xx on /api/activity must still log"


# ── frontend contract: class-toggle glow, one signal, wake handler ─────────

def test_pills_glow_by_class_toggle_only():
    """The glow is a class on the EXISTING pills — no new layout nodes, the
    cadence reused from hbpulse. Both brain and drone can glow at once."""
    assert ".glowing{" in H or ".glowing {" in H, "no .glowing rule"
    assert "@keyframes aeGlow" in H or "@keyframes aeglow" in H, "no glow keyframes"
    # reused onto both existing pills by their stable ids
    assert "brainPill" in H and "dronePill" in H
    assert "classList.toggle('glowing'" in HC or 'classList.toggle("glowing"' in HC, (
        "glow must be applied by toggling a class, never by inserting markup")


def test_reduced_motion_disables_the_glow():
    """Accessibility: prefers-reduced-motion must still the pulse (a held
    colour, not an animation)."""
    assert "prefers-reduced-motion" in H
    i = H.find("prefers-reduced-motion")
    near = H[i:i + 600]
    assert "glowing" in near, (
        "the reduced-motion block must neutralise the .glowing animation")


def test_one_activity_poll_drives_both_pills():
    """One fetch, both pills — not two clocks (finding A2)."""
    assert "/api/activity" in HC
    assert "loadActivity" in H
    i = HC.find("loadActivity")
    assert i != -1, "expected a loadActivity() that paints both pills"
    poll = HC[i:i + 700]
    assert "glowing" in poll
    # a steady poll exists, minding the cadence named in the spec
    assert "setInterval(loadActivity" in HC


def test_wake_handler_refreshes_status():
    """FINDING C1: returning from standby must re-sync. On becoming visible the
    page must consult /api/chat/active and, if its turn is not alive, clear
    busy + reload history — else the window stays frozen."""
    j = H.find("function refreshAfterWake")
    assert j != -1, "expected a refreshAfterWake() helper"
    block = H[j:j + 1500]
    assert "/api/chat/active" in block, (
        "wake refresh must check whether the stream is still alive")
    assert "loadHistory" in block, "wake refresh must reload history"
    assert "busy=false" in block.replace(" ", ""), (
        "wake refresh must clear the stale busy flag")
    # ...and it must actually be wired to the wake event.
    k = H.find("visibilitychange")
    assert k != -1, "no visibilitychange handler"
    assert "refreshAfterWake" in H[k:k + 400], (
        "the visibilitychange handler must call refreshAfterWake")


def test_wake_handler_also_fires_on_reconnect():
    """A laptop that slept also lost its network; the browser fires `online`
    on return. The same refresh must run then."""
    assert "addEventListener('online'" in H or 'addEventListener("online"' in H, (
        "expected an online listener that runs the wake refresh")
