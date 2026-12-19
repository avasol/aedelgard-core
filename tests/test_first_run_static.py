"""THE FIRST-RUN QUESTIONS, read as source (tower/static/signal-welcome.js).

What the script may and may not do, checked without a browser: it writes only
through routes that already exist, it paints only in the livery tokens, it puts
what the body reports on the page as text, and it offers the Aedelgard key once,
with a plain "Not now".
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
JS = (ROOT / "tower" / "static" / "signal-welcome.js").read_text(encoding="utf-8")

# Every route the script may call. The settings keep the routes they already had;
# /api/first-run only remembers that the questions were shown.
ALLOWED = {
    "/api/first-run",
    "/api/soul/gallery", "/api/soul/choose", "/api/soul/waiver",
    "/api/scheduler/rhythms",
    "/api/next-ui/livery",
    "/api/backup/preferences",
}


def test_it_is_a_signal_script_with_a_mount_function():
    assert "window.AeWelcomeMount = mount" in JS
    assert JS.lstrip().startswith("/*") and '"use strict"' in JS


def test_it_calls_only_the_routes_that_already_hold_these_settings():
    called = set(re.findall(r"[\"'](/api/[^\"'?]+)", JS))
    assert called and called <= ALLOWED, called - ALLOWED


def test_it_stays_offline_and_in_the_livery():
    assert not re.search(r"https?://", JS)                      # nothing fetched, nothing linked out
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", JS)            # colours come from the livery tokens
    assert "var(--bg)" in JS and "var(--amber)" in JS


def test_what_the_body_reports_is_written_as_text():
    assert "innerHTML" not in JS and "insertAdjacentHTML" not in JS and "document.write" not in JS


def test_the_aedelgard_key_is_offered_once_and_can_be_declined():
    assert JS.count("An Aedelgard key is a separate paid service") == 1
    assert '"Not now"' in JS
    assert "Local use does not need it" in JS
    assert "only time you will be asked" in JS
    assert "setInterval" not in JS                              # nothing comes back later


def test_every_step_can_be_skipped():
    assert '"Skip setup"' in JS and '"Skip"' in JS


def test_the_routes_are_registered_outside_app_py():
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/api/first-run" in rules
    assert "/api/first-run" not in (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert "register_first_run" in (ROOT / "tower" / "next_ui.py").read_text(encoding="utf-8")
