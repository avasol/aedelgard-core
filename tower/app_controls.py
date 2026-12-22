"""Controls: thinking, the compass and the scheduler.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import logging

from flask import Response, jsonify, request

log = logging.getLogger("aedelgard.tower")


def register_thinking(app, agent, *, _persist_env_key):
    """Thinking on or off, and its level."""
    @app.route("/api/thinking", methods=["GET", "POST"])
    def api_thinking():
        """THE THINKING BUBBLE (2026-09-28): let the mind watch itself think.

        GET  -> {"on": bool}
        POST {"on": bool} -> set the live thinking budget AND persist it.

        This is the WHOLE cut, not a display toggle: thinking is billed as
        output tokens on every step, so turning it off must actually stop the
        request, not merely hide it. We set agent.thinking_budget live (read
        per call) and write AGENT_THINKING_BUDGET to .env so it survives a
        restart. Budget value: THINKING_BUDGET_ON (default 2048)."""
        import os as _os
        try:
            budget_on = int(_os.environ.get("AGENT_THINKING_BUDGET_ON", "2048") or 2048)
        except ValueError:
            budget_on = 2048

        def _current():
            return bool(getattr(agent, "thinking_budget", 0))

        if request.method == "GET":
            return jsonify({"on": _current()})

        data = request.get_json(silent=True) or {}
        on = bool(data.get("on"))
        try:
            if on:
                budget = max(1024, min(budget_on, int(getattr(agent, "max_tokens", 8192)) - 1024))
            else:
                budget = 0
            agent.thinking_budget = budget
            try:
                _persist_env_key("AGENT_THINKING_BUDGET", str(budget))
            except OSError as e:
                log.warning("could not persist AGENT_THINKING_BUDGET: %s", e)
            return jsonify({"ok": True, "on": bool(budget), "budget": budget})
        except Exception as e:
            return jsonify({"ok": False, "error": f"could not set thinking: {e}"}), 500

    @app.route("/api/thinking/level", methods=["GET", "POST"])
    def api_thinking_level():
        """K1 — the thinking LEVEL (docs/SPEC_convoy7.md).

        GET  -> {"level", "budget", "levels", "source"}: the current level, its
        budget, the levels this brain's reasoning contract offers, and the
        contract's provenance. Never 500s: a failed contract lookup is unknown.
        POST {"level": L} -> set the budget live and persist AGENT_THINKING_BUDGET
        exactly as /api/thinking does.
        """
        from harness import reasoning_contract
        from harness import provider_table
        from harness import thinking_level as tl

        def _contract_and_dialect():
            modes = getattr(agent, "_thinking_modes", None)
            modes = modes if isinstance(modes, dict) else {}
            dialect = modes.get(getattr(agent, "model", None))
            if not isinstance(dialect, str):
                dialect = None
            try:
                provider = getattr(agent, "provider", None)
                name = getattr(provider, "name", None)
                contract = provider_table.reasoning_for(name, agent.model)
            except Exception as e:
                log.warning("reasoning contract lookup failed: %s", e)
                contract = reasoning_contract.normalize({})
            if not isinstance(contract, dict):
                contract = reasoning_contract.normalize({})
            return contract, dialect

        if request.method == "GET":
            contract, dialect = _contract_and_dialect()
            budget = int(getattr(agent, "thinking_budget", 0) or 0)
            if budget > 0 and dialect == "adaptive":
                level = "auto"
            else:
                level = tl.level_for(budget)
            try:
                levels = tl.offered(contract, getattr(agent, "max_tokens", 8192),
                                    dialect)
            except Exception:
                levels = tl.offered(reasoning_contract.normalize({}),
                                    getattr(agent, "max_tokens", 8192))
            source = contract.get("source")
            if not isinstance(source, str):
                source = "unknown"
            return jsonify({"level": level, "budget": budget,
                            "levels": levels, "source": source})

        data = request.get_json(silent=True) or {}
        level = data.get("level")
        if level not in tl.LEVELS + ("auto",):
            return jsonify({"ok": False,
                            "error": f"unknown thinking level: {level!r}"}), 400
        contract, dialect = _contract_and_dialect()
        try:
            levels = tl.offered(contract, getattr(agent, "max_tokens", 8192), dialect)
        except Exception:
            levels = tl.offered(reasoning_contract.normalize({}),
                                getattr(agent, "max_tokens", 8192))
        chosen = "medium" if level == "auto" else level
        try:
            budget = tl.budget_for(chosen, getattr(agent, "max_tokens", 8192))
            agent.thinking_budget = budget
            try:
                _persist_env_key("AGENT_THINKING_BUDGET", str(budget))
            except OSError as e:
                log.warning("could not persist AGENT_THINKING_BUDGET: %s", e)
            out = {"ok": True, "level": level, "budget": budget}
            if level not in levels:
                out["note"] = "not offered for this brain"
            return jsonify(out)
        except Exception as e:
            return jsonify({"ok": False, "error": f"could not set thinking: {e}"}), 500


def register_compass(app):
    """The compass: read, set, and the event stream."""
    # COMPASS NOTIFY: heading-switch events broadcast to all SSE listeners.
    import queue as _cq
    _compass_event_ring: list = []   # ring-buffer of last 50 events
    _compass_listeners: list = []   # one Queue per open /api/compass/events conn

    def _compass_push(event: dict) -> None:
        import copy as _copy
        ev = _copy.copy(event)
        _compass_event_ring.append(ev)
        if len(_compass_event_ring) > 50:
            _compass_event_ring.pop(0)
        for q in list(_compass_listeners):
            try:
                q.put_nowait(ev)
            except Exception:
                pass

    # ── Vision API ───────────────────────────────────────────────

    @app.route("/api/compass/events")
    def api_compass_events():
        """THE HEADING HERALD: push heading-switch events to all open frontends."""
        import queue as _q, json as _j
        personal_q = _q.Queue()
        _compass_listeners.append(personal_q)
        def _gen():
            try:
                if _compass_event_ring:
                    yield "data: " + _j.dumps(_compass_event_ring[-1]) + "\n\n"
                while True:
                    try:
                        ev = personal_q.get(timeout=25)
                        yield "data: " + _j.dumps(ev) + "\n\n"
                    except _q.Empty:
                        yield ": ping\n\n"
            finally:
                try:
                    _compass_listeners.remove(personal_q)
                except ValueError:
                    pass
        return Response(_gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache",
                                 "X-Accel-Buffering": "no"})

    @app.route("/api/compass", methods=["GET"])
    def api_compass_get():
        """The mind's current heading (open palace corridor) + recent history
        + THE CHART (v0.21.15): scars, filed under the corridor they were
        earned on — wounds are navigational, they belong on the map."""
        from harness import compass
        scars_list, scars_cap = [], 12
        try:
            from harness import scars as _scars
            scars_list = _scars.list_scars()
            scars_cap = _scars.MAX_SCARS
        except Exception:
            pass  # partial truth beats a 500 (Watchtower discipline)
        return jsonify({"current": compass.current(),
                        "history": compass.history(10),
                        "scars": scars_list,
                        "scars_cap": scars_cap})

    @app.route("/api/compass", methods=["POST"])
    def api_compass_set():
        """Set or clear the heading AS THE USER. {"name": "..."} sets (optional
        "bearing"); {"name": ""} clears. User-set headings carry set_by=user —
        the mind is instructed never to re-aim those silently."""
        from harness import compass
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "").strip()
        try:
            if name:
                c = compass.set_compass(
                    name, (data.get("bearing") or "").strip(), set_by="user",
                    wing=(data.get("wing") if "wing" in data else None),
                )
                _compass_push({"type": "heading_switch", "name": c["name"],
                               "slug": c.get("slug",""), "set_by": "user",
                               "wing": c.get("wing")})
                return jsonify({"current": c})
            c = compass.clear_compass(data.get("reason") or "", set_by="user")
            if c:
                _compass_push({"type": "heading_clear", "name": c.get("name",""),
                               "set_by": "user"})
            return jsonify({"current": None, "closed": c})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400


def register_scheduler(app, scheduler):
    """Scheduler status, heartbeat and wake."""
    # ── Scheduler API ────────────────────────────────────────────

    @app.route("/api/scheduler", methods=["GET"])
    def api_scheduler_status():
        if not scheduler:
            return jsonify({"error": "Scheduler not available"}), 503
        return jsonify(scheduler.get_status())

    @app.route("/api/scheduler/heartbeat", methods=["POST"])
    def api_scheduler_heartbeat():
        if not scheduler:
            return jsonify({"error": "Scheduler not available"}), 503
        from harness.heartbeat_schedule import parse_heartbeat_request
        try:
            req = parse_heartbeat_request(request.json or {})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        scheduler.set_heartbeat(**req)
        return jsonify(scheduler.get_status())

    @app.route("/api/scheduler/routine", methods=["POST"])
    def api_scheduler_routine():
        """{name: "morning"|"goodnight", enabled: bool}: switch a routine's turn."""
        if not scheduler:
            return jsonify({"error": "Scheduler not available"}), 503
        from harness import routine_switches
        data = request.get_json(silent=True) or {}
        root = scheduler._routines_root()
        if not isinstance(data.get("enabled"), bool) or root is None:
            return jsonify({"error": "enabled must be true or false"}), 400
        try:
            routine_switches.save(root, data.get("name"), data["enabled"])
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify(scheduler.get_status())

    @app.route("/api/scheduler/wake", methods=["POST"])
    def api_scheduler_wake():
        """Arm (or disarm) a single restart-surviving one-shot wake.

        Body: {"prompt": "<self-prompt>"} to arm; {"prompt": ""} or
        {"disarm": true} to disarm. The wake fires exactly once on the next
        scheduler START, then clears itself. Arming never fires in the
        current process unless {"live": true} is passed (an in-process
        delayed self-prompt) — a live fire would race a planned restart
        and strand the restarted instance without its context.

        Optional {"eager": <bool|str>} overrides the eager-notice behaviour
        for this wake (a string is used as the custom notice text); omitted,
        the scheduler default applies. Optional {"wait_idle": <bool>} makes
        the wake wait for the instance to be idle before firing; omitted,
        the scheduler default applies. Both are forwarded unchanged to
        scheduler.arm_wake, with omitted values passed as None.
        """
        if not scheduler:
            return jsonify({"error": "Scheduler not available"}), 503
        data = request.json or {}
        if data.get("disarm"):
            scheduler.arm_wake("")
        else:
            prompt = data.get("prompt", "")
            live = bool(data.get("live", False))
            eager = data["eager"] if "eager" in data else None
            raw_wait = data.get("wait_idle", None)
            wait_idle = None if raw_wait is None else bool(raw_wait)
            scheduler.arm_wake(
                prompt, live=live, eager=eager, wait_idle=wait_idle
            )
        return jsonify(scheduler.get_status())

    @app.route("/api/scheduler/job", methods=["POST"])
    def api_scheduler_job():
        """Enqueue an out-of-band job prompt on the scheduler's queue.

        Body: {"prompt": "<text>"} (required, non-empty after strip());
        optional {"job": "<label>"} and {"wait_idle": <bool>} (default True).
        Forwards straight to scheduler.enqueue_job(prompt.strip(), job=job,
        wait_idle=wait_idle) and answers 202 with the result merged into
        {"ok": True, "event": "job"}.
        """
        if not scheduler:
            return jsonify({"error": "Scheduler not available"}), 503
        data = request.get_json(silent=True) or {}
        raw_prompt = data.get("prompt")
        if not isinstance(raw_prompt, str) or not raw_prompt.strip():
            return jsonify({"error": "prompt must be a non-empty string"}), 400
        raw_job = data.get("job")
        job = raw_job.strip() if isinstance(raw_job, str) else None
        job = job or None
        wait_idle = bool(data.get("wait_idle", True))
        res = scheduler.enqueue_job(raw_prompt.strip(), job=job,
                                    wait_idle=wait_idle)
        if not isinstance(res, dict):
            res = {}
        return jsonify({"ok": True, "event": "job", **res}), 202
