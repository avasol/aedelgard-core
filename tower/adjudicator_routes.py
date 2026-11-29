"""THE ADJUDICATOR'S ROUTES (harness/adjudicator_view.py) — Security Adjudicator under the cog.

    GET  /api/adjudicator[?light=1]   mode, provider, today's decisions in plain
                                      words, the recent trail, calibration
    POST /api/adjudicator/mode        {"mode": "shadow"|"enforce"|"delegate"}

The switch answers this machine's browser only: loopback, and an Origin header
naming this host (a browser always sends one on a POST; the origin gate lets a
request without one through). A shell's network call to it is floored by the
gate (harness/safety.py), so the mind cannot switch itself. ``tower/app.py`` is
at its line ceiling, so these live here and ``register_next_ui`` registers them.
"""
from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlparse

from flask import jsonify, request

from harness import adjudicator_view as av

log = logging.getLogger("aedelgard")
_LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


def register_adjudicator(app, agent, data_root_path) -> None:
    def data_root() -> Path:
        mem = getattr(getattr(agent, "memory", None), "memory_dir", None)
        if isinstance(mem, (str, Path)):
            return Path(mem).resolve().parent
        return Path(data_root_path)

    def here() -> bool:
        return (request.remote_addr or "") in _LOOPBACK

    def from_this_browser() -> bool:
        origin = request.headers.get("Origin") or ""
        host = urlparse(origin).hostname or ""
        return here() and host in ("localhost", "127.0.0.1", "::1", (request.host or "").split(":")[0])

    @app.route("/api/adjudicator", methods=["GET"])
    def api_adjudicator():
        st = av.state(data_root(), light=request.args.get("light") == "1")
        return jsonify({**st, "switch_allowed": here()})

    @app.route("/api/adjudicator/mode", methods=["POST"])
    def api_adjudicator_mode():
        if not from_this_browser():
            return jsonify({"error": "The mode is switched from this machine's browser only."}), 403
        mode = (request.get_json(silent=True) or {}).get("mode", "")
        try:
            changed = av.set_mode(data_root(), str(mode), by="the person, via Tower > Security Adjudicator")
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except OSError as e:
            return jsonify({"error": f"Could not write the adjudicator's settings: {e}"}), 500
        log.warning("Security Adjudicator mode changed by the person in the Tower: %s -> %s",
                    changed["from"], changed["mode"])
        return jsonify(changed)
