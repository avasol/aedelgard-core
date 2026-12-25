"""docs/SPEC_status_board.md — /status: mode, drone, rhythms up top; zero prompts."""
import sys
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import status_board as sb  # noqa: E402

CET = ZoneInfo("Europe/Stockholm")


# ── mode ───────────────────────────────────────────────────────────────────

def test_mode_defaults_to_desktop_and_reads_the_flag():
    assert sb.body_mode({}) == "desktop"
    assert sb.body_mode({"AEDELGARD_MODE": " Server "}) == "server"
    assert sb.mode_line({}) == "**Mode:** `desktop`"
    assert sb.mode_line({"AEDELGARD_MODE": "server"}) == "**Mode:** `server`"


def test_unknown_mode_is_named_not_obeyed():
    line = sb.mode_line({"AEDELGARD_MODE": "turbo"})
    assert line.startswith("**Mode:** `desktop`") and "unknown AEDELGARD_MODE `turbo` ignored" in line


# ── topic ──────────────────────────────────────────────────────────────────

def test_topic_takes_the_system_tag_or_a_short_head():
    assert sb.topic("[SYSTEM:WAKE:MIND_1_27_93] You restarted...") == "MIND_1_27_93"
    assert sb.topic("[SYSTEM:HEARTBEAT:HERALD-WIRE] Shepherd drone job") == "HERALD-WIRE"
    assert sb.topic("watch the backfill") == "watch the backfill"
    assert sb.topic("x" * 50) == "x" * 40 + "…"
    assert sb.topic(None) is None and sb.topic("   ") is None


# ── drone ──────────────────────────────────────────────────────────────────

def _st(**kw):
    base = {"selected": {"source": "nebius", "model": "deepseek-ai/DeepSeek-V4.1-Flash"},
            "qualified": True, "keyed": True, "health": "ok",
            "sandbox": {"available": True}, "running": 1, "waiting": 0}
    base.update(kw)
    return base


def test_drone_line_ready():
    line = sb.drone_line(_st())
    assert line.startswith("**🛠 Drone:** `deepseek-ai/DeepSeek-V4.1-Flash` · nebius")
    assert "✅ keyed" in line and "✅ qualified" in line and line.endswith("running 1 · waiting 0")
    assert "⚠" not in line


def test_drone_line_names_every_wound():
    line = sb.drone_line(_st(keyed=False, qualified=False, health="retired",
                             sandbox={"available": False}))
    for w in ("⚠ no key", "⚠ not qualified — `/drone setup`", "⚠ retired by Aedelsten",
              "⚠ sandbox unavailable"):
        assert w in line
    assert line.index("no key") < line.index("not qualified") < line.index("retired") < line.index("sandbox")


def test_drone_line_nothing_selected():
    assert sb.drone_line(_st(selected=None)) == "**🛠 Drone:** none selected — choose one with `/drone`"


# ── rhythms ────────────────────────────────────────────────────────────────

def _sched(**kw):
    base = {"heartbeat_enabled": False, "heartbeat_interval": 20, "heartbeat_started_at": None,
            "pending_wake": None, "pending_wake_topic": None, "heartbeat_topic": None}
    base.update(kw)
    return base


def test_rhythms_quiet():
    now = datetime(2026, 10, 14, 19, 34, tzinfo=CET)          # a Wednesday
    lines = sb.rhythm_lines(_sched(), now, time(8, 0))
    assert lines[0] == "**⏰ Wake:** none armed"
    assert lines[1] == "**💓 Heartbeat:** off"
    assert lines[2] == "**🌅 Next routine:** `goodnight` at 21:00 (in 1h 26m)"


def test_rhythms_armed_wake_and_heartbeat_next_tick():
    now = datetime(2026, 10, 14, 19, 34, tzinfo=CET)
    started = datetime(2026, 10, 14, 19, 0, tzinfo=CET).timestamp()
    lines = sb.rhythm_lines(_sched(pending_wake="armed", pending_wake_topic="MIND_1_27_93",
                                   heartbeat_enabled=True, heartbeat_started_at=started,
                                   heartbeat_topic="HERALD-WIRE"), now, time(8, 0))
    assert lines[0] == "**⏰ Wake:** armed — `MIND_1_27_93`"
    assert lines[1] == "**💓 Heartbeat:** on · every 20m · next 19:40 · `HERALD-WIRE`"


