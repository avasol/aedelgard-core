"""The chat page discovers its signal scripts (docs/SPEC_signal_convoy.md section 0)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def test_signal_scripts_are_discovered_bar_first(tmp_path, monkeypatch):
    from flask import render_template_string
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    for name in ("signal-zeta.js", "signal-bar.js", "signal-alpha.js", "palace-3d.js", "signals.js"):
        (tmp_path / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(app, "static_folder", str(tmp_path))
    with app.test_request_context("/"):
        got = render_template_string("{{ signal_scripts|join(',') }}")
    assert got == "signal-bar.js,signal-alpha.js,signal-zeta.js"


def test_the_chat_page_loads_them_on_one_line_and_defaults_to_the_bar():
    from jinja2 import Template
    src = (ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")
    line = next(l for l in src.splitlines() if "signal_scripts" in l)
    assert Template(line).render() == '<script src="/static/signal-bar.js"></script>'
    assert Template(line).render(signal_scripts=["signal-bar.js", "signal-x.js"]) == (
        '<script src="/static/signal-bar.js"></script><script src="/static/signal-x.js"></script>')
    assert len(src.splitlines()) <= 4550            # the ceiling this seam exists to respect
