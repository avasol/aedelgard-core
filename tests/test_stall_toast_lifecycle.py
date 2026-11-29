"""Acceptance tests for the stall toast lifecycle and liberal STALL_S bound.

Covers three defects:
1. ``harness/stream_watch.py``: ``STALL_S`` must be liberal (>= 1800 s / 30 min)
   because slow reasoning turns and long runs already have live weave, thinking,
   tool-step, and 15 s heartbeat indicators.
2. ``tower/app.py``: ``api_chat_events`` must forward ``tool_in_progress``
   (derived from ``rec.get("tool")``) to ``_liveness(...)`` so an active tool
   never trips the stall verdict.
3. ``tower/templates/chat.html``:
   - ``finish()`` (on its first line) must drop both ``'stall'`` and ``'quiet'``
     so the sticky stall toast never leaks into subsequent turns.
   - Real activity (non-heartbeat, non-stall SSE events) on both the send path
     and ``watchDiscoveredStream`` must clear ``'stall'`` and ``'quiet'`` while
     keeping ``ev.type!=='heartbeat'`` intact for ``lastEvt``.
   - The per-turn ``waitT`` weave interval must guard ``currentTurn !== turnId``
     and be cleared explicitly on ``done``, ``error``, and ``stream_ended``.
"""

from __future__ import annotations

import re
from pathlib import Path

from harness import stream_watch

ROOT = Path(__file__).resolve().parent.parent
APP_PY = ROOT / "tower" / "app.py"
CHAT_HTML = ROOT / "tower" / "templates" / "chat.html"


def test_stall_threshold_is_liberal_30_minutes():
    assert stream_watch.STALL_S >= 1800.0, (
        f"STALL_S={stream_watch.STALL_S} is too tight; expected >= 1800.0 (30 min)"
    )
    assert stream_watch.verdict(
        running=True, quiet_s=1799.0, tool_in_progress=False
    ) == "live"
    assert stream_watch.verdict(
        running=True, quiet_s=stream_watch.STALL_S, tool_in_progress=False
    ) == "stalled"
    assert stream_watch.verdict(
        running=True, quiet_s=stream_watch.STALL_S + 600.0, tool_in_progress=True
    ) == "live"


def test_tower_app_passes_tool_in_progress_to_liveness():
    src = APP_PY.read_text(encoding="utf-8")
    m = re.search(r"def api_chat_events\(\):.*?(?=\n    @app\.route|\Z)", src, re.S)
    assert m, "api_chat_events not found in tower/app.py"
    body = m.group(0)
    assert re.search(
        r"_liveness\(\s*turn_id\s*,\s*quiet\s*,\s*tool_in_progress\s*=\s*bool\(rec\.get\(['\"]tool['\"]\)\)\s*\)",
        body,
    ), (
        "api_chat_events must pass tool_in_progress=bool(rec.get('tool')) "
        "to _liveness(turn_id, quiet, ...)"
    )


def test_chat_html_finish_clears_stall_and_quiet_bubbles():
    html = CHAT_HTML.read_text(encoding="utf-8")
    finish_line = html.split("function finish()", 1)[1].split("\n", 1)[0]
    for bubble_id in ("'weave'", "'act'", "'mirror'", "'stall'", "'quiet'"):
        assert f"dropBubble({bubble_id})" in finish_line, (
            f"finish() first line must clear {bubble_id}"
        )


def test_chat_html_activity_clears_stall_on_both_stream_paths():
    html = CHAT_HTML.read_text(encoding="utf-8")

    # 1) watchDiscoveredStream path
    disc = html.split("function watchDiscoveredStream(", 1)[1].split(
        "es.onerror=function()", 1
    )[0]
    assert re.search(
        r"ev\.type\s*!==\s*['\"]heartbeat['\"].*?ev\.type\s*!==\s*['\"]stall['\"].*?dropBubble\(['\"]stall['\"]\)",
        disc,
        re.S,
    ), "watchDiscoveredStream must drop 'stall' on non-heartbeat, non-stall events"

    # 2) send path
    send_part = html.split("var waitT=setInterval(", 1)[1].split(
        "if(ev.type==='response_status')", 1
    )[0]
    assert "ev.type!=='heartbeat'" in send_part or "ev.type !== 'heartbeat'" in send_part
    assert re.search(
        r"ev\.type\s*!==\s*['\"]stall['\"].*?dropBubble\(['\"]stall['\"]\)",
        send_part,
        re.S,
    ), "send path must drop 'stall' on non-heartbeat, non-stall events"


def test_chat_html_weave_interval_scoped_to_turn_and_cleared_on_terminal_events():
    html = CHAT_HTML.read_text(encoding="utf-8")
    wait_block = html.split("var waitT=setInterval(", 1)[1].split("},1000);", 1)[0]
    assert re.search(
        r"currentTurn\s*!==\s*turnId", wait_block
    ), "waitT interval must bail out if currentTurn !== turnId"

    send_handler = html.split("var waitT=setInterval(", 1)[1].split(
        "es.onerror=", 1
    )[0]
    for branch in ("stream_ended", "done", "error"):
        marker = f"else if(ev.type==='{branch}')"
        assert marker in send_handler, f"missing {branch} branch"
        after = send_handler.split(marker, 1)[1].split("else if(ev.type===", 1)[0]
        assert "clearInterval(waitT)" in after, (
            f"{branch} branch in send path must call clearInterval(waitT)"
        )