def test_heartbeat_next_is_strictly_after_now():
    now = datetime(2026, 10, 14, 19, 40, tzinfo=CET)
    started = datetime(2026, 10, 14, 19, 0, tzinfo=CET).timestamp()
    line = sb.rhythm_lines(_sched(heartbeat_enabled=True, heartbeat_started_at=started), now, time(8, 0))[1]
    assert line == "**💓 Heartbeat:** on · every 20m · next 20:00"


def test_heartbeat_without_a_start_time_omits_next():
    now = datetime(2026, 10, 14, 19, 40, tzinfo=CET)
    line = sb.rhythm_lines(_sched(heartbeat_enabled=True), now, time(8, 0))[1]
    assert line == "**💓 Heartbeat:** on · every 20m"


def test_armed_wake_without_topic():
    now = datetime(2026, 10, 14, 9, 0, tzinfo=CET)
    assert sb.rhythm_lines(_sched(pending_wake="armed"), now, time(8, 0))[0] == "**⏰ Wake:** armed"


def test_next_routine_skips_the_weekend_morning():
    fri_night = datetime(2026, 10, 16, 22, 0, tzinfo=CET)     # Friday after goodnight
    line = sb.rhythm_lines(_sched(), fri_night, time(8, 0))[2]
    assert line == "**🌅 Next routine:** `goodnight` at 21:00 (in 23h 00m)"
    tue_dawn = datetime(2026, 10, 13, 7, 30, tzinfo=CET)
    assert sb.rhythm_lines(_sched(), tue_dawn, time(8, 0))[2] == "**🌅 Next routine:** `morning` at 08:00 (in 0h 30m)"


def test_next_routine_respects_routine_switches():
    wed_eve = datetime(2026, 10, 14, 19, 34, tzinfo=CET)
    no_goodnight = _sched(routines={"morning": True, "goodnight": False})
    assert sb.rhythm_lines(no_goodnight, wed_eve, time(8, 0))[2] == (
        "**🌅 Next routine:** `morning` at 08:00 (in 12h 26m)"
    )

    fri_aft = datetime(2026, 10, 16, 16, 30, tzinfo=CET)       # Friday after morning
    assert sb.rhythm_lines(no_goodnight, fri_aft, time(8, 0))[2] == (
        "**🌅 Next routine:** `morning` at 08:00 (in 63h 30m)"
    )

    tue_dawn = datetime(2026, 10, 13, 7, 30, tzinfo=CET)
    no_morning = _sched(routines={"morning": False, "goodnight": True})
    assert sb.rhythm_lines(no_morning, tue_dawn, time(8, 0))[2] == (
        "**🌅 Next routine:** `goodnight` at 21:00 (in 13h 30m)"
    )

    both_off = _sched(routines={"morning": False, "goodnight": False})
    assert sb.rhythm_lines(both_off, wed_eve, time(8, 0))[2] == "**🌅 Next routine:** off"


def test_api_status_honours_real_scheduler_routine_switch(tmp_path, monkeypatch):
    from harness import drone_service, routine_switches as rs, scheduler as sch
    from tower.app import create_tower

    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    s = sch.Scheduler(agent=MagicMock(), config_dir=str(tmp_path / "config"),
                      memory_dir=str(tmp_path / "memory"))
    a = MagicMock()
    a.model = "claude-opus-5-5"
    a.provider = SimpleNamespace(name="anthropic", _last_used=None, _rungs=[], _active=0)
    a.last_usage, a.usage_totals = {}, {}
    monkeypatch.setattr(drone_service, "state", lambda: _st(selected=None))
    app = create_tower(agent=a, scheduler=s)
    app.config["TESTING"] = True
    c = app.test_client()

    rs.save(tmp_path, "goodnight", False)
    rep_no_gn = c.get("/api/status").get_json()["report"]
    assert "**🌅 Next routine:** `goodnight`" not in rep_no_gn
    assert "**🌅 Next routine:** `morning`" in rep_no_gn

    rs.save(tmp_path, "goodnight", True)
    rs.save(tmp_path, "morning", False)
    rep_no_am = c.get("/api/status").get_json()["report"]
    assert "**🌅 Next routine:** `morning`" not in rep_no_am
    assert "**🌅 Next routine:** `goodnight`" in rep_no_am

    rs.save(tmp_path, "goodnight", False)
    rep_both_off = c.get("/api/status").get_json()["report"]
    assert "**🌅 Next routine:** off" in rep_both_off


