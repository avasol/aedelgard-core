"""THE HERALDS & THE WITNESSED DAWN (v0.21.9).

Two wounds, two guards:

1. THE HERALDS — transient activity ("the brain is weaving… 12s", tool
   intents, the Mirror) used to render INTO the keybar status span, whose
   changing width shoved the buttons beside it — sometimes onto a new row
   (the jostle v0.21.8's flexible slot did not fully cure). Now everything
   transient floats as fixed-position, pointer-events:none bubbles that can
   never touch layout, and the status span holds only fixed-width states.

2. THE WITNESSED DAWN — the MSIX StartupTask heal (v0.21.1) whispered its
   verdict only into a log. A body that stayed dark at logon could not say
   why. Now the heal persists autostart_state.json on EVERY path (success,
   no-op, refusal, crash) and config/BODY.md testifies it at every boot.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


# ── the heralds: markers present, jostle sources gone ────────────────────

def test_bubble_machinery_exists():
    for marker in ('id="bubbles"', "function bubble(", "function dropBubble(",
                   "class=\"bubbles\""):
        assert marker in TPL, f"missing: {marker}"


def test_weaving_timer_no_longer_writes_the_status_span():
    # The growing "the brain is weaving… 12s" text was THE jostle. It must
    # now be a sticky bubble (ttl:0), never a setStatus call.
    assert "setStatus('the brain is weaving" not in TPL
    assert "bubble('the brain is weaving" in TPL
    assert "{id:'weave',ttl:0}" in TPL


def test_tool_intents_and_mirror_are_heralds_not_status():
    assert "setStatus(intentOf(" not in TPL
    assert "bubble(intentOf(" in TPL
    assert "setStatus('looking into the Mirror" not in TPL
    assert "bubble('looking into the Mirror" in TPL


def test_status_span_keeps_only_fixed_width_states():
    # The permitted survivors are TERMINAL states only. Since v0.21.11 (THE
    # QUENCHED LAMP) the turn-long 'weaving…' pin is gone too — the keybar
    # never changes during a turn; the heralds carry all live activity.
    import re
    calls = set(re.findall(r"setStatus\('([^']*)'", TPL))
    allowed = {"local \\u00b7 private", "error", "re-signing\\u2026"}
    assert calls <= allowed, f"unexpected status strings: {calls - allowed}"


def test_bubbles_overlay_cannot_touch_layout_or_clicks():
    assert "position:fixed" in TPL.split(".bubbles{", 1)[1].split("}")[0]
    assert "pointer-events:none" in TPL.split(".bubbles{", 1)[1].split("}")[0]


def test_finish_clears_every_transient_herald():
    finish = TPL.split("function finish()", 1)[1].split("\n", 1)[0]
    for b in ("'weave'", "'act'", "'mirror'"):
        assert f"dropBubble({b})" in finish


# ── the witnessed dawn: the heal leaves a verdict on every path ──────────

def test_heal_failure_still_writes_a_verdict(tmp_path, monkeypatch):
    # On this Linux box the winrt import fails — the exact silent path that
    # left the test machine dark. The verdict file must appear anyway.
    # Every OS's data-dir variable points into tmp_path - redirecting only
    # XDG_DATA_HOME let this test overwrite the REAL %APPDATA% verdict on
    # Windows (2026-10-01).
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    sys.path.insert(0, str(ROOT / "packaging" / "common"))
    import body_launch
    monkeypatch.setattr(body_launch.Path, "home", classmethod(lambda cls: tmp_path))
    body_launch._heal_msix_startup_task()
    vp = body_launch.user_data_dir() / "autostart_state.json"
    assert tmp_path in vp.parents, f"verdict escaped the sandbox: {vp}"
    assert vp.exists(), "heal crash left no verdict — the dawn is unwitnessed"
    v = json.loads(vp.read_text())
    assert v["error"], "failure path must record the reason"
    assert v["mechanism"] == "msix-startup-task"


def test_testimony_speaks_the_sovereign_refusal(tmp_path):
    from harness import testimony
    cfg = tmp_path / "config"
    cfg.mkdir()
    (tmp_path / "autostart_state.json").write_text(json.dumps({
        "checked_at": "2026-07-17 18:00",
        "state_before": "DISABLED_BY_USER",
        "state_after": "DISABLED_BY_USER",
        "error": None,
    }))
    md = testimony.compose(config_dir=cfg)
    assert "## The Dawn (auto-start at logon)" in md
    assert "DISABLED_BY_USER" in md
    assert "sovereign" in md  # we name whose hand holds that toggle


def test_testimony_celebrates_a_healed_dawn(tmp_path):
    from harness import testimony
    cfg = tmp_path / "config"
    cfg.mkdir()
    (tmp_path / "autostart_state.json").write_text(json.dumps({
        "checked_at": "2026-07-17 18:00",
        "state_before": "DISABLED",
        "state_after": "ENABLED",
        "error": None,
    }))
    md = testimony.compose(config_dir=cfg)
    assert "ENABLED" in md and "rises with your logon" in md
    assert "healed from a sticky Disabled" in md


def test_testimony_honest_when_no_verdict_exists(tmp_path):
    from harness import testimony
    cfg = tmp_path / "config"
    cfg.mkdir()
    md = testimony.compose(config_dir=cfg)
    assert "## The Dawn (auto-start at logon)" in md
    # On non-Windows the honest line is "summoned by hand"; on Windows it
    # would be "no verdict recorded yet". This box is Linux.
    assert ("summoned by hand" in md) or ("no verdict recorded yet" in md)


def test_heal_error_verdict_renders_the_fallback_path(tmp_path):
    from harness import testimony
    cfg = tmp_path / "config"
    cfg.mkdir()
    (tmp_path / "autostart_state.json").write_text(json.dumps({
        "checked_at": "2026-07-17 18:00",
        "state_before": None, "state_after": None,
        "error": "No module named 'winrt'",
    }))
    md = testimony.compose(config_dir=cfg)
    assert "heal could not run" in md
    assert "Settings > Apps > Startup" in md