# ── supporting changes ─────────────────────────────────────────────────────

def test_scheduler_status_carries_topics(tmp_path, monkeypatch):
    from harness import scheduler as sch
    s = sch.Scheduler.__new__(sch.Scheduler)
    s.heartbeat_enabled, s.heartbeat_interval, s.heartbeat_started_at = True, 20, 0.0
    s.heartbeat_prompt = "[SYSTEM:HEARTBEAT:HERALD-WIRE] shepherd"
    s.pending_wake = "[SYSTEM:WAKE:MIND_1_27_93] You restarted"
    st = s.get_status()
    assert st["pending_wake"] == "armed"
    assert st["pending_wake_topic"] == "MIND_1_27_93" and st["heartbeat_topic"] == "HERALD-WIRE"


def test_drone_state_says_keyed_never_the_key(tmp_path):
    from harness import drone_service as ds
    from harness import drone_setup
    for key, want in (("SECRET", True), ("", False)):
        data = tmp_path / f"d{want}"; data.mkdir()
        ds.configure(data, lambda s, k=key: {"key": k, "base_url": None}, platform="linux",
                     home=str(tmp_path / "h"),
                     sandbox_override={"available": True, "kind": "bwrap", "reason": "", "remedy": ""})
        try:
            assert ds.state()["keyed"] is False                      # nothing selected yet
            drone_setup.QualificationStore(data / "drone_state.json").select("openai", "m1")
            st = ds.state()
            assert st["keyed"] is want and "SECRET" not in repr(st)
        finally:
            ds.configure(None, lambda s: None)


# ── the board itself ───────────────────────────────────────────────────────

def _client(monkeypatch, sched_status, drone_state, approvals=0, mode=None):
    from tower.app import create_tower
    from harness import drone_service, ui_approval
    a = MagicMock()
    a.model = "claude-opus-5-5"
    a.provider = SimpleNamespace(name="anthropic", _last_used=None, _rungs=[], _active=0)
    a.last_usage, a.usage_totals = {}, {}
    sched = MagicMock()
    sched.get_status.return_value = sched_status
    sched._loop = None
    app = create_tower(agent=a, scheduler=sched)
    app.config["TESTING"] = True
    monkeypatch.setattr(drone_service, "state", lambda: drone_state)
    monkeypatch.setattr(ui_approval, "pending_count", lambda: approvals)
    if mode is None:
        monkeypatch.delenv("AEDELGARD_MODE", raising=False)
    else:
        monkeypatch.setenv("AEDELGARD_MODE", mode)
    return app.test_client()


def test_board_order_mode_brain_drone_rhythms(monkeypatch):
    c = _client(monkeypatch, _sched(pending_wake="armed", pending_wake_topic="MIND_X"), _st(), mode="server")
    rep = c.get("/api/status").get_json()["report"]
    i = [rep.index(s) for s in ("— status", "**Mode:** `server`", "**Brain:**", "**🛠 Drone:**",
                                "**⏰ Wake:** armed — `MIND_X`", "**💓 Heartbeat:**", "**🌅 Next routine:**")]
    assert i == sorted(i), rep
    assert "**Rhythms:**" not in rep
    assert "Approvals waiting" not in rep


def test_board_shows_approvals_only_when_waiting(monkeypatch):
    c = _client(monkeypatch, _sched(), _st(selected=None), approvals=2)
    rep = c.get("/api/status").get_json()["report"]
    assert "**🛡 Approvals waiting:** 2" in rep and "**Mode:** `desktop`" in rep
    assert rep.index("**🌅 Next routine:**") < rep.index("Approvals waiting")


def test_board_survives_a_broken_drone(monkeypatch):
    c = _client(monkeypatch, _sched(), _st())
    from harness import drone_service

    def boom():
        raise RuntimeError("kaput")
    monkeypatch.setattr(drone_service, "state", boom)
    rep = c.get("/api/status").get_json()["report"]
    assert "**Mode:**" in rep and "**⏰ Wake:**" in rep and "**🛠 Drone:**" not in rep
