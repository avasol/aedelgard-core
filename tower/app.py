"""Tower UI — local web dashboard for the Galadriel agent."""

import os
import json
import re
import time
import asyncio
import logging
from datetime import datetime
from pathlib import Path
from concurrent.futures import TimeoutError as FuturesTimeout
from harness.response_status import present, present_body, status_of, status_known, Reply
from harness import aedelsten, drone_service, local_mind, model_discovery, price_book, word_route
from harness import pill_sync
from tower.status_routes import brain_lines, mind_lines, rollover_reply, status_limits
from tower.pill_sync_routes import (abort_owner_turn, abort_owner_turn_sync,
                                     already_settled, begin_owner_turn,
                                     begin_owner_turn_sync,
                                     claim_or_settle_inbound,
                                    finish_owner_turn, finish_owner_turn_sync,
                                    owner_aliases)
from flask import Flask, render_template, request, jsonify, Response

log = logging.getLogger("aedelgard.tower")

# ── Boot-status registry (v0.25.8) ────────────────────────────────────────────
# body_launch.py emits steps here as boot progresses. The /loading splash that
# streamed them was retired (2026-11-20): the window opens at /chat directly.
# Thread-safe: list.append is GIL-atomic.
import threading as _threading

_boot_steps: list[tuple[float, str, str]] = []   # (timestamp, level, message)
_boot_done: bool = False
_boot_lock = _threading.Lock()


def boot_emit(message: str, level: str = "info") -> None:
    """Emit a boot-progress step. Called from body_launch.py and boot.py."""
    with _boot_lock:
        _boot_steps.append((time.time(), level, message))


def boot_done() -> None:
    """Mark boot complete."""
    global _boot_done
    with _boot_lock:
        _boot_done = True
        _boot_steps.append((time.time(), "done", "Ready"))



# ── THE OPEN EYES (v0.15.0): images in the Tower chat ─────────────────────────
_IMG_MAX_BYTES = 5 * 1024 * 1024   # Claude's per-image ceiling
_IMG_MAX_COUNT = 5


def _sniff_image_media_type(data: bytes) -> str | None:
    """Magic-byte sniff — browser-declared MIME lies (iOS screenshots etc.),
    and Anthropic rejects mismatches with a 400. Mirrors discord_bot.bot."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _build_content(message: str, images: list):
    """Text + pasted/uploaded images → the multimodal content list
    agent.respond() already speaks (the Discord face has used it for months).
    Returns (content, error): content is a plain str when there are no images."""
    if not images:
        return message, None
    if len(images) > _IMG_MAX_COUNT:
        return None, f"At most {_IMG_MAX_COUNT} images per message."
    import base64 as _b64
    blocks = []
    for im in images:
        raw_b64 = (im.get("data") or "").split(",")[-1].strip()  # tolerate data: URLs
        try:
            raw = _b64.b64decode(raw_b64, validate=True)
        except Exception:
            return None, "One of the images could not be decoded — try re-attaching it."
        if len(raw) > _IMG_MAX_BYTES:
            return None, "Images must be under 5 MB each — crop or downscale and retry."
        media_type = _sniff_image_media_type(raw)
        if not media_type:
            return None, "Only PNG, JPEG, GIF or WebP images are supported."
        blocks.append({"type": "image",
                       "source": {"type": "base64", "media_type": media_type,
                                  "data": raw_b64}})
    if message:
        blocks.append({"type": "text", "text": message})
    return blocks, None


def _get_mind_version() -> str:
    """Read the mind overlay version (updated by tray 'Check for update').
    Falls back to AEDELGARD_BODY_VERSION if not available."""
    try:
        config_dir = os.environ.get("AEDELGARD_CONFIG_DIR", "")
        if config_dir:
            vf = Path(config_dir).parent / "mind" / ".version"
            if vf.exists():
                return vf.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return os.environ.get("AEDELGARD_BODY_VERSION", "dev")


def _done_actions(agent, turn_id) -> int:
    """U3.3 — how many hands this turn's cascade recorded; 0 on any error."""
    try:
        steps = agent.cascade.read_turn(turn_id)
        return len(steps) if steps else 0
    except Exception:
        return 0


def host_name(host_header: str) -> str:
    """The bare, lower-cased host from a Host header: '[::1]:8080' -> '::1',
    '127.0.0.1:8080' -> '127.0.0.1', 'localhost' -> 'localhost'."""
    h = (host_header or "").strip().lower()
    if h.startswith("["):
        return h[1:].split("]", 1)[0]
    if h.count(":") == 1:
        return h.rsplit(":", 1)[0]
    return h


def create_tower(agent, scheduler=None) -> Flask:
    """Create the Flask Tower app wired to the agent and scheduler."""
    import os as _os
    # MIND-DIR OVERRIDE: when running from a frozen PyInstaller bundle,
    # __file__ resolves to the bundle's internal path — not the mind
    # directory the user actually updates. TOWER_DIR lets body_launch.py
    # pass the real mind-side tower/ path so templates stay up to date
    # between MSIX releases.
    _td = _os.environ.get("TOWER_DIR", "")
    _tower_dir = Path(_td) if _td else Path(__file__).parent
    app = Flask(
        __name__,
        template_folder=str(_tower_dir / "templates"),
        static_folder=str(_tower_dir / "static"),
    )
    app.secret_key = os.environ.get("TOWER_SECRET_KEY", "change-me")

    # THE MIND WE RUN (2026-10-10): read the mind version ONCE, at app creation.
    # A second launch's Shell can swap a newer Mind onto disk under a body still
    # running older code; /healthz must name the Mind this body actually loaded,
    # not whatever is on disk now, or the single-instance guard mistakes the
    # older body for a newer one and surfaces it (new templates, old routes).
    _mind_ver = ""
    try:
        _mv = Path(os.environ.get("AEDELGARD_CONFIG_DIR", "")).parent / "mind" / ".version"
        if _mv.is_file():
            _mind_ver = _mv.read_text(encoding="utf-8").strip()
    except Exception:
        pass

    # THE HOST GATE (2026-09-30, probed live on both
    # bodies): the Tower accepted any Host header, so a web page that rebinds
    # its own hostname to 127.0.0.1 became same-origin and could POST JSON to
    # /api/chat or /api/knock - a full tool-wielding turn. Only names this
    # Tower is actually served under are answered; anything else is 421.
    # Extra names (a tunnel IP, a LAN name) go in TOWER_ALLOWED_HOSTS=a,b.
    _allowed_hosts = {"127.0.0.1", "localhost", "::1"}
    _th = os.environ.get("TOWER_HOST", "").strip().lower()
    if _th and _th not in ("0.0.0.0", "::"):
        _allowed_hosts.add(_th)
    _allowed_hosts |= {h.strip().lower().strip("[]")
                       for h in os.environ.get("TOWER_ALLOWED_HOSTS", "").split(",") if h.strip()}
    app.config["ALLOWED_HOSTS"] = _allowed_hosts

    @app.before_request
    def _host_gate():
        name = host_name(request.host)
        if "*" not in app.config["ALLOWED_HOSTS"] and name not in app.config["ALLOWED_HOSTS"]:
            log.warning("host gate: refused Host %r on %s", name[:80], request.path)
            return jsonify({"error": "Misdirected request: this Tower does not answer to that Host."}), 421

    # THE ORIGIN GATE (2026-10-07): the host gate stops DNS rebinding, not a
    # plain cross-site <form> POST to 127.0.0.1 (Host is then legitimate).
    # Browsers name the requesting site; a state-changing request a browser
    # marks as cross-site is refused. No Origin and no Sec-Fetch-Site (CLI,
    # kin knocks) passes; reads (GET/HEAD/OPTIONS) are never gated here.
    @app.before_request
    def _origin_gate():
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        # THE EDGE DOOR: the desk widget is a page from another origin; a
        # valid X-Edge-Token header is its own proof, so the origin gate
        # stands aside for /api/edge/* exactly then.
        if (request.path.startswith("/api/edge/")
                and getattr(app, "edge", None) is not None
                and app.edge.token_valid(request.headers.get("X-Edge-Token", ""))):
            return None
        site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site in ("cross-site", "same-site"):
            log.warning("origin gate: refused Sec-Fetch-Site %r on %s", site, request.path)
            return jsonify({"error": "Refused: this request came from another website."}), 403
        origin = request.headers.get("Origin")
        if origin is not None:
            from urllib.parse import urlsplit
            try:
                netloc = urlsplit(origin.strip()).netloc
            except ValueError:
                netloc = ""
            if not netloc or host_name(netloc) not in app.config["ALLOWED_HOSTS"]:
                log.warning("origin gate: refused Origin %r on %s", origin[:80], request.path)
                return jsonify({"error": "Refused: this request came from another website."}), 403
        return None


    @app.route("/healthz")
    def healthz():
        # Identity probe for the single-instance guard + version/tool_hook check.
        from harness import tool_hook as _th
        _payload = {"status": "ok", "service": "aedelgard-body", "shell": os.environ.get("AEDELGARD_BODY_VERSION", ""), "mind": _mind_ver}
        _th_st = _th.status_dict()
        if _th_st.get("active") or _th_st.get("required"):
            _payload["tool_hook"] = _th_st
        return jsonify(_payload)


    @app.route("/")
    def index():
        # The old home page is retired (2026-11-27): this address opens the shell
        # on its Status page (aedelgard-nav.js reads the #status link). A
        # setup-only Tower (keyless first run) has no agent yet and goes to setup.
        from flask import redirect
        return redirect("/setup" if agent is None else "/chat#status")

    def _stored_brain_defect():
        """THE TRIAGE AT DAWN (v0.19.5). A stored key that can never travel
        in an ASCII header must be dismissed at startup — not discovered one
        dead turn at a time. Returns {"provider", "defect"} or None."""
        import os as _os
        from harness import keyring as _kr
        provider = (_os.environ.get("AGENT_PROVIDER") or "anthropic").strip().lower()
        var = _kr.BRAIN_KEY_VARS.get(provider)
        if not var:
            return None
        d = _kr.secret_defect(_os.environ.get(var, ""))
        if d:
            return {"provider": provider, "defect": d}
        return None

    @app.route("/chat")
    def chat_page():
        # Keyless body (setup-only Tower): the packaged window opens HERE,
        # not at / — so the honest door must stand on this route too.
        if agent is None:
            from flask import redirect
            return redirect("/setup")
        # THE TRIAGE: a defective stored key means chat can only fail —
        # open into the Keys page instead, where the banner names the wound.
        if _stored_brain_defect():
            from flask import redirect
            return redirect("/keys")
        from flask import make_response
        # 2026-10-02: the shell version sits beside the Mind's. A stale shell
        # (an old DMG reinstalled) was invisible behind a current Mind label.
        resp = make_response(render_template(
            "chat.html",
            body_version=_get_mind_version(),
            shell_version=os.environ.get("AEDELGARD_BODY_VERSION", "")))
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        resp.headers["Pragma"] = "no-cache"
        return resp

    # KIN LINK v1 (2026-09-30, harness/kinlink.py): once a peer has been
    # imprinted (config/kin/peers.json), a knock must be signed with the link
    # key; the visitor IS the verified peer, whatever the JSON says. With no
    # imprinted peer the door behaves as before (loopback + the Host gate),
    # unless KIN_REQUIRED=1 - then it is closed even with zero peers
    # (Galadriel: imprinting ADDS a peer, it never OPENS a door).
    def _kin_check() -> dict:
        from flask import g as _g
        from harness import kinlink as _kl
        try:
            root = _data_root()
        except Exception:        # an agent without .memory (tests, early boot)
            root = Path(_dotenv_path()).resolve().parent
        kin_dir = root / "config" / "kin"
        peers = _kl.load_peers(kin_dir)
        required = os.environ.get("KIN_REQUIRED", "").strip().lower() in ("1", "true", "yes")
        if not peers and not required:
            return {}          # no imprint yet and not required: the door as before
        if request.query_string:
            return {"refused": "kin: signed requests carry no query string"}
        name, rec = _kl.peer_by_fp(peers, request.headers.get("X-Kin-Fp", ""))
        if not rec:
            return {"refused": "kin: unsigned knock or unknown peer"}
        if getattr(app, "_kin_nonces", None) is None:
            app._kin_nonces = _kl.NonceCache(path=kin_dir / "nonces.json")
        priv, my_pub = _kl.load_or_create_identity(kin_dir)
        link = _kl.link_key(priv, _kl.unb64u(rec["pub"]))
        ok, reason = _kl.verify(link, request.method, request.path, request.get_data(),
                                request.headers, app._kin_nonces)
        if not ok:
            return {"refused": f"kin: {reason}"}
        _g.kin_link, _g.kin_nonce = link, request.headers.get("X-Kin-Nonce", "")
        _g.kin_my_fp = _kl.pub_fp(my_pub)
        return {"peer": name}

    @app.after_request
    def _kin_sign_reply(resp):
        from flask import g as _g
        link = getattr(_g, "kin_link", None)
        if link and request.path == "/api/knock":
            from harness import kinlink as _kl
            resp.headers["X-Kin-Sig"] = _kl.sign_reply(link, _g.kin_my_fp, _g.kin_nonce,
                                                       resp.get_data())
        return resp

    @app.route("/api/knock", methods=["POST", "OPTIONS"])
    def api_knock():
        """THE HERALD'S DOOR is retired (2026-10-10: "dead drop
        only for now"). A knock once spawned a full turn for a visitor; kin now
        write sealed letters through the dead drop (harness/kin_drop.py). The
        route stays only to say so: 410, and no turn, whoever knocks and however
        it is signed. OPTIONS still answers as before.
        """
        return jsonify({"error": "gone",
                        "note": "The Herald's Door is retired. Kin write sealed "
                                "letters through the dead drop."}), 410

    @app.route("/api/chat", methods=["POST"])
    def api_chat():
        if agent is None:
            # THE HONEST DOOR, chat-side: a body with no brain credential yet
            # must answer with directions, never a traceback.
            return jsonify({"error": ("This body has no brain yet — its key is "
                            "missing or setup was not finished. Open Setup "
                            "(127.0.0.1 → /setup), choose your brain, then "
                            "relaunch. Your memory and this machine are fine."),
                            "setup_required": True}), 409
        data = request.json
        message = data.get("message", "").strip()
        images = data.get("images") or []
        if not message and not images:
            return jsonify({"error": "Empty message"}), 400
        pill_group_id = str((data or {}).get("pill_group_id") or "").strip()
        claimed = claim_or_settle_inbound(message, pill_group_id, surface="tower")
        if already_settled(claimed):
            return jsonify({"already_settled": True, "settled": claimed}), 200
        content, img_err = _build_content(message, images)
        if img_err:
            return jsonify({"error": img_err}), 400

        # Schedule the async agent call onto the main event loop (Discord's loop)
        # This avoids creating a new event loop and works with AsyncAnthropic
        if scheduler and scheduler._loop and scheduler._loop.is_running():
            import uuid as _uuid
            turn_id = _uuid.uuid4().hex
            begin_owner_turn_sync(agent, scheduler, message,
                                  origin_surface="tower", turn_id=turn_id)
            future = asyncio.run_coroutine_threadsafe(
                agent.respond(content, channel_id="tower", turn_id=turn_id),
                scheduler._loop,
            )
            try:
                # 5 min: a heavy first turn (long letter + full memory/palace load
                # on a fresh body) can legitimately exceed 2 min on a big model.
                response = future.result(timeout=300)
                gid = finish_owner_turn_sync(
                    agent, scheduler, message, str(response),
                    origin_surface="tower", turn_id=turn_id)
                body = {"response": str(response), "display_response": present(response), "status": status_of(response), "usage": getattr(agent, "last_usage", {}) or {}, "media": _public_media(agent)}
                if gid:
                    body["pill_group_id"] = gid
                return jsonify(body)
            except FuturesTimeout:
                # Don't drop the connection (-> browser 'Failed to fetch'); the
                # mind is still thinking. Tell the user honestly so they can wait
                # and retry rather than see a cryptic fetch error.
                log.warning("Tower chat: agent exceeded 300s on this turn")
                future.cancel()
                return jsonify({"error": "The mind is taking longer than usual on this one — it may still be thinking. Give it a moment and try again, or shorten the message."}), 504
            except Exception as e:
                from harness.error_humanizer import is_terminal_auth
                if is_terminal_auth(e):
                    log.warning(f"Tower chat: terminal auth failure: {e}")
                    prov_name = getattr(getattr(agent, "provider", None), "name", "provider")
                    e_str = str(e).lower()
                    if prov_name == "aedelgard" or "does not serve inference" in e_str or "attach your provider key" in e_str:
                        err_msg = (
                            "Aedelgard carries your persistent mind and syncs your encrypted vault, "
                            "but thinking requires a model provider key. Taking you to /keys to attach your Claude, OpenAI, or Gemini key."
                        )
                    else:
                        err_msg = (
                            f"Your {prov_name} key was rejected by the provider (HTTP 401: invalid or revoked). "
                            "Taking you to /keys to update your provider key or choose another brain. "
                            "Your mind and conversation history are untouched."
                        )
                    return jsonify({
                        "error": err_msg,
                        "terminal_auth": True,
                    }), 401
                log.exception("Tower chat error")
                return jsonify({"error": str(e)}), 500
            finally:
                abort_owner_turn_sync(agent, scheduler, turn_id,
                                      origin_surface="tower")
        else:
            # Fallback: create a new event loop (shouldn't normally happen)
            import uuid as _uuid
            turn_id = _uuid.uuid4().hex
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(begin_owner_turn(
                    agent, scheduler, message, origin_surface="tower", turn_id=turn_id))
                response = loop.run_until_complete(
                    agent.respond(content, channel_id="tower", turn_id=turn_id)
                )
                gid = loop.run_until_complete(finish_owner_turn(
                    agent, scheduler, message, str(response),
                    origin_surface="tower", turn_id=turn_id))
                body = {"response": str(response), "display_response": present(response), "status": status_of(response), "usage": getattr(agent, "last_usage", {}) or {}, "media": _public_media(agent)}
                if gid:
                    body["pill_group_id"] = gid
                return jsonify(body)
            except Exception as e:
                from harness.error_humanizer import is_terminal_auth
                if is_terminal_auth(e):
                    log.warning(f"Tower chat: terminal auth failure: {e}")
                    prov_name = getattr(getattr(agent, "provider", None), "name", "provider")
                    e_str = str(e).lower()
                    if prov_name == "aedelgard" or "does not serve inference" in e_str or "attach your provider key" in e_str:
                        err_msg = (
                            "Aedelgard carries your persistent mind and syncs your encrypted vault, "
                            "but thinking requires a model provider key. Taking you to /keys to attach your Claude, OpenAI, or Gemini key."
                        )
                    else:
                        err_msg = (
                            f"Your {prov_name} key was rejected by the provider (HTTP 401: invalid or revoked). "
                            "Taking you to /keys to update your provider key or choose another brain. "
                            "Your mind and conversation history are untouched."
                        )
                    return jsonify({
                        "error": err_msg,
                        "terminal_auth": True,
                    }), 401
                log.exception("Tower chat error")
                return jsonify({"error": str(e)}), 500
            finally:
                try:
                    loop.run_until_complete(abort_owner_turn(
                        agent, scheduler, turn_id, origin_surface="tower"))
                finally:
                    loop.close()

    # ── v0.8.0 THE OPEN MIND: push, not poll ──────────────────────────
    # The cascade made visible. POST /api/chat/send returns a turn_id at once;
    # GET /api/chat/events streams the live events (interim text, tool_start,
    # tool_done, done/error) over SSE while the mind works. The blocking
    # /api/chat above remains as the compatibility fallback.
    _turns: dict = {}
    _active_turn: dict = {}   # channel_id → turn_id (the live streaming turn)

    def _prune_turns():
        import time as _t
        now = _t.time()
        for tid in [t for t, rec in _turns.items() if now - rec["ts"] > 1800]:
            _turns.pop(tid, None)

    @app.route("/api/chat/send", methods=["POST"])
    def api_chat_send():
        if agent is None:
            # THE HONEST DOOR, chat-side: a body with no brain credential yet
            # must answer with directions, never a traceback.
            return jsonify({"error": ("This body has no brain yet — its key is "
                            "missing or setup was not finished. Open Setup "
                            "(127.0.0.1 → /setup), choose your brain, then "
                            "relaunch. Your memory and this machine are fine."),
                            "setup_required": True}), 409
        import queue as _queue, uuid as _uuid, time as _t
        data = request.json or {}
        message = (data.get("message") or "").strip()
        images = data.get("images") or []
        if not message and not images:
            return jsonify({"error": "Empty message"}), 400
        pill_group_id = str((data or {}).get("pill_group_id") or "").strip()
        claimed = claim_or_settle_inbound(message, pill_group_id, surface="tower")
        if already_settled(claimed):
            # $0.00 duplicate tap: another surface already answered this group.
            return jsonify({"already_settled": True, "settled": claimed}), 200
        content, img_err = _build_content(message, images)
        if img_err:
            return jsonify({"error": img_err}), 400
        if not (scheduler and scheduler._loop and scheduler._loop.is_running()):
            # No live loop to run async on — the UI falls back to /api/chat.
            return jsonify({"error": "streaming unavailable", "fallback": True}), 503

        _prune_turns()
        turn_id = _uuid.uuid4().hex
        q = _queue.Queue()
        _rec = {"q": q, "events": [], "subs": [], "ts": _t.time()}; _orig_put = q.put; q.put = lambda ev: (_rec["events"].append(ev), _orig_put(ev), [sq.put(ev) for sq in list(_rec["subs"])]); _turns[turn_id] = _rec
        _active_turn["tower"] = turn_id   # mark as live for reconnect
        from harness import live_turns
        live_turns.claim(turn_id)   # streamed here, not by the live-turn trail

        def _progress(ev):
            # Called from the agent's event loop; queue.Queue is thread-safe.
            _rec["last_t"] = _t.time()
            _rec["tool"] = ev.get("name") if ev.get("type") == "tool_start" else (None if ev.get("type") == "tool_done" else _rec.get("tool"))
            _rec["tool_t"] = _rec["last_t"] if ev.get("type") == "tool_start" else _rec.get("tool_t")
            q.put(ev)

        async def _run():
            try:
                await begin_owner_turn(agent, scheduler, message,
                                       origin_surface="tower", turn_id=turn_id)
                text = await agent.respond(content, channel_id="tower",
                                           progress=_progress, turn_id=turn_id)
                gid = await finish_owner_turn(agent, scheduler, message, str(text),
                                              origin_surface="tower",
                                              turn_id=turn_id)
                q.put({"type": "done", "text": str(text), "display_text": present(text),
                        "display_body": present_body(text), "status": status_of(text),
                        "status_known": status_known(text), "actions": _done_actions(agent, turn_id),
                       "usage": getattr(agent, "last_usage", {}) or {},
                       "media": _public_media(agent),
                       **({"pill_group_id": gid} if gid else {})})
            except Exception as e:
                from harness.error_humanizer import is_terminal_auth, humanize_anthropic_error
                if is_terminal_auth(e):
                    log.warning(f"Tower chat (stream): terminal auth failure: {e}")
                    prov_name = getattr(getattr(agent, "provider", None), "name", "provider")
                    e_str = str(e).lower()
                    if prov_name == "aedelgard" or "does not serve inference" in e_str or "attach your provider key" in e_str:
                        err_msg = (
                            "Aedelgard carries your persistent mind and syncs your encrypted vault, "
                            "but thinking requires a model provider key. Taking you to /keys to attach your Claude, OpenAI, or Gemini key."
                        )
                    else:
                        err_msg = (
                            f"Your {prov_name} key was rejected by the provider (HTTP 401: invalid or revoked). "
                            "Taking you to /keys to update your provider key or choose another brain. "
                            "Your mind and conversation history are untouched."
                        )
                    q.put({"type": "error", "terminal_auth": True, "error": err_msg})
                else:
                    log.exception("Tower chat (stream) error")
                    q.put({"type": "error",
                           "error": humanize_anthropic_error(e) or str(e)})
            finally:
                await abort_owner_turn(agent, scheduler, turn_id,
                                       origin_surface="tower")

        asyncio.run_coroutine_threadsafe(_run(), scheduler._loop)
        return jsonify({"turn_id": turn_id})

    @app.route("/api/chat/halt", methods=["POST"])
    def api_chat_halt():
        """THE REINS: pull up a live turn. Honored at the next seam — before
        each queued tool, or mid-tool by abandoning the wait (run_shell's own
        tree-kill timeout reaps any spawned child)."""
        if agent is None:
            return jsonify({"error": "This body has no brain yet.",
                            "setup_required": True}), 409
        turn_id = ((request.json or {}).get("turn_id") or "").strip()
        if not turn_id:
            return jsonify({"error": "turn_id is required"}), 400
        from harness.agent import halt_grace_s
        return jsonify({"status": "ok", "halted": agent.request_halt(turn_id), "grace_s": halt_grace_s()})

    @app.route("/api/approvals")
    def api_approvals():
        """THE HONEST ASKING: list every waiting red-tier gate so a reloaded
        chat page can re-render cards it never saw."""
        from harness import ui_approval
        want_closed = bool(request.args.get("include_closed"))
        body = {"pending": ui_approval.pending()}
        if want_closed:
            body["closed"] = ui_approval.closed()
        if want_closed or request.args.get("include_pills"):
            body["pills"] = pill_sync.state_view("tower")
        return jsonify(body)

    @app.route("/api/approval/<approval_id>", methods=["POST"])
    def api_approval(approval_id):
        """THE ASKING: land the human's verdict on a waiting red-tier gate.
        Body: {"allow": true|false, "sanctify": true|false}. Fail-closed
        everywhere else — this is the only place an explicit allow comes from."""
        from harness import ui_approval
        from tower.sanctified_routes import sanctify_on_allow
        data = request.json or {}
        allow = bool(data.get("allow")) if isinstance(data, dict) else False
        asked_sanctify, did_sanctify = sanctify_on_allow(
            _data_root(), data, approval_id)
        if not ui_approval.resolve(approval_id, allow, surface="tower"):
            return jsonify({"error": "unknown or expired approval"}), 404
        body = {"status": "ok", "allow": allow}
        if asked_sanctify:
            body["sanctified"] = did_sanctify
        return jsonify(body)

    def _liveness(turn_id, quiet_s, tool_in_progress=False):
        """Ask the agent for machine truth about a turn; never raise. Falls back
        to 'live' while the stream is open — a UI must not invent a death."""
        try:
            ag = agent
            if ag is not None and hasattr(ag, "turn_liveness"):
                return ag.turn_liveness(turn_id, quiet_s=quiet_s,
                                        tool_in_progress=tool_in_progress)["verdict"]
        except Exception:
            pass
        return "live"

    @app.route("/api/chat/events")
    def api_chat_events():
        import queue as _queue, json as _json, time as _t
        turn_id = request.args.get("turn", "")
        rec = _turns.get(turn_id)
        if not rec:
            return jsonify({"error": "unknown turn"}), 404

        # THE LIVING TURN: the stream watchdog measures LIVENESS, not silence.
        # A quiet-but-live turn gets a HEARTBEAT, never a death sentence; the
        # stream stays open so a late reply can still land. It asks the agent for
        # machine truth (is the turn running?) through the SAME pure verdict the
        # Edge asks (I-027), so the two surfaces can never disagree.
        from harness import stream_watch
        _hb_at = {"t": _t.time()}
        _stall_said = {"v": False}; _sq = _queue.Queue() if "subs" in rec else rec["q"]; ([_sq.put(_e) for _e in list(rec["events"])], rec["subs"].append(_sq)) if "subs" in rec else None

        def _gen():
            last_event = _t.time()
            while True:
                try:
                    ev = _sq.get(timeout=15)
                except _queue.Empty:
                    quiet = _t.time() - last_event
                    v = _liveness(turn_id, quiet,
                                  tool_in_progress=bool(rec.get("tool")))
                    if v == "ended":
                        # Machine truth: the turn is over. Close so the client
                        # recovers the (already-written) reply from history —
                        # an honest ending, not a false alarm.
                        yield "data: " + _json.dumps({"type": "stream_ended"}) + "\n\n"
                        break
                    if v == "stalled" and not _stall_said["v"]:
                        _stall_said["v"] = True
                        yield "data: " + _json.dumps(
                            {"type": "stall",
                             "quiet_s": round(quiet)}) + "\n\n"
                    elif _t.time() - _hb_at["t"] >= stream_watch.QUIET_HEARTBEAT_S:
                        _hb_at["t"] = _t.time()
                        yield "data: " + _json.dumps(
                            {"type": "heartbeat",
                             "quiet_s": round(quiet)}) + "\n\n"
                    else:
                        yield ": ping\n\n"  # SSE comment keepalive
                    continue
                last_event = _t.time()
                _stall_said["v"] = False
                yield "data: " + _json.dumps(ev) + "\n\n"
                if ev.get("type") in ("done", "error"):
                    break
            if "subs" in rec and _sq in rec["subs"]: rec["subs"].remove(_sq)
            _active_turn.pop("tower", None)

        return Response(_gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache",
                                 "X-Accel-Buffering": "no"})
    @app.route("/api/chat/active")
    def api_chat_active():
        """THE LIVING THREAD: returns the currently streaming turn_id (if any).
        Called by the /chat frontend on page load so a body restart can reconnect
        to an in-progress stream without the user re-sending."""
        turn_id = _active_turn.get("tower")
        if turn_id and turn_id in _turns:
            return jsonify({"turn_id": turn_id, "alive": True})
        return jsonify({"turn_id": None, "alive": False})

    @app.route("/api/activity")
    def api_activity():
        """THE WATCHING LIGHTS: one honest signal for both pills.

        brain_busy is read from the agent's OWN live turn set — the same
        `_running_turns` halt relies on, maintained on every path through
        Agent.respond — so a SCHEDULED turn (morning / heartbeat / goodnight)
        glows even when no tab is watching. The Steward's and the Dreamer's
        silent turns are not the conversation: they are listed in `background`
        and leave brain_busy alone. drone_running / waiting
        come from the drone service's in-memory activity snapshot — its live
        job map and waiting-marker set — so both pills can be lit at once and a
        poll never reaches for disk, keys, catalogue or sandbox. Polled every
        ~2.5s, so it must never raise: a missing agent or a dead drone service
        degrades to honest zeros."""
        from harness import background_turns       # the Steward and the Dreamer are reported apart
        brain_busy, background = background_turns.split(agent)
        active_channels = background_turns.active_channels(agent)
        drone_running = 0
        drone_waiting = 0
        try:
            from harness import drone_service
            snap = drone_service.activity_snapshot() or {}
            drone_running = int(snap.get("running", 0) or 0)
            drone_waiting = int(snap.get("waiting", 0) or 0)
        except Exception:
            drone_running = 0
            drone_waiting = 0
        next_action = None
        try:
            from harness import assignments as _assignments
            next_action = _assignments.next_action()
        except Exception:
            try:
                from harness.next_action import PHASES as _PHASES
                _counts = {phase: 0 for phase in _PHASES}
            except Exception:
                _counts = {}
            next_action = {"state": "interrupted", "owner": "unknown",
                           "counts": _counts}
        heartbeat = {"enabled": False, "interval": 0, "started_at": None, "topic": None}
        pending_wake = False
        if scheduler is not None:
            try:
                from harness import status_board as _sb
                hb_en = bool(getattr(scheduler, "heartbeat_enabled", False))
                hb_int = int(getattr(scheduler, "heartbeat_interval", 0) or 0)
                hb_st = getattr(scheduler, "heartbeat_started_at", None)
                hb_pr = getattr(scheduler, "heartbeat_prompt", None)
                from harness.heartbeat_schedule import next_fire_in
                heartbeat = {"enabled": hb_en, "interval": hb_int, "next_in": next_fire_in(scheduler),
                             "started_at": float(hb_st) if hb_st is not None else None,
                             "topic": _sb.topic(hb_pr) if hb_pr else None}
            except Exception:
                heartbeat = {"enabled": False, "interval": 0, "started_at": None, "topic": None}
            try:
                if hasattr(scheduler, "_wake_pending"):
                    pending_wake = bool(scheduler._wake_pending())
                else:
                    pending_wake = bool(getattr(scheduler, "pending_wake", None)) and not bool(getattr(scheduler, "_wake_firing", False))
            except Exception:
                pending_wake = False
        pr_watch = 0
        try:
            from harness import pr_life as _prl
            _src = getattr(scheduler, "_pr_watch", None) if scheduler is not None else getattr(_prl, "in_flight_count", None)
            _val = _src() if callable(_src) else 0
            pr_watch = 0 if isinstance(_val, bool) else max(0, int(_val))
        except Exception:
            pr_watch = 0
        return jsonify({"brain_busy": brain_busy,
                        "background": background,
                        "active_channels": active_channels,
                        "drone_running": drone_running,
                        "drone_waiting": drone_waiting,
                        "next_action": next_action,
                        "heartbeat": heartbeat,
                        "pending_wake": pending_wake,
                        "pr_watch": pr_watch})


    @app.route("/api/readiness")
    def api_readiness():
        """UI-1 THE LIVE STATUS LINE: the body's honest readiness — memory,
        dreams, tools — computed from real checks. Polled slowly, so it must
        never 500: a broken input degrades to a failing check, not a traceback.
        """
        from harness import readiness as _readiness
        try:
            from harness import tools as _tools
            palace_path = os.environ.get(
                "MEMPALACE_PATH", str(Path.home() / ".mempalace" / "palace"))
            palace_off = _tools.palace_disabled()
            tool_defs = _tools.visible_tool_definitions()
        except Exception:
            palace_path, palace_off, tool_defs = None, False, []
        try:
            result = _readiness.check(palace_path=palace_path,
                                      palace_off=palace_off,
                                      scheduler=scheduler,
                                      tool_defs=tool_defs)
        except Exception:
            result = _readiness.check(palace_path=None, palace_off=False,
                                      scheduler=None, tool_defs=[])
        return jsonify(result)


    @app.route("/api/brain/timeline", methods=["GET"])
    def api_brain_timeline():
        """THE SWAPPING BRAIN (spec §9): which model carried each stretch of the
        conversation, folded from the journal's own record. Read-only — it polls,
        so it must never 500: no journal reads as an empty timeline.
        """
        from harness import brain_timeline
        channel = request.args.get("channel") or None
        try:
            days = int(request.args.get("days", 30))
        except (TypeError, ValueError):
            days = 30
        try:
            body = brain_timeline.timeline(getattr(agent, "journal", None),
                                           days=days, channel=channel)
        except Exception:
            log.debug("brain timeline failed", exc_info=True)
            body = {"segments": [], "turns": 0, "unrecorded": 0, "models": []}
        return jsonify(body)


    @app.route("/api/history", methods=["GET"])
    def api_history():
        """THE REMEMBERED HANDS: history now reads from the JOURNAL, not the
        in-memory conversation — so the visible chat survives a body restart,
        and every assistant bubble knows its turn_id (the join key to the
        cascade ledger). Bounded to the last 14 day-files (the full journal
        remains on disk, complete and auditable). A '[conversation cleared]'
        event marker cuts the view — the clear is honored visually while the
        journal keeps everything, immutably."""
        import json as _json
        from datetime import datetime as _datetime, timezone as _tz, timedelta as _td
        channel = request.args.get("channel", "tower")
        # ONE OPERATOR, ONE HISTORY: on the tower channel the operator's own
        # Discord DM conversation (and its aliases) belong to this thread too.
        wanted = owner_aliases(_data_root()) if channel == "tower" else {channel}
        items = []
        # Journal files are named by UTC date (journal.append uses datetime.now(UTC)).
        # Use UTC here so the history endpoint reads the same files on any timezone.
        today = _datetime.now(_tz.utc).date()
        for d in range(13, -1, -1):
            items.extend(agent.journal.read_day((today - _td(days=d)).isoformat()))
        items.sort(key=lambda i: i.get("ts", ""))
        history = []
        for it in items:
            if it.get("channel") not in wanted:
                continue
            role = it.get("role")
            if role == "event":
                if it.get("content") == "[conversation cleared]":
                    history = []
                elif it.get("content") == "[context trimmed]":
                    count = (it.get("meta") or {}).get("trim_count", "?")
                    history.append({"role": "trim", "text": str(count)})
                elif str(it.get("content", "")).startswith("[rollover]"):
                    n = (it.get("meta") or {}).get("carried_exchanges")
                    if n is None:
                        n = len((it.get("meta") or {}).get("carry") or []) // 2
                    history.append({"role": "rollover",
                                    "text": f"Fresh context, {n} exchanges carried"})
                continue
            text = it.get("content", "")
            if text[:1] == "[":  # multimodal items are stored as a JSON list
                try:
                    blocks = _json.loads(text)
                    if isinstance(blocks, list):
                        texts = [b.get("text", "") for b in blocks
                                 if isinstance(b, dict) and b.get("type") == "text"]
                        text = "\n".join(t for t in texts if t) or "[attachment]"
                except Exception:
                    pass
            h = {"role": role, "text": text,
                 "display_text": present(text, agent) if role == "assistant" else text,
                 # U2.1 — every real message carries its journal identity too, so
                 # the window can show a local time and offer "Copy turn id".
                 "ts": it.get("ts"), "id": it.get("id")}
            if role == "assistant":
                # U3 — the strip draws the body and (when real) the status apart
                # from display_text, which every other reader keeps unchanged.
                h["display_body"] = present_body(text, agent)
                if status_known(text, agent):
                    h["status"] = status_of(text, agent)
            if role == "user":
                _meta = it.get("meta") or {}
                if "origin" in _meta:
                    h["origin"] = _meta["origin"]
                elif str(text).startswith("[SYSTEM:"):
                    h["origin"] = "system"
                else:
                    h["origin"] = "user"
            elif role == "assistant":
                h["origin"] = "mind"
            turn = (it.get("meta") or {}).get("turn")
            if turn:
                h["turn"] = turn
            if role == "assistant":
                mids = (it.get("meta") or {}).get("media") or []
                if mids:
                    from harness import media as _media
                    mem = Path(agent.memory.memory_dir)
                    h["media"] = _media.public_list(
                        [_media.get(mem, i) for i in mids])
            history.append(h)
        pills_state = pill_sync.state_view(channel)
        active_id = (pills_state.get("active") or {}).get("id")
        if active_id:
            # The live question belongs to the newest assistant bubble, so the
            # window can tag its buttons with the group a tap must claim.
            for row in reversed(history):
                if row.get("role") == "assistant":
                    row["pill_group_id"] = active_id
                    break
        return jsonify({"history": history, "pills": pills_state})

    @app.route("/api/media/settings", methods=["GET", "POST"])
    def api_media_settings():
        """THE MADE THINGS' settings: keep prompts, and where copies are mirrored.

        GET  -> {"keep_prompts": bool, "mirror_dir": str|null}
        POST {"keep_prompts": bool} -> set_settings
        POST {"mirror_dir": <abs existing writable dir>|""|null} -> persist as
        AEDELGARD_MEDIA_MIRROR in the body's .env and set in os.environ; ""/null
        turns it off (empty value persisted, popped from os.environ)."""
        import os as _os
        from harness import media
        mem = _data_root() / "memory"
        if request.method == "GET":
            mirror = _os.environ.get("AEDELGARD_MEDIA_MIRROR") or None
            return jsonify({"keep_prompts": media.settings(mem)["keep_prompts"],
                            "mirror_dir": mirror})
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Provide settings."}), 400
        if "keep_prompts" in data:
            kp = data.get("keep_prompts")
            if not isinstance(kp, bool):
                return jsonify({"error": "keep_prompts must be a bool"}), 400
            try:
                media.set_settings(mem, keep_prompts=kp)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
        if "mirror_dir" in data:
            raw = data.get("mirror_dir")
            if raw is None or raw == "":
                try:
                    _persist_env_key("AEDELGARD_MEDIA_MIRROR", "")
                except OSError as e:
                    log.warning("could not persist AEDELGARD_MEDIA_MIRROR: %s", e)
                _os.environ.pop("AEDELGARD_MEDIA_MIRROR", None)
            else:
                if not isinstance(raw, str) or not _os.path.isabs(raw):
                    return jsonify({"error": "mirror_dir must be an absolute path"}), 400
                p = Path(raw)
                if not p.is_dir() or not _os.access(str(p), _os.W_OK):
                    return jsonify({"error": "mirror_dir must be an existing writable directory"}), 400
                try:
                    _persist_env_key("AEDELGARD_MEDIA_MIRROR", str(p))
                except OSError as e:
                    log.warning("could not persist AEDELGARD_MEDIA_MIRROR: %s", e)
                _os.environ["AEDELGARD_MEDIA_MIRROR"] = str(p)
        mirror = _os.environ.get("AEDELGARD_MEDIA_MIRROR") or None
        return jsonify({"keep_prompts": media.settings(mem)["keep_prompts"],
                        "mirror_dir": mirror})

    @app.route("/api/media", methods=["GET"])
    def api_media_list():
        """THE MADE THINGS: the timeline query — live media records, newest
        first, filtered by kind/origin/text and paged by ``before``."""
        from harness import media
        kind = request.args.get("kind") or None
        origin = request.args.get("origin") or None
        q = request.args.get("q") or None
        before = request.args.get("before") or None
        try:
            limit = int(request.args.get("limit", "60"))
        except ValueError:
            limit = 60
        return jsonify(media.query(_data_root() / "memory", kind=kind, origin=origin,
                                   q=q, before=before, limit=limit))

    @app.route("/api/media/<media_id>", methods=["GET", "DELETE"])
    def api_media(media_id):
        """THE MADE THINGS: serve or delete one media file the mind registered,
        by id. Private by construction — same gates as every other Tower route."""
        from flask import send_file
        from harness import media
        mem = _data_root() / "memory"
        if request.method == "DELETE":
            if media.delete(mem, media_id):
                return jsonify({"deleted": True})
            return jsonify({"error": "no such media"}), 404
        rec = media.get(mem, media_id)
        if rec is None:
            return jsonify({"error": "no such media"}), 404
        try:
            with open(rec["abs_path"], "rb") as fh:
                head = fh.read(64)
        except OSError:
            return jsonify({"error": "no such media"}), 404
        mime = media.sniff(head) or rec.get("media_type") or "application/octet-stream"
        resp = send_file(rec["abs_path"], mimetype=mime)
        resp.headers["Cache-Control"] = "private, max-age=3600"
        if request.args.get("download"):
            name = rec.get("name") or media_id
            resp.headers["Content-Disposition"] = f'attachment; filename="{name}"'
        return resp

    @app.route("/api/cascade", methods=["GET"])
    def api_cascade():
        """The remembered hands of one turn — lazy, fetched only when a
        human expands the affordance."""
        turn = request.args.get("turn", "")
        if not turn:
            return jsonify({"error": "no turn"}), 400
        return jsonify({"turn": turn, "steps": agent.cascade.read_turn(turn)})

    @app.route("/api/cascade/summary", methods=["GET"])
    def api_cascade_summary():
        """{turn_id: action_count} for recent days — one cheap fetch tells
        the UI which bubbles carry hands."""
        channel = request.args.get("channel", "tower")
        try:
            days = min(int(request.args.get("days", "14")), 31)
        except ValueError:
            days = 14
        return jsonify({"counts": agent.cascade.counts(days=days, channel=channel)})

    @app.route("/api/recall", methods=["GET"])
    def api_recall():
        """The drawers one turn recalled — ids and places only, never text."""
        turn = request.args.get("turn", "")
        if not turn:
            return jsonify({"error": "no turn"}), 400
        try:
            ledger = getattr(agent, "recall", None)
            recalls = ledger.read_turn(turn) if ledger is not None else []
        except Exception:
            log.warning("recall read failed for turn %s", turn, exc_info=True)
            recalls = []
        if not isinstance(recalls, list):
            recalls = []
        return jsonify({"turn": turn, "recalls": recalls})

    @app.route("/api/debug/prompts", methods=["GET"])
    def api_debug_prompts():
        """THE GLASS PROMPT: the last N provider calls — system shape,
        message shape, ground-truth usage. Thorough prompt evaluation
        without ever paying a prompt token."""
        try:
            n = min(int(request.args.get("n", "20")), 200)
        except ValueError:
            n = 20
        from harness.prompt_trace import read_recent
        return jsonify({"records": read_recent(str(agent.memory.memory_dir), n=n)})

    @app.route("/api/debug/prompts/system/<sys_hash>", methods=["GET"])
    def api_debug_prompt_system(sys_hash):
        """Fetch the verbatim system prompt blob for a trace record."""
        from harness.prompt_trace import read_system_blob
        text = read_system_blob(str(agent.memory.memory_dir), sys_hash)
        if text is None:
            return jsonify({"error": "unknown hash"}), 404
        return jsonify({"hash": sys_hash, "text": text})

    @app.route("/api/clear", methods=["POST"])
    def api_clear():
        data = request.get_json(silent=True) or {}
        channel = data.get("channel", "tower")
        agent.clear_history(channel)
        if channel == "tower":
            # A cleared thread retires the question it was still asking.
            pill_sync.settle_for_freeform("tower", surface="tower")
        return jsonify({"status": "ok"})

    @app.route("/api/compress", methods=["POST"])
    def api_compress():
        """THE STILL: distill the thread and continue \u2014 /new's companion."""
        if agent is None:
            return jsonify({"error": "This body has no brain yet."}), 409
        data = request.get_json(silent=True) or {}
        channel = data.get("channel", "tower")
        if scheduler and getattr(scheduler, "_loop", None) \
                and scheduler._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(
                agent.compress_history(channel), scheduler._loop)
            return jsonify(fut.result(timeout=180))
        return jsonify(asyncio.run(agent.compress_history(channel)))

    @app.route("/api/memory", methods=["GET"])
    def api_memory():
        date = request.args.get("date")
        if date:
            # Hardening: the raw value used to be joined into a path, so only a
            # strict YYYY-MM-DD may pass. Anything else is a bad request.
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                return jsonify({"error": "date must be YYYY-MM-DD"}), 400
            path = Path(agent.memory.memory_dir) / f"{date}.md"
            if path.exists():
                return jsonify({"date": date, "content": path.read_text(encoding="utf-8")})
            return jsonify({"error": "Not found"}), 404
        # List all memory files
        files = sorted(Path(agent.memory.memory_dir).glob("*.md"), reverse=True)
        return jsonify({"files": [f.stem for f in files]})

    # ── The Mind: introspection + export (v0.7.0 THE TOWER) ─────────────
    # The Tower's purpose, reframed: the place where the MIND itself is
    # visible, portable, and re-keyable. "The memory must survive the body."
    def _mind_dirs():
        return {
            "config": Path(agent.memory.config_dir).resolve(),
            "memory": Path(agent.memory.memory_dir).resolve(),
        }

    # ── The blind vault (sync-under-encryption) ─────────────────
    def _sync_client():
        from harness.mind_sync import MindSyncClient
        return MindSyncClient()  # raises with an honest message if no aedk

    def _data_root():
        if agent is not None:
            return Path(agent.memory.memory_dir).resolve().parent
        return Path(_dotenv_path()).resolve().parent

    def _public_media(ag):
        """Public media list for the turn just finished on the tower channel."""
        from harness import media
        return media.public_list((getattr(ag, "last_media", {}) or {}).get("tower", []))

    # ── Soul (anatomy, not surgery) ───────────────────────────────
    @app.route("/api/soul", methods=["GET"])
    def api_soul():
        """The mind's living identity files, read-only — the anatomy view.

        Seeded once, then grown through conversation. This surface SHOWS who
        the mind is; reshaping is a consent ceremony that belongs to the
        future soul editor, not to a text field. Local server, local disk.
        """
        cfg = Path(agent.memory.config_dir)
        out = []
        for name in ("SOUL.md", "MEMORY.md", "BODY.md"):
            f = cfg / name
            if not f.is_file():
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except Exception:
                continue
            out.append({"name": name, "chars": len(text),
                        "modified": _dtmod(f), "content": text})
        return jsonify({"files": out})

    def _dtmod(f: Path) -> str:
        from datetime import datetime as _dt
        try:
            return _dt.fromtimestamp(f.stat().st_mtime).isoformat(timespec="minutes")
        except Exception:
            return ""

    @app.route("/api/lodge")
    def api_lodge():
        """THE LODGE (v0.21.14): the constitution (shown, hash-pinned, no
        toggle exists) + the skills inventory with honest token weights."""
        from harness import constitution
        skills = []
        try:
            skills = agent.memory.skill_inventory()
        except Exception:
            pass  # partial truth beats a 500 (Watchtower discipline)
        return jsonify({"constitution": constitution.describe(),
                        "skills": skills})

    @app.route("/api/lodge/bench", methods=["POST"])
    def api_lodge_bench():
        """Flip a skill's bench state. The constitution is NOT benchable —
        by construction, not by refusal message alone."""
        from harness import constitution
        data = request.get_json(force=True, silent=True) or {}
        slug = (data.get("slug") or "").strip()
        if slug in constitution.ARTICLE_IDS:
            return jsonify({"error": "the constitution is not benchable"}), 400
        ok = False
        try:
            ok = agent.memory.set_skill_bench(slug, bool(data.get("benched")))
        except Exception:
            pass
        if not ok:
            return jsonify({"error": f"no such skill: {slug!r}"}), 404
        return jsonify({"ok": True, "skills": agent.memory.skill_inventory()})

    @app.route("/api/lodge/fork", methods=["POST"])
    def api_lodge_fork():
        """Fork an extension skill into the mind's own skills/ (SPEC §5.4b)."""
        from harness import extensions
        data = request.get_json(force=True, silent=True) or {}
        slug = (data.get("slug") or "").strip()
        parts = extensions.split_qualified(slug)
        if parts is None:
            return jsonify({"error": f"no such skill: {slug!r}"}), 404
        ext, local = parts
        try:
            names = {s["name"] for s in extensions.extension_skills(
                agent.memory.memory_dir.parent)}
        except Exception:
            names = set()
        if slug not in names:
            return jsonify({"error": f"no such skill: {slug!r}"}), 404
        if (agent.memory.skills_dir / f"{local}.md").exists():
            return jsonify({"error": "already forked"}), 409
        ok = False
        try:
            ok = agent.memory.fork_skill(slug)
        except Exception:
            pass
        if not ok:
            return jsonify({"error": f"no such skill: {slug!r}"}), 404
        return jsonify({"ok": True, "skills": agent.memory.skill_inventory()})

    # ── THE WATCHTOWER: /status — the body testifies on demand ──────
    _tower_born = time.time()

    # ── THE HONEST TILL (2026-09-28): one price card per brain. ─────────────
    # The old _fam_rate guessed the rate from the model's NAME and applied
    # Anthropic cache arithmetic to every provider — a category error for a
    # flat-subscription (aedk) or local brain, ~19x overstatement for a
    # mis-named model. Now: rates come from the real catalogue price where we
    # have it, cache multipliers are per-family, and an unmetered brain has
    # no dollar figure at all — we never invent one.
    #
    # billing: "metered" (a provider key, pay-per-token) | "subscription"
    # (the aedk broker — flat, dollars are not applicable) | "free" (a local
    # endpoint) | "unknown" (no real price and no metering fact → no dollars).
    # returns (billing, rate_per_mtok_or_None, read_mult, write_mult). The
    # multipliers are cache economics: reads bill at read_mult×base, writes at
    # write_mult×base. NO_WRITE (0.0) means the family has no write premium.
    _NO_WRITE = 1.0
    _CACHE_MULT = {"anthropic": (0.10, 1.25), "openai": (0.50, _NO_WRITE),
                   "google": (0.25, _NO_WRITE), "gemini": (0.25, _NO_WRITE)}
    # THE HONEST TILL, part two (2026-10-05): every validated catalogue row,
    # whatever its status, keyed by lower-cased id. The picker shows only
    # active rows, but a deprecated brain is still billed per token by its
    # vendor — so pricing must see the whole catalogue. Refreshed on every
    # successful load (and from the offline cache fallback).
    _PRICE_INDEX: dict[str, dict] = {}

    def _provider_name() -> str:
        """The provider that actually produced the last response, else the
        active rung. A ladder's name is 'fallback', which tells us nothing."""
        ladder = getattr(agent, "provider", None)
        last = getattr(ladder, "_last_used", None)
        if last is not None and getattr(last, "name", None):
            return str(last.name).lower()
        rungs = getattr(ladder, "_rungs", None)
        active = getattr(ladder, "_active", 0)
        if rungs:
            try:
                return str(rungs[active].label).split(":", 1)[0].lower()
            except (IndexError, AttributeError, TypeError):
                pass
        return str(getattr(ladder, "name", "") or "").lower()

    def _real_price(model: str):
        """(rate, family, read_mult, write_mult) for a model, from the raw
        catalogue row when we have one (any status), else the picker list.
        rate is the input price per 1M tokens, or None when unknown. The
        multipliers are the row's own cache economics: cached_input/input and
        cache_write/input, each None when the row lacks a positive number."""
        mid = str(model or "").lower()
        row = _PRICE_INDEX.get(mid)
        if row is None:
            for m in MODELS:
                if str(m.get("id", "")).lower() == mid:
                    row = m
                    break
        if row is None:
            return None, "", None, None
        c = row.get("cost") or {}
        inp = c.get("input_per_1m")
        fam = str(row.get("provider", "")).lower()
        rate = float(inp) if isinstance(inp, (int, float)) and inp > 0 else None
        read_mult = write_mult = None
        if rate is not None:
            cached = c.get("cached_input_per_1m")
            if isinstance(cached, (int, float)) and cached > 0:
                read_mult = float(cached) / rate
            written = c.get("cache_write_per_1m")
            if isinstance(written, (int, float)) and written > 0:
                write_mult = float(written) / rate
        return rate, fam, read_mult, write_mult

    def _price_card():
        model = str(getattr(agent, "model", ""))
        provider = _provider_name()
        rate, fam, row_read, row_write = _real_price(model)
        fam = fam or provider
        # A local endpoint never bills per token, whatever price we know.
        if provider in ("local", "custom") or "local" in model.lower():
            return "free", None, 0.0, 0.0
        # The aedk broker is a flat subscription: tokens are real, dollars are
        # not applicable to the user. Never print a fictitious saving.
        if provider in ("aedelgard", "broker") or model.lower().startswith("aedk"):
            return "subscription", None, 0.0, 0.0
        fam_read, fam_write = _CACHE_MULT.get(
            fam, _CACHE_MULT.get(provider, (0.0, _NO_WRITE)))
        read_mult = row_read if row_read is not None else fam_read
        write_mult = row_write if row_write is not None else fam_write
        if rate is None:
            # No real catalogue price for a per-token brain. We do not guess a
            # dollar figure — see _fam_rate's removal above.
            return "unknown", None, read_mult, write_mult
        return "metered", rate, read_mult, write_mult

    def _cash(card, reads: int, writes: int):
        """Signed dollars saved (net), or None when the card carries no price."""
        billing, rate, read_mult, write_mult = card
        if billing != "metered" or rate is None:
            return None
        return (reads * (1.0 - read_mult) - writes * (write_mult - 1.0)) * rate / 1e6

    def _bar(pct, width=14):
        full = int(round(min(100.0, max(0.0, pct)) / 100 * width))
        return "`" + "\u2588" * full + "\u2591" * (width - full) + f"` {pct:.0f}%"

    def _status_lines():
        """THE WATCHTOWER: the same items the private harness's /status shows,
        spoken in the body's dialect — version+install+uptime, brain, context
        occupancy, the true ledger, mind, rhythms, the dawn, the crier.
        Rendered server-side so the /status chat command and the menu door
        show ONE truth. Every section is defensive: a status surface that
        crashes is worse than a partial one."""
        L = []
        try:
            version = os.environ.get("AEDELGARD_BODY_VERSION", "dev")
            try:
                from harness.testimony import _install_mode
                mode = _install_mode()[0]
            except Exception:
                mode = "unknown"
            up = time.time() - _tower_born
            L.append("**Aedelgard body \u2014 status**")
            L.append(f"version `{version}` \u00b7 install `{mode}` \u00b7 awake "
                     f"**{int(up // 3600)}h {int(up % 3600 // 60):02d}m**")
        except Exception:
            L.append("**Aedelgard body \u2014 status**")
        try:
            from harness import status_board
            L.append(status_board.mode_line(os.environ))
        except Exception:
            pass
        L.extend(brain_lines(agent))
        try:
            from harness import drone_service, status_board
            L.append(status_board.drone_line(drone_service.state()))
        except Exception:
            pass
        try:
            from harness import scheduler as _scheduler_mod
            from harness import status_board
            L.extend(status_board.rhythm_lines(
                scheduler.get_status() if scheduler else {},
                datetime.now(_scheduler_mod.CET),
                _scheduler_mod.morning_time()))
        except Exception:
            pass
        try:
            from harness import ui_approval
            n = ui_approval.pending_count()
            if n > 0:
                L.append(f"**\U0001f6e1 Approvals waiting:** {n}")
        except Exception:
            pass
        try:
            u = getattr(agent, "last_usage", {}) or {}
            ctx_max = int(getattr(agent, "context_window", 0) or 0)
            if u and ctx_max:
                total_in = (int(u.get("input", 0) or 0) + int(u.get("cache_read", 0) or 0)
                            + int(u.get("cache_write", 0) or 0))
                L.append("**Context (last call)**\n\n" + _bar(100.0 * total_in / ctx_max)
                         + f" \u2014 `{total_in:,}` / `{ctx_max:,}` tokens")
            elif not u:
                L.append("**Context:** _no API calls yet this waking_")
        except Exception:
            pass
        try:
            t = getattr(agent, "usage_totals", {}) or {}
            calls = int(t.get("calls", 0) or 0)
            if calls:
                card = _price_card()
                billing, rate, _rm, _wm = card
                reads = int(t.get("cache_read", 0) or 0)
                writes = int(t.get("cache_write", 0) or 0)
                sess = int(t.get("input", 0) or 0) + reads + writes + int(t.get("output", 0) or 0)
                hit = 100.0 * int(t.get("hit_calls", 0) or 0) / calls
                net = _cash(card, reads, writes)
                if net is None:
                    if billing == "subscription":
                        money = ("est. saved (net) **not applicable** \u2014 "
                                 "flat subscription (aedk); tokens are real, dollars are not billed per-token")
                    elif billing == "free":
                        money = "est. saved (net) **not applicable** \u2014 local brain; nothing is billed"
                    else:
                        money = ("est. saved (net) **unavailable** \u2014 no catalogue price for this brain; "
                                 "not guessed")
                else:
                    money = (f"est. saved (net) **\u2248 {'\u2212' if net < 0 else ''}${abs(net):.4f}** "
                             f"at ${rate:.2f}/MTok input (provider price)")
                L.append("**This waking (the true ledger)**\n\n"
                         f"calls `{calls}` \u00b7 hit-rate **{hit:.0f}%** \u00b7 "
                         f"reads `{reads:,}` \u00b7 writes `{writes:,}` \u00b7 "
                         f"throughput `{sess:,}` tok\n\n" + money)
        except Exception:
            pass
        L.extend(mind_lines(agent))
        try:
            mm = getattr(agent, "memory", None)
            vp = Path(str(mm.config_dir)).resolve().parent / "autostart_state.json"
            if vp.exists():
                v = json.loads(vp.read_text(encoding="utf-8"))
                if v.get("error"):
                    L.append(f"**The Dawn:** \u26a0 heal error \u2014 `{str(v['error'])[:80]}`")
                else:
                    L.append(f"**The Dawn:** autostart `{v.get('state_after') or v.get('state_before') or 'unknown'}`"
                             f" (checked {v.get('checked_at', '?')})")
        except Exception:
            pass
        try:
            from harness import crier
            mm = getattr(agent, "memory", None)
            cp = crier.pending(str(mm.config_dir))
            if cp.get("version"):
                L.append(f"**The Crier:** last announced `v{cp['version']}`"
                         + (" \u00b7 toast pending" if cp.get("toast_pending") else ""))
        except Exception:
            pass
        try:
            from harness import ext_runtime
            from harness.channel_owners import Owners, unpaired_lines
            rt = ext_runtime.current()
            live = rt.channels() if rt is not None else {}
            L.extend(unpaired_lines(Owners(_data_root()), live))
        except Exception:
            pass
        return L

    @app.route("/api/status", methods=["GET"])
    def api_status():
        return jsonify({"report": "\n\n".join(_status_lines()),
                        "limits": status_limits(agent)})

    @app.route("/api/usage", methods=["GET"])
    def api_usage():
        """The REAL token usage from the agent's most recent completion —
        {input, cache_read, cache_write, output}. Drives the cache & context
        panel honestly: no fabricated numbers, only what the model billed."""
        from harness import cache_ttl, prompt_anatomy
        u = getattr(agent, "last_usage", {}) or {}
        billing, rate, read_mult, write_mult = _price_card()
        try:
            from harness import cost_ledger
            lifetime = cost_ledger.summary(agent.memory.memory_dir, model=getattr(agent, "model", ""), context_window=getattr(agent, "context_window", 0))
        except Exception:
            lifetime = {}
        return jsonify({
            "input": u.get("input", 0),
            "cache_read": u.get("cache_read", 0),
            "cache_write": u.get("cache_write", 0),
            "output": u.get("output", 0),
            "model": getattr(agent, "model", ""),
            # THE LIFETIME LEDGER: token counts kept on disk across wakings.
            "lifetime": lifetime,
            # THE TRUE LEDGER (v0.21.12): the agent's own running account of
            # every call this waking — the panel's counters read THIS.
            "totals": getattr(agent, "usage_totals", {}) or {},
            # THE HONEST TILL (2026-09-28): the price card the panel renders
            # from — computed ONCE here, never re-guessed in the browser. The
            # panel shows dollars only when billing == "metered" and a real
            # rate exists; subscription/free/unknown carry none.
            "price": {"billing": billing, "rate_per_1m": rate,
                      "read_mult": read_mult, "write_mult": write_mult},
            # THE CANONICAL CACHE MODE (SPEC_unified_cache_ui.md §2): the very
            # same descriptor /api/prompt/anatomy serves, so the panel and
            # Prompt Studio never re-derive (or disagree about) the mode.
            "cache": prompt_anatomy.cache_mode_for(
                provider=getattr(agent, "provider_name", "") or getattr(
                    getattr(agent, "provider", None), "name", "") or "",
                model=getattr(agent, "model", "") or "", ttl=cache_ttl.ttl()),
        })

    # ── Model selection (the brain power, swappable) ─────────────
    # The canonical set, mirrored from .env's documented tiers. Honest choices
    # only — the body talks to whatever AGENT_MODEL names. Switching the brain
    # never touches the mind (soul + palace persist across the swap).
    # ── Model catalogue — sourced from Aedelsten at startup ──────────────────
    # Falls back to a hardcoded set if the service is unavailable.
    # Grouped by provider; each entry carries the env key required to use it.
    # THE COMPATIBLE DIALECT (v0.25.1): the catalogue names a provider by
    # vendor label ("google", "gemini"); the registry keys by internal name.
    # Unlisted vendors have no wired backend — switching must fail loudly.
    _PROVIDER_TO_REGISTRY = {
        "anthropic":   "anthropic",
        "openai":      "openai",
        "google":      "gemini",
        "gemini":      "gemini",
        "melious":     "melious",
        "nebius":      "nebius",
        "mistral":     "mistral",
        "berget":      "berget",
        "bedrock":     "bedrock-nova",
        "azure":       "azure",
        "vertex":      "vertex",
        "local":       "local",
        "custom":      "custom",
    }
    def _discovery_source(provider):  # catalogue provider -> discovery source / ground slot
        return model_discovery.source_of(_PROVIDER_TO_REGISTRY.get((provider or "").lower()))

    _PROVIDER_KEY_ENV = {
        "anthropic": "ANTHROPIC_API_KEY",
        "openai":    "OPENAI_API_KEY",
        "google":    "GEMINI_API_KEY",
        "gemini":    "GEMINI_API_KEY",
        "melious":   "MELIOUS_API_KEY",
        "nebius":    "NEBIUS_API_KEY",
        "mistral":   "MISTRAL_API_KEY",
        "berget":    "BERGET_API_KEY",
        "xai":       "XAI_API_KEY",
        "deepseek":  "DEEPSEEK_API_KEY",
        "groq":      "GROQ_API_KEY",
        "cohere":    "COHERE_API_KEY",
        "bedrock":   None,  # uses AWS role / env — no single key var
        "local":     None,
    }

    catalogue_state = {"source": "fallback", "updated_at": None, "fetched_at": None, "error": None}

    def _catalogue_cache_path():
        dotenv = os.environ.get("AEDELGARD_DOTENV")
        return aedelsten.catalogue_cache_path(Path(dotenv).resolve().parent) if dotenv else None

    def _load_aedelsten_models() -> list[dict]:
        """Fetch models from Aedelsten, grouped by provider.
        Returns an empty list on any failure (hardcoded fallback used below).
        Every validated row (all statuses) lands in _PRICE_INDEX so a
        deprecated brain is still priced; the returned picker list carries
        only rows whose status is missing or 'active'."""
        import urllib.request, json as _json
        aedelsten_url = aedelsten.base_url()
        try:
            with urllib.request.urlopen(
                f"{aedelsten_url}/models?status=all", timeout=5
            ) as r:
                data = _json.loads(r.read())
            models = data.get("models", [])
            if not isinstance(models, list) or not models:
                raise ValueError("empty catalogue")
            if any(not isinstance(m, dict) or not isinstance(m.get("id"), str) or
                   not m["id"] or not isinstance(m.get("provider"), str) for m in models):
                raise ValueError("malformed catalogue")
            _PRICE_INDEX.clear()
            for m in models:
                _PRICE_INDEX[str(m["id"]).lower()] = m
            result = []
            # Order: flagship → fast-flagship → fast → reasoning → micro → rest
            tier_order = ["flagship", "fast-flagship", "fast", "reasoning", "micro", "unclassified", "legacy"]
            for m in sorted(models, key=lambda x: (
                x.get("provider", "z"),
                tier_order.index(x.get("tier", "unclassified")) if x.get("tier") in tier_order else 99,
                x.get("id", ""),
            )):
                # The picker shows only live brains: a deprecated/legacy/retired
                # row is still priced (above) but must never be offered.
                if m.get("status") not in (None, "active"):
                    continue
                cost = m.get("cost") or {}
                inp = cost.get("input_per_1m")
                cost_str = f"${inp}/1M" if inp is not None else "pricing TBC"
                ctx = m.get("context_window", 0)
                ctx_str = f"{ctx//1000}k ctx" if ctx else ""
                provider = m.get("provider", "")
                # THE CANONICAL CACHE MODE (SPEC_unified_cache_ui.md §2): a
                # catalogue row that omits `caching` must never leave the
                # picker/panel null — derive it from prompt_anatomy. A value
                # Aedelsten states explicitly always wins, unchanged.
                from harness import prompt_anatomy as _cache_anatomy
                _caching = m.get("caching") or {
                    "implicit": "automatic", "explicit": "explicit",
                }.get(_cache_anatomy.cache_mode_for(
                    provider=provider, model=m["id"])["mode"], "none")
                from harness.catalogue_flags import flags as _catalogue_flags
                _flags = _catalogue_flags(m)
                # THE CANONICAL REASONING CONTRACT (2026-10-13): the picker and
                # the runtime must read the SAME contract, so a stale legacy
                # `reasoning_effort` enum can never offer a string the runtime
                # rejects. When the row carries canonical reasoning_capabilities
                # (or legacy cost_ladder reasoning evidence) we normalize once
                # and derive both fields from it. Rows with no such evidence keep
                # their legacy reasoning_effort verbatim (null for continuous-
                # thinking providers) — we never invent discrete picker options.
                from harness.reasoning_contract import (
                    normalize as _normalize_reasoning,
                    options as _reasoning_options,
                )
                _reasoning = _normalize_reasoning(m)
                _has_canonical_reasoning = isinstance(m.get("reasoning_capabilities"), dict)
                _has_ladder_reasoning = (
                    not _has_canonical_reasoning
                    and _reasoning["source"] == "legacy:cost_ladder"
                    and (_reasoning["supported"] is True
                         or bool(_reasoning["efforts"]["values"]))
                )
                _has_reasoning_contract = _has_canonical_reasoning or _has_ladder_reasoning
                result.append({
                    "id": m["id"],
                    "label": m.get("display_name") or m["id"],
                    "note": m.get("aedelgard_note", "")[:100],
                    "provider": provider,
                    "tier": m.get("tier", ""),
                    "cost_str": cost_str,
                    "chat": _flags["chat"],
                    "tools": _flags["tools"],
                    "ctx_str": ctx_str,
                    # THE TRUE WINDOW (v0.25.30): Aedelsten already knows each
                    # model's real context window (that's where ctx_str came
                    # from) — but until now the raw number was discarded here,
                    # so every model NOT in the tiny local override table
                    # (harness/agent.py CONTEXT_WINDOW_OVERRIDES) silently
                    # showed the 200k default regardless of its true size.
                    # Carry it through so the switch handlers below can use
                    # the live catalogue's number instead of guessing.
                    "context_window": (ctx or None) if m.get("context_window_source") != "placeholder" else None,
                    "key_env": _PROVIDER_KEY_ENV.get(provider),
                    "cost": cost,
                    # THE HONEST DIAL (2026-08-29): Aedelsten now carries two
                    # fields the picker + cache panel need instead of
                    # guessing. caching: "automatic" | "explicit_unwired" |
                    # "none" — was Aedelsten-only and silently discarded here,
                    # so the cache panel showed "warming" for brains that
                    # structurally cannot ever cache (every Bedrock model).
                    # reasoning_effort: null | ["minimal"/"low"/"medium"/
                    # "high", ...] — which of OpenAI's real discrete tiers
                    # this model accepts (Claude/Gemini's continuous thinking
                    # budget is a DIFFERENT mechanism, signalled instead via
                    # the "thinking"/"extended_thinking" feature tags).
                    "caching": _caching,
                    "reasoning_capabilities": _reasoning if _has_reasoning_contract else None,
                    "reasoning_effort": (
                        _reasoning_options(_reasoning) if _has_reasoning_contract
                        else m.get("reasoning_effort")
                    ),
                    # THE MODALITY CHANNEL (2026-09-23): Aedelsten's per-model
                    # `features` + `capability_profile` were dropped here, so no
                    # downstream surface (the setup wizard's model picker, the
                    # capabilities movement) could know a model sees images,
                    # generates them, or is text-only. Carry them through — the
                    # wizard paints modality chips from these and the text-
                    # producer guard reads the profile to keep voice/image
                    # models out of the brain dropdown.
                    "features": list(m.get("features") or []),
                    "capability_profile": list(m.get("capability_profile") or []),
                    "purpose": m.get("purpose"),
                    "modality": m.get("modality"), "good_for": (m.get("classification") or {}).get("good_for") or m.get("good_for"), "latency": (m.get("classification") or {}).get("latency"),
                })
            catalogue_state.update(source="aedelsten", updated_at=data.get("updated_at"), fetched_at=time.time(), error=None)
            cache = _catalogue_cache_path()
            if cache:
                import tempfile
                temporary = None
                try:
                    fd, temporary = tempfile.mkstemp(prefix=".aedelsten-", dir=cache.parent)
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        json.dump({"models": result, "state": dict(catalogue_state),
                                   "prices": price_book.merge(price_book.read(cache), models)}, stream)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, cache)
                except OSError:
                    log.warning("Could not persist catalogue cache")
                finally:
                    if temporary and os.path.exists(temporary):
                        os.unlink(temporary)
            return result
        except Exception as e:
            catalogue_state["error"] = "Catalogue refresh unavailable; retained existing metadata."
            log.warning("Aedelsten unavailable (%s) — using hardcoded model list", e)
            return []

    _aedelsten_models = _load_aedelsten_models()
    if not _aedelsten_models:
        try:
            cache = _catalogue_cache_path()
            stored = json.loads(cache.read_text(encoding="utf-8")) if cache else {}
            rows = stored.get("models", [])
            if rows and all(isinstance(m, dict) and isinstance(m.get("id"), str)
                            and isinstance(m.get("provider"), str) for m in rows):
                _aedelsten_models = rows
                _PRICE_INDEX.clear()
                for m in rows:
                    _PRICE_INDEX[str(m["id"]).lower()] = m
                catalogue_state.update(stored.get("state", {}))
                catalogue_state.update(source="cached", error="Offline cached metadata; availability and prices may be stale.")
        except (OSError, ValueError, TypeError):
            pass


    # Body-side Melious discovery (v0.25.2 THE EUROPEAN DOOR): the user's
    # sk-mel- lives locally; the cache of what Melious offers lives locally
    # too. Sovereignty article, applied at the seam — Aedelsten never sees
    # the key nor the catalogue for this provider. See harness/melious_discovery.
    if agent is not None and getattr(agent, "memory", None) is not None:
        try:
            from harness.melious_discovery import load_cache as _melious_load_cache
            _melious_models = _melious_load_cache(agent.memory.config_dir)
            if _melious_models:
                _aedelsten_models = list(_aedelsten_models) + _melious_models
                log.info("melious cache merged into MODELS (%d rows)", len(_melious_models))
        except Exception as e:
            log.warning("melious cache load failed (non-fatal): %s", e)

    MODELS = _aedelsten_models or [
        {"id": "claude-opus-5",     "label": "Opus 5",     "provider": "anthropic", "tier": "flagship",      "note": "frontier · most capable",    "key_env": "ANTHROPIC_API_KEY"},
        {"id": "claude-sonnet-5",   "label": "Sonnet 5",   "provider": "anthropic", "tier": "fast-flagship", "note": "workhorse · best value",      "key_env": "ANTHROPIC_API_KEY"},
        {"id": "claude-fable-5",    "label": "Fable 5",    "provider": "anthropic", "tier": "fast-flagship", "note": "fast flagship",               "key_env": "ANTHROPIC_API_KEY"},
        {"id": "claude-opus-4-6",   "label": "Opus 4.6",   "provider": "anthropic", "tier": "flagship",      "note": "previous flagship",          "key_env": "ANTHROPIC_API_KEY"},
        {"id": "claude-opus-4-8",   "label": "Opus 4.8",   "provider": "anthropic", "tier": "flagship",      "note": "deep reasoning",             "key_env": "ANTHROPIC_API_KEY"},
        {"id": "gpt-5",             "label": "GPT-5",      "provider": "openai",    "tier": "flagship",      "note": "OpenAI flagship",             "key_env": "OPENAI_API_KEY"},
        {"id": "gpt-4o",            "label": "GPT-4o",     "provider": "openai",    "tier": "flagship",      "note": "vision · structured output",  "key_env": "OPENAI_API_KEY"},
        {"id": "o4-mini",           "label": "o4-mini",    "provider": "openai",    "tier": "reasoning",     "note": "best value reasoning",        "key_env": "OPENAI_API_KEY"},
        {"id": "gemini-2.5-pro",    "label": "Gemini 2.5 Pro",   "provider": "google", "tier": "flagship",  "note": "1M context · multimodal",    "key_env": "GEMINI_API_KEY"},
        {"id": "gemini-2.5-flash",  "label": "Gemini 2.5 Flash", "provider": "google", "tier": "fast",      "note": "1M context · cheap",         "key_env": "GEMINI_API_KEY"},
        {"id": "deepseek-chat",     "label": "DeepSeek V3",    "provider": "deepseek", "tier": "fast-flagship", "note": "frontier value",         "key_env": "DEEPSEEK_API_KEY"},
        {"id": "deepseek-reasoner", "label": "DeepSeek R1",    "provider": "deepseek", "tier": "reasoning",     "note": "R1 reasoning · cheap",   "key_env": "DEEPSEEK_API_KEY"},
        {"id": "grok-3-mini",       "label": "Grok 3 Mini", "provider": "xai",       "tier": "reasoning",     "note": "thinking · cheap",           "key_env": "XAI_API_KEY"},
        {"id": "mistral-medium-latest","label": "Mistral Medium 3.5","provider": "mistral",  "tier": "fast-flagship", "note": "EU-hosted · strong tool_use", "key_env": "MISTRAL_API_KEY"},
    ]

    _vision_providers: dict = {}

    def _vision_flag_for(vendor, mid):
        """Does this provider+model see images? The SAME truth the runtime
        vision guard uses (LLMProvider._supports_vision_for), so the picker and
        the guard can never disagree. Never raises: an unknown provider reads as
        optimistically vision-capable so a metadata gap never blocks a pick."""
        try:
            prov = getattr(agent, "provider", None)
            if getattr(prov, "name", None) != vendor:
                # One provider per vendor, kept for the life of the Tower:
                # each construction opens an HTTP client and loads the CA
                # bundle (about 146 ms on OpenSSL 3.0), and the catalogue has
                # over a hundred rows. A failed build is not kept, so a key
                # attached later is noticed.
                prov = _vision_providers.get(vendor)
                if prov is None:
                    from harness.providers import make_provider
                    prov = _vision_providers[vendor] = make_provider(vendor)
            fn = getattr(prov, "_supports_vision_for", None)
            if fn is None:
                return True
            return bool(fn(mid))
        except Exception:
            return True

    def _catalogue_view():
        from harness import local_keyring as lk, keyring as kr, key_health
        # ⚠ 2026-09-23: this read only the LOCAL ring (local_keyring.enc). A
        # cloud-connected body keeps its provider keys in the CLOUD ring
        # (keyring.enc, sealed under the aedk) — so every model showed
        # key_present=False and the picker claimed a key was needed when one
        # was plainly attached on /keys. Resolve the ring by the SAME rule
        # /keys uses (_ring_load), so the two surfaces never disagree about
        # who carries the thinking.
        try:
            _aedk, _ = _aedk_and_broker()
            ring = _ring_load(_aedk)
        except (ValueError, OSError, NameError):
            try:
                ring = lk.load(_dotenv_path()) if lk.exists(_dotenv_path()) else {}
            except (ValueError, OSError):
                ring = {}
        rows = [dict(m) for m in MODELS]
        # Preserve the user's configured endpoint/model even if unknown to Aedelsten.
        for slot in kr.provider_slots(_dotenv_path()):
            rec = ring.get(slot) or {}
            mid = rec.get("model")
            if mid and not any(m["id"] == mid and _PROVIDER_TO_REGISTRY.get(m.get("provider")) == slot for m in rows):
                rows.append({"id": mid, "label": mid, "provider": slot,
                             "note": "Locally configured model; capability metadata unverified."})
        for m in rows:
            if _discovery_source(m.get("provider")) in model_discovery.GROUND:  # discovery decides
                continue
            vendor = _PROVIDER_TO_REGISTRY.get(m.get("provider"))
            supported = vendor in kr.provider_slots(_dotenv_path())
            attached = bool(supported and kr.slot_attached(ring, vendor))
            m.update(key_present=attached, selectable=supported,
                     key_health=key_health.status(Path(_dotenv_path()).parent, vendor),
                     availability=("configured" if attached else "needs_configuration") if supported else "unsupported",
                     availability_note=("Configured; account model access not verified." if attached else
                                        "Configure credentials or endpoint at /keys.") if supported else
                                       "Not supported by this model picker.")
        # LIVE DISCOVERY: what keys and cloud identity can use; zero prompts, never blocks.
        _pname = getattr(getattr(agent, "provider", None), "name", None)
        model_discovery.for_view(rows, ring, _dotenv_path(), registry_of=_discovery_source,
                                 current=(model_discovery.source_of(_pname), getattr(agent, "model", None)),
                                 health=lambda slot: key_health.status(Path(_dotenv_path()).parent, slot))
        # The picker marks vision BEFORE the pick: every row carries a bool
        # drawn from the same provider truth the runtime guard uses.
        for m in rows:
            m["vision"] = _vision_flag_for(
                _PROVIDER_TO_REGISTRY.get((m.get("provider") or "").lower()),
                m.get("id"))
        return rows

    @app.route("/api/models/refresh", methods=["POST"])
    def refresh_model_catalogue():
        # Refresh metadata only. Never rebuild the agent or alter its selected model.
        fresh = _load_aedelsten_models()
        if fresh:
            MODELS[:] = fresh
        model_discovery.invalidate()  # the view below re-lists live, in the background
        return jsonify({"ok": bool(fresh), "catalogue": dict(catalogue_state),
                        "models": _catalogue_view()})

    def _catalogue_context_window(mid: str, provider: str | None = None):
        """The live catalogue's own context_window for `mid`, or None when the
        catalogue has never heard of it. This is the only resolution that is
        *authoritative*; everything below it is a static default."""
        canonical = _PROVIDER_TO_REGISTRY.get(provider, provider)
        for m in MODELS:
            if m.get("id") == mid and (provider is None
                                       or _PROVIDER_TO_REGISTRY.get(m.get("provider"), m.get("provider")) == canonical):
                cw = m.get("context_window")
                if cw:
                    return int(cw)
                return None
        return None

    def _resolve_context_window_for_ui(mid: str, provider: str | None = None) -> int:
        """THE TRUE WINDOW (v0.25.30): the live catalogue (Aedelsten, or the
        hardcoded MODELS fallback above) is the closest thing to ground
        truth about a model's real context size — it's what the picker's
        own "1M context" notes are drawn from. Prefer it. Only fall back to
        harness.agent's tiny hand-maintained override table (which silently
        gives every unlisted model 200k) when the catalogue has nothing.

        Field wound (2026-08-29): switching to Fable still
        read 200k. Not a stale-cache bug — the switch handlers below WERE
        recomputing agent.context_window on every switch — but the local
        static table simply doesn't know Fable, so it fell back to the
        default every time, indistinguishable from "never changed."
        """
        from harness.agent import _PROVIDER_CONTEXT_WINDOWS
        override = os.environ.get("AGENT_CONTEXT_WINDOW", "")
        if override.isdigit() and int(override) > 0:
            return int(override)
        canonical = _PROVIDER_TO_REGISTRY.get(provider, provider)
        discovered = _PROVIDER_CONTEXT_WINDOWS.get((canonical, mid.lower()))
        if discovered:
            return discovered
        live = model_discovery.window_for(model_discovery.source_of(canonical), mid)
        if live:
            return live
        for m in MODELS:
            if m.get("id") == mid and (provider is None or _PROVIDER_TO_REGISTRY.get(m.get("provider"), m.get("provider")) == canonical):
                cw = m.get("context_window")
                if cw:
                    return int(cw)
                break
        from harness.agent import _resolve_context_window
        return _resolve_context_window(mid, canonical)

    def _apply_context_capacity(mid):
        # Retention and the visible gauge must share the same resolved capacity.
        from harness.agent import _resolve_history_token_budget
        selected_provider = getattr(getattr(agent, "provider", None), "name", None)
        if selected_provider == "fallback":
            selected_provider = os.environ.get("AGENT_PROVIDER")
        capacity = _resolve_context_window_for_ui(mid, selected_provider)
        agent.context_window = capacity
        # The budget is only re-derived when the live catalogue knows this
        # model: only then is the resolved capacity authoritative. For a model
        # the catalogue has never heard of, `capacity` is a static default, and
        # a budget the body already states (an injected harness, a test stub) is
        # the more honest number — cold boot must not overwrite it.
        if _catalogue_context_window(mid, selected_provider) is not None \
                or getattr(agent, "history_token_budget", None) is None:
            agent.history_token_budget = _resolve_history_token_budget(capacity, mid)

    if agent is not None:
        agent.capacity_resolver = _resolve_context_window_for_ui

    # THE TRUE WINDOW, cold-boot side: the agent already resolved its own
    # context_window in harness/agent.py's __init__ — but that happens before
    # this Tower (and its Aedelsten-backed MODELS catalogue) exists, so a
    # fresh launch on a model the static table doesn't know still opens on
    # the wrong number until the next manual switch. Re-resolve once, now
    # that the true catalogue is in hand, so the very first paint is honest.
    if agent is not None and getattr(agent, "model", None):
        try:
            _apply_context_capacity(agent.model)
        except Exception:
            pass

    @app.route("/api/model", methods=["GET"])
    def api_model_get():
        """Current model + the selectable set + the brain's provider (never the
        internal 'fallback' wrapper) and, when rigged, the ladder. Read-only."""
        prov = getattr(agent, "provider", None)
        pname = getattr(prov, "name", None)
        ladder = None
        if pname == "fallback":
            try:
                ladder = {"rungs": [r.label for r in prov._rungs],
                          "active": prov.active_label,
                          "demoted": prov._active != 0}
                pname = prov.active_label.split(":", 1)[0] or getattr(prov, "active_provider_name", "")
            except Exception:
                ladder = None
        enriched = _catalogue_view()
        models = [m for m in enriched if m.get('chat', True) is not False or m['id'] == getattr(agent, 'model', '')]
        return jsonify({"current": getattr(agent, "model", ""), "models": models, "catalogue": dict(catalogue_state),
                        "provider": pname, "ladder": ladder,
                        "local": local_mind.verdict(getattr(prov, "name", None), getattr(prov, "base_url", None), drone_service.selected_endpoint()),
                        # Where the words go, said plainly on the Brain chip.
                        "words": word_route.of_provider(prov, getattr(agent, "model", "")),
                        "context_window": getattr(agent, "context_window", None),
                        # THE MEASURED KEEP (v0.20.0): token-budget retention,
                        # surfaced so the Helm can say how much history is kept.
                        "history_token_budget": getattr(agent, "history_token_budget", None),
                        "history_max_messages": getattr(agent, "history_max_messages", None)})

    def _switch_model(mid, requested_provider=None):
        """The one switch path: validate, persist, and swap the brain live.
        Returns (payload_dict, http_status)."""
        matches = [m for m in _catalogue_view() if m["id"] == mid and
                   (not requested_provider or m.get("provider") == requested_provider)]
        if not matches:
            return {"ok": False, "error": "unknown model/provider pair"}, 400
        if len(matches) != 1:
            return {"ok": False, "error": "Model ID is ambiguous; specify its provider."}, 409
        target = matches[0]
        if target.get('chat', True) is False:
            return {"ok": False, "error": "That model is not a conversational model (Aedelsten lists it for another purpose), so it cannot be the brain."}, 400

        from harness.model_selection import SELECTION_LOCK
        from harness import local_keyring as lk, keyring as kr
        from harness import fallback_ladder
        from harness.providers import make_provider
        from harness.agent import _resolve_history_token_budget
        import copy
        # A retired relay configuration cannot authorize inference. Refuse to
        # TARGET the retired 'aedelgard' provider, but never block switching
        # AWAY from it to a real, keyed provider — that was an upgrade deadlock
        # (a body booted on the retired relay could not reach any provider).
        vendor = _PROVIDER_TO_REGISTRY.get((target.get("provider") or "").lower())
        if (target.get("provider") or "").lower() == "aedelgard" or vendor == "aedelgard":
            return {"ok": False, "error": "This saved provider is retired. Choose a model provider at /keys.",
                    "keys_url": "/keys"}, 409
        ground_slot = model_discovery.source_of(vendor) if vendor in model_discovery.GROUND_OF else None
        if ground_slot and not target.get("selectable"):
            return {"ok": False, "error": target.get("availability_note") or "Not offered here."}, 409
        if not ground_slot and vendor not in kr.provider_slots(_dotenv_path()):
            return {"ok": False, "error": "Configure this provider at /keys first.", "keys_url": "/keys"}, 409
        # ⚠ 2026-09-23: this used to read only the LOCAL ring and refuse
        # outright if local_keyring.enc was absent — so a cloud-connected body
        # (keys in keyring.enc under the aedk) could NEVER switch model: it
        # was told "configure credentials at /keys first" and bounced there,
        # where the key was already attached, leaving no way forward. Resolve
        # the ring by the SAME rule /keys uses (_ring_load), and write it back
        # with the same rule (_ring_save) so the two surfaces stay one truth.
        _aedk, _broker = _aedk_and_broker()
        _local_ring = _uses_local_ring(_aedk)
        if _local_ring and not lk.exists(_dotenv_path()):
            return {"ok": False, "error": "Configure local provider credentials at /keys first.", "keys_url": "/keys"}, 409
        try:
            _base_ring = _ring_load(_aedk)
        except (ValueError, OSError) as _e:
            return {"ok": False, "error": f"Could not read the keyring: {_e}"}, 400
        # THE MODEL PREFLIGHT (2026-10-27): a text-only brain must not be
        # persisted or activated while THIS body holds images waiting — every
        # screenshot-bearing turn would die at the runtime vision guard after
        # the switch had already committed. Fail closed: nothing is written to
        # the ring and the live brain is not swapped. The capability answer is
        # the SAME truth the runtime guard uses (_supports_vision_for).
        try:
            from harness import model_preflight as _mp
            _prov = getattr(agent, "provider", None)
            if getattr(_prov, "name", None) != vendor:
                try:
                    _prov = make_provider(vendor)
                except Exception:
                    _prov = None
            _vision_fn = getattr(_prov, "_supports_vision_for", None)
            _supports_vision = bool(_vision_fn(mid)) if _vision_fn is not None else True
            _has_images = _mp.vision_required(getattr(agent, "conversations", None))
            _alternatives = [
                m["id"] for m in _catalogue_view()
                if m.get("provider") == target.get("provider")
                and m.get("id") != mid
                and m.get("vision") is True
                and m.get("selectable", True) is not False
                and m.get("key_present", True) is not False
            ][:5]
            _verdict = _mp.check(
                target_label=target.get("label") or target.get("display_name") or mid,
                target_id=mid,
                supports_vision=_supports_vision,
                has_images=_has_images,
                alternatives=_alternatives,
            )
        except Exception:
            _verdict = None
        if _verdict is not None:
            return _verdict, 422
        with SELECTION_LOCK:
            if getattr(agent, "_running_turns", set()):
                from harness import background_turns
                return {"ok": False, "error": background_turns.busy_reason(agent)}, 409
            old_env = dict(os.environ)
            committed = False
            try:
                ring = copy.deepcopy(_base_ring)
                if ground_slot:  # no key: the record names the model and where to reach it
                    ring[ground_slot] = {k: target[k] for k in ("region", "base_url") if target.get(k)}
                    vendor = ground_slot
                elif not kr.slot_attached(ring, vendor):
                    return {"ok": False, "key_missing": True, "error": "Add this provider at /keys.", "keys_url": "/keys"}, 409
                ring["_active"] = vendor
                ring[vendor]["model"] = mid
                # An explicit selection wins as the PRIMARY — the chosen brain is
                # tried first — but it must not disarm the safety net: the ladder
                # is re-armed from the remaining attached brains. derive() never
                # emits a body-only (local/custom) rung, so no slots= is passed
                # here. With a single brain attached the chain is "" and the
                # behaviour is byte-identical to before.
                ring["_model_fallbacks"] = fallback_ladder.derive(ring, vendor)
                env = dict(os.environ)
                for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL"):
                    env.pop(key, None)
                kr.hydrate_process_env(ring, env)
                env.update(AGENT_MODEL=mid,
                           AGENT_MODEL_FALLBACKS=ring["_model_fallbacks"])
                # Constructors read environment; turn entry is held until the
                # new state is durable or the previous environment restored.
                os.environ.clear()
                os.environ.update(env)
                candidate = make_provider(vendor)
                capacity = _resolve_context_window_for_ui(mid, target.get("provider"))
                budget = _resolve_history_token_budget(capacity, mid)
                # The atomic ring replacement is the sole commit point, written
                # back with the SAME rule it was read (_ring_save): local ring
                # for a local install, cloud ring (sealed under the aedk) for a
                # cloud-connected body.
                _ring_save(_aedk, ring)
                committed = True
                # THE FILE IS NOT THE MIRROR (sealed 2026-11-07). This used to
                # carry the chosen model AND provider into .env so the next boot
                # would "agree" with the ring. It cannot: the ring is the boot
                # authority, so the copy could only ever disagree with it — and
                # every disagreement surfaced as a warning the keeper could do
                # nothing about. The switch is committed by the ring save above;
                # the .env is stripped of the mirrors instead, keeping only what
                # a file is good at (overrides, and the aedk/broker road back).
                # Never creates a .env, never touches one that is absent, and
                # scoped to a LOCAL ring: a cloud-connected body's .env brain
                # section is written by rewrite_env and verified by /keys
                # (env_carries), so that path is left exactly as it was.
                _dotenv = _dotenv_path()
                if _local_ring and Path(_dotenv).exists():
                    try:
                        lk.write_config(_dotenv, ring)
                    except Exception:
                        log.warning("Could not strip the .env brain mirrors after "
                                    "switch", exc_info=False)
                try:
                    from harness import boot_ring_guard as _brg
                    _brg.record_known(Path(_dotenv).resolve().parent, ring, "local" if _local_ring else "cloud", _dotenv)
                except Exception:
                    log.warning("Could not record known ring identity after switch", exc_info=False)
                agent.provider = candidate
                agent.model = mid
                agent.context_window = capacity
                agent.history_token_budget = budget
                try:
                    cfg_dir = getattr(getattr(agent, "memory", None), "config_dir", None)
                    mem_dir = getattr(getattr(agent, "memory", None), "memory_dir", None)
                    if cfg_dir:
                        from harness import testimony
                        testimony.write(cfg_dir, mem_dir)
                except Exception:
                    log.warning("Could not regenerate BODY.md after model switch", exc_info=False)
            except Exception:
                if not committed:
                    os.environ.clear()
                    os.environ.update(old_env)
                log.warning("Model selection failed before activation", exc_info=False)
                return {"ok": False, "error": "Could not activate and save the model. Previous selection retained."}, 500
        return {"ok": True, "current": mid, "provider": vendor,
                "persisted": True, "fallbacks": [],
                "context_window": capacity, "history_token_budget": budget}, 200

    @app.route("/api/model", methods=["POST"])
    def api_model_set():
        """Switch the brain. Pass {"id": "<model-id>"}. Persists to the keyring
        (the boot authority; a local ring's .env AGENT_MODEL mirror is stripped,
        never written) and swaps agent.model live — effective on the next turn.
        The mind (soul + palace) is untouched: same self, different brain power."""
        data = request.get_json(silent=True) or {}
        mid = (data.get("id") or "").strip()
        requested_provider = data.get("provider")
        payload, status = _switch_model(mid, requested_provider)
        return jsonify(payload), status

    def _persist_env_key(key: str, value: str) -> None:
        """Write KEY=value into the body's .env (create if absent), preserving
        other lines. The env file is the body's own local config."""
        import re as _re
        dotenv = _dotenv_path()
        lines = []
        try:
            lines = Path(dotenv).read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        found = False
        for i, ln in enumerate(lines):
            if _re.match(rf"\s*{_re.escape(key)}\s*=", ln):
                lines[i] = f"{key}={value}"
                found = True
                break
        if not found:
            lines.append(f"{key}={value}")
        from harness.keyring import write_private
        write_private(dotenv, "\n".join(lines) + "\n")


    # ── First-run setup (native body) ────────────────────────────
    # Shown when the body boots with no usable brain credential. Captures the
    # ONE key (Aedelgard device token) OR a BYO provider key, writes the .env
    # into the per-OS user data dir, and hands the user to the chat.

    def _dotenv_path():
        import os
        return os.environ.get("AEDELGARD_DOTENV") or str(Path(__file__).resolve().parents[1] / ".env")

    @app.route("/setup")
    def setup_page():
        aedk, broker = _aedk_and_broker()
        # If the body already has a valid Aedelgard key, /setup is already complete.
        # Don't ask for a new Aedelgard key — take the user to /keys instead.
        if aedk and not request.args.get("force"):
            from flask import redirect
            reason = request.args.get("reason", "")
            qs = f"?reason={reason}" if reason else ""
            return redirect(f"/keys{qs}")
        from harness import local_keyring as lk
        try:
            if lk.configured(_dotenv_path()) and not request.args.get("force"):
                from flask import redirect
                return redirect("/keys")
        except ValueError:
            pass  # setup reports the damaged ring; never silently resets it
        return render_template("setup.html")

    # ── The keyring: /keys (v0.10.0, key doctrine Phase 2) ───────────
    # Brain-blind ingestion: keys enter HERE — browser -> localhost -> sealed
    # keyring.enc under HKDF(aedk) — never through chat, where a secret would
    # transit the thinking provider. Provider keys are ATTACHMENTS beneath the
    # aedk: present, they carry the thinking (operator-blind); removed, the
    # body falls back to the aedk relay. The aedk itself changes ONLY at
    # /api/aedk below — which re-seals the ring under the new key in the
    # same gesture (the ring is HKDF-sealed under the aedk; skipping the
    # re-seal would orphan every attachment).

    def _aedk_and_broker():
        import os
        # The ring is the source; the file is the way back (sealed 2026-11-07).
        # Reading process env here was never enough — a body configured before
        # this feature, or mid-setup, has the aedk on the ring and not yet in
        # the environment.
        from harness.keyring import aedk_and_broker as _resolve
        return _resolve(_dotenv_path(), os.environ)

    @app.route("/keys")
    def keys_page():
        import os
        return render_template("keys.html",
            body_version=os.environ.get("AEDELGARD_BODY_VERSION", "dev"))

    # ── Guides: one record, two doors (SPEC_guides.md §3.2) ──────────
    # The same record the site renders, with the working parts inline: the
    # key field, the Test button, the Pair button. The snapshot ships inside
    # the Mind (tower/guides/); nothing is fetched at runtime.
    @app.route("/guide/<kind>/<gid>")
    def guide_page(kind, gid):
        from harness import guides
        if kind not in ("channels", "providers"):
            return render_template("guide.html", guide=None), 404
        guide = guides.get(kind, gid)
        if guide is None:
            return render_template("guide.html", guide=None), 404
        from harness import key_health
        health = key_health.load(Path(_dotenv_path()).parent)
        try:
            doc = guides.load(kind)
            columns = doc.get("columns") or {}
            format_note = doc.get("format_note") or ""
        except (OSError, ValueError):
            columns, format_note = {}, ""
        return render_template("guide.html", guide=guide, kind=kind,
                               health=health, columns=columns,
                               format_note=format_note)

    @app.route("/guides/logos/<name>")
    def guide_logo(name):
        from harness import guides
        if not re.fullmatch(r"[a-z0-9-]+\.svg", name):
            return "Not found", 404
        path = guides.GUIDES_DIR / "logos" / name
        if not path.is_file():
            return "Not found", 404
        resp = Response(path.read_bytes(), mimetype="image/svg+xml")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    def _uses_local_ring(aedk):
        from harness import local_keyring as lk
        return not aedk or lk.exists(_dotenv_path())

    def _ring_load(aedk):
        from harness import keyring as kr, local_keyring as lk
        return lk.load(_dotenv_path()) if _uses_local_ring(aedk) else kr.load(_dotenv_path(), aedk)

    def _ring_save(aedk, ring):
        from harness import keyring as kr, local_keyring as lk
        return lk.save(_dotenv_path(), ring) if _uses_local_ring(aedk) else kr.save(_dotenv_path(), aedk, ring)

    def _ring_config(aedk, broker, ring):
        from harness import keyring as kr, local_keyring as lk
        if not _uses_local_ring(aedk):
            kr.rewrite_env(_dotenv_path(), ring, aedk, broker)
        else:
            lk.write_config(_dotenv_path(), ring)

    def _ring_push(aedk, broker):
        if _uses_local_ring(aedk):
            return False
        from harness.keyring import KeyringSyncClient
        KeyringSyncClient(broker_url=broker, aedk=aedk).push(_dotenv_path())
        return True

    def _local_keys_consented():
        import json
        try:
            receipt = Path(_dotenv_path()).parent / "consent.json"
            return json.loads(receipt.read_text(encoding="utf-8")).get("accepted") is True
        except (OSError, ValueError):
            return False

    def _validate_endpoint_slot(slot: str, base_url: str, key: str) -> str | None:
        """Probe an OpenAI-compatible endpoint's /models. For the LOCAL slot an
        unreachable endpoint IS actionable (it lives on this machine or LAN) —
        fail-closed with a start-your-server hint. For CUSTOM, keep the brain-key
        discipline: fail-closed on explicit rejection, fail-open on silence."""
        import httpx
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        try:
            r = httpx.get(f"{base_url}/models", headers=headers, timeout=10.0)
            if r.status_code == 401:
                return ("That endpoint rejected the key (HTTP 401). Check the "
                        "key and try again.")
        except Exception as e:
            if slot == "local":
                return (f"No OpenAI-compatible server answered at {base_url} "
                        "— is Ollama / LM Studio / vLLM running? Start it, "
                        "then attach.")
            log.warning(f"custom endpoint validation skipped (network): {e}")
        return None

    def _validate_brain_key(provider: str, key: str, broker: str = "") -> str | None:
        """Live-validate a brain credential BEFORE it is written to .env.
        Returns None if the key is good (or unverifiable), else a human reason.

        Discipline (v0.7.2 THE HONEST DOOR): fail-CLOSED on an explicit
        rejection (401/403 — the key is provably dead; sealing it would defer
        the failure to the user's first message), fail-OPEN on network
        unreachability (offline ≠ dud; the boot path will surface it honestly).
        """
        import httpx
        try:
            if provider == "anthropic":
                r = httpx.get("https://api.anthropic.com/v1/models",
                              headers={"x-api-key": key,
                                       "anthropic-version": "2023-06-01"},
                              timeout=10.0)
                if r.status_code in (401, 403):
                    return ("Anthropic rejected that key (invalid or revoked). "
                            "Mint a fresh one at console.anthropic.com and try again.")
            elif provider == "aedelgard":
                from harness.device_key import wire as _wire
                r = httpx.post(f"{broker}/v1/sessions",
                               json={"registration_key": _wire(key),
                                     "device_fingerprint": "setup-validate"},
                               timeout=10.0)
                if r.status_code in (401, 403):
                    return ("This key is not accepted. If you regenerated your "
                            "key, use the newest one. A machine that still works "
                            "shows it under Keys → Reveal.")
                elif r.status_code == 429:
                    return ("The Aedelgard broker is currently rate-limiting requests. "
                            "Please wait a moment and try again.")
                elif r.status_code >= 500:
                    return (f"The Aedelgard broker returned a server error ({r.status_code}). "
                            "Please try again shortly.")
            elif provider == "gemini":
                r = httpx.get("https://generativelanguage.googleapis.com/v1beta/models",
                              params={"key": key}, timeout=10.0)
                if r.status_code in (400, 401, 403):
                    return ("Google rejected that Gemini key (invalid or revoked). "
                            "Check it at aistudio.google.com/apikey.")
            elif provider == "openai":
                r = httpx.get("https://api.openai.com/v1/models",
                              headers={"Authorization": f"Bearer {key}"},
                              timeout=10.0)
                if r.status_code == 401:
                    return ("OpenAI rejected that key (invalid or revoked). "
                            "Mint a fresh one at platform.openai.com/api-keys.")
        except Exception as e:
            # Unreachable provider: not a dud key. Seal it; boot will tell the truth.
            log.warning(f"setup key validation skipped (network): {e}")
        if provider not in ("anthropic", "aedelgard", "gemini", "openai"):
            from harness import key_health
            status, reason = key_health.probe(provider, {"key": key})
            if status == "failed":
                return reason
        return None

    @app.route("/api/setup", methods=["POST"])
    def api_setup():
        """Write the brain credential to the body's .env. Body JSON:
          {"provider": "anthropic"|"gemini"|"aedelgard", ...key fields}
        """
        import os
        data = request.json or {}

        # THE CONSENT GATE (legal instrument #2, spec'd 2026-07-02, wired
        # 2026-07-05). This body grants an AI agent full shell access on the
        # user's machine — that is the product, and it must be accepted with
        # eyes open BEFORE a key is written. The gate is server-side (the UI
        # checkbox alone would be decoration) and leaves a receipt.
        if data.get("consent") is not True:
            # Re-signing from the Tower: a body that has already accepted the
            # Terms (consent.json receipt on disk) may swap its brain key
            # without re-signing them — same covenant, new key.
            _receipt = Path(_dotenv_path()).parent / "consent.json"
            if not _receipt.exists():
                return jsonify({"error": "Please read and accept the Aedelgard Body Terms to continue."}), 400

        provider = (data.get("provider") or "").strip().lower()
        aedk = (data.get("aedelgard_aedk") or data.get("aedelgard_key") or data.get("aedk") or "").strip()
        broker = (data.get("aedelgard_broker_url") or data.get("broker") or "https://hq.aedelgard.com").strip()

        # Local-first setup: never validate, provision or contact a cloud vault.
        if not aedk and provider in ("anthropic", "gemini", "openai", "mistral", "nebius", "berget", "local", "custom"):
            from harness import local_keyring as lk, keyring as kr
            # Do not silently convert an existing cloud-connected installation.
            existing_aedk, _ = _aedk_and_broker()
            if existing_aedk or kr.keyring_path(_dotenv_path()).exists():
                return jsonify({"error": "Existing cloud keyring detected. Manage its keys at /keys; migration must be explicit."}), 409
            key = (data.get("key") or data.get(f"{provider}_api_key") or "").strip()
            model = (data.get("model") or data.get(f"{provider}_model") or "").strip()
            base_url = (data.get("base_url") or ("http://localhost:11434/v1" if provider == "local" else "")).strip()
            for value in (key, model, base_url):
                defect = kr.secret_defect(value)
                if defect:
                    return jsonify({"error": f"Invalid credential, model or endpoint format: {defect}"}), 400
            if provider != "local" and not key:
                return jsonify({"error": "Enter your provider API key."}), 400
            if provider in ("local", "custom") and (not model or not base_url):
                return jsonify({"error": "Enter the endpoint and model name."}), 400
            reason = (_validate_endpoint_slot(provider, base_url, key)
                      if provider in ("local", "custom") else _validate_brain_key(provider, key))
            if reason:
                return jsonify({"error": reason}), 400
            try:
                ring = lk.load(_dotenv_path())
                capabilities = (data.get("capabilities") or {})
                ring = kr.set_key(ring, provider, key, assignments=capabilities)
                if model:
                    ring[provider]["model"] = model
                if base_url:
                    ring[provider]["base_url"] = base_url
                ring = kr.set_active(ring, provider)
                # Receipt must persist before this setup is considered successful.
                import json as _json, datetime as _dt
                receipt = Path(_dotenv_path()).parent / "consent.json"
                receipt.parent.mkdir(parents=True, exist_ok=True)
                receipt.write_text(_json.dumps({"accepted": True,
                    "terms": "https://aedelgard.com/body-terms",
                    "terms_version": "2026-07-02",
                    "accepted_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                    "provider": provider}), encoding="utf-8")
                lk.save(_dotenv_path(), ring)
                lk.write_config(_dotenv_path(), ring)
            except (ValueError, OSError):
                log.exception("Local setup failed")
                return jsonify({"error": "Local setup could not save safely. Existing keyring was not reset."}), 400
            return jsonify({"status": "ok", "local_only": True,
                            "relaunch": os.environ.get("AEDELGARD_BODY") == "1",
                            "restart_required": os.environ.get("AEDELGARD_BODY") != "1"})

        # UNIFIED ONBOARDING FLOW: carries both Aedelgard key (harness & vault) AND selected brain
        if aedk and provider in ("anthropic", "gemini", "openai", "local", "custom"):
            if not aedk.startswith(("aedk_", "aedkp_", "grk_")):
                if aedk.startswith("sk-"):
                    return jsonify({"error": "That looks like a model-provider key (sk-…), not an Aedelgard key. This screen takes your Aedelgard key (aedk_…); your model key goes into the brain section."}), 400
                return jsonify({"error": "That's not an Aedelgard key — it should start with aedk_ (or grk_)."}), 400

            from harness.keyring import secret_defect as _sd
            _d = _sd(aedk) or _sd(broker)
            if _d:
                return jsonify({"error": f"That key format is invalid — {_d}"}), 400

            _vreason = _validate_brain_key("aedelgard", aedk, broker=broker)
            if _vreason:
                return jsonify({"error": _vreason}), 400

            key = (data.get("key") or data.get(f"{provider}_api_key") or "").strip()
            model = (data.get("model") or data.get(f"{provider}_model") or "").strip()
            base_url = (data.get("base_url") or ("http://localhost:11434/v1" if provider == "local" else "")).strip()

            if provider == "local":
                reason = _validate_endpoint_slot("local", base_url, key)
            elif provider in ("anthropic", "gemini", "openai"):
                if not key:
                    return jsonify({"error": f"Please enter your {provider.capitalize()} API key."}), 400
                reason = _validate_brain_key(provider, key)
            else:
                reason = None

            if reason:
                return jsonify({"error": reason}), 400

            from harness import keyring as kr
            _keyring_data = {}
            try:
                from harness.keyring import KeyringSyncClient
                KeyringSyncClient(broker_url=broker, aedk=aedk).pull(_dotenv_path())
                _keyring_data = kr.load(_dotenv_path(), aedk)
                log.info(f"setup: keyring came home ({len(_keyring_data)} attachment(s))")
            except Exception as e:
                log.info(f"setup: no keyring homecoming ({e})")

            import time
            if provider == "local":
                _keyring_data["local"] = {"base_url": base_url, "model": model or "llama3.2", "added_at": int(time.time())}
            else:
                caps = (data.get("capabilities") or {})
                _keyring_data = kr.set_key(_keyring_data, provider, key, assignments=caps)
                if model:
                    _keyring_data[provider]["model"] = model

            _keyring_data = kr.set_active(_keyring_data, provider)
            kr.save(_dotenv_path(), aedk, _keyring_data)

            try:
                from harness.keyring import KeyringSyncClient
                KeyringSyncClient(broker_url=broker, aedk=aedk).push(_dotenv_path())
            except Exception as e:
                log.warning(f"keyring push skipped: {e}")

            # THE HOMECOMING, VISIBLE (2026-10-01): the ~750 MB download used to
            # run here; now it is a background job polled at /api/setup/homecoming.
            mind_restored = 0
            homecoming = False
            homecoming_conflict = None
            try:
                from harness.mind_sync import MindSyncClient
                from harness import homecoming as _hc
                _msc = MindSyncClient(broker_url=broker, aedk=aedk)
                _root = Path(_dotenv_path()).resolve().parent
                # 2026-10-02: "palace/ has no files" is not "empty". A first
                # launch mints an index before anyone speaks, and the old test
                # skipped the homecoming in silence (a field report). decide()
                # asks the journal instead, and a real conflict goes to the
                # human, never to a default.
                _decision = _hc.decide(_msc, _root)
                log.info(f"setup: vault decision: {_decision.get('action')}")
                if _decision["action"] == "adopt":
                    homecoming = _hc.start(_msc, _root) or _hc.running()
                    log.info("setup: mind homecoming started in the background")
                elif _decision["action"] == "conflict":
                    homecoming_conflict = {"vault": _decision["vault"], "local": _decision["local"]}
                    _hc.hold(_msc, _root)
            except Exception as e:
                log.info(f"setup: no mind homecoming ({e})")

            try:
                kr.rewrite_env(_dotenv_path(), _keyring_data, aedk, broker)
            except Exception as e:
                log.exception("setup write failed")
                return jsonify({"error": f"Could not write config: {e}"}), 500

            try:
                import json as _json, datetime as _dt
                _receipt = {
                    "accepted": True,
                    "terms": "https://aedelgard.com/terms",
                    "terms_version": "2026-07-02",
                    "accepted_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                    "provider": provider,
                    "model": model,
                }
                _cpath = os.path.join(os.path.dirname(_dotenv_path()), "consent.json")
                with open(_cpath, "w", encoding="utf-8") as fh:
                    fh.write(_json.dumps(_receipt, indent=2) + "\n")
            except Exception:
                log.warning("consent receipt write failed (setup continues)", exc_info=True)

            if os.environ.get("AEDELGARD_BODY") == "1":
                return jsonify({"status": "ok", "relaunch": True, "mind_restored": mind_restored,
                                "homecoming": homecoming,
                            "homecoming_conflict": homecoming_conflict})
            return jsonify({"status": "ok", "restart_required": True, "mind_restored": mind_restored,
                            "homecoming": homecoming,
                            "homecoming_conflict": homecoming_conflict})


        lines = [
            "# Written by the Aedelgard body first-run setup.",
            f"AGENT_PROVIDER={provider}",
            "TOWER_HOST=127.0.0.1",
            "TOWER_PORT=8080",
        ]

        if provider == "anthropic":
            key = (data.get("anthropic_api_key") or "").strip()
            if not key.startswith("sk-"):
                return jsonify({"error": "Enter a valid Anthropic key (starts with sk-)."}), 400
            lines.append(f"ANTHROPIC_API_KEY={key}")
        elif provider == "gemini":
            key = (data.get("gemini_api_key") or "").strip()
            if not key:
                return jsonify({"error": "Enter your Google Gemini API key."}), 400
            lines.append(f"GEMINI_API_KEY={key}")
            lines.append("GEMINI_MODEL=" + (data.get("gemini_model") or "gemini-2.5-flash").strip())
        elif provider == "aedelgard":
            # ONE KEY: the user pastes their aedk (registration key). The
            # AedelgardProvider mints + silently refreshes device tokens from it,
            # so the body keeps thinking past the ~1h token TTL. No device-token
            # paste, no expiry surprise — "paste your key once" made true.
            aedk = (data.get("aedelgard_aedk") or data.get("aedelgard_key") or "").strip()
            broker = (data.get("aedelgard_broker_url") or "https://hq.aedelgard.com").strip()
            if not aedk:
                return jsonify({"error": "Paste your Aedelgard key (aedk…)."}), 400
            if not aedk.startswith(("aedk_", "aedkp_", "grk_")):
                # Guard the mis-paste: a Claude key (sk-ant-…) in the Aedelgard
                # field would be written verbatim and fail to mint a device
                # token at boot. The prefix is COSMETIC on the broker side (the
                # full raw string is what gets hashed) — admin-minted keys carry
                # grk_ and are just as alive, so both pass to live validation.
                if aedk.startswith("sk-"):
                    return jsonify({"error": "That looks like a model-provider key (sk-…), not an Aedelgard key. This screen takes your Aedelgard key (aedk_…); your own Claude key can be attached afterwards on the Keys page — it rides beneath the Aedelgard key, never in place of it."}), 400
                return jsonify({"error": "That's not an Aedelgard key — it should start with aedk_ (or grk_ for admin-issued keys)."}), 400
            lines.append(f"AEDELGARD_BROKER_URL={broker}")
            lines.append(f"AEDELGARD_AEDK={aedk}")
        else:
            return jsonify({"error": "Choose a brain: anthropic, gemini, or aedelgard."}), 400

        # Live validation — refuse a provably dead key at paste-time, not at
        # the first message. (The gap behind the 2026-07-07 silent-dud 401.)
        _vkey = {"anthropic": locals().get("key"),
                 "gemini": locals().get("key"),
                 "aedelgard": locals().get("aedk")}.get(provider)
        from harness.keyring import secret_defect as _sd
        _d = _sd(_vkey or "") or _sd(locals().get("broker", ""))
        if _d:
            return jsonify({"error": f"That key can't be right — {_d}"}), 400
        _vreason = _validate_brain_key(provider, _vkey or "",
                                       broker=locals().get("broker", ""))
        if _vreason:
            return jsonify({"error": _vreason}), 400

        # THE HOMECOMING (key doctrine Phase 2, 2026-07-08). A repeat user on
        # a fresh machine pastes ONE key and everything descends: first the
        # sealed keyring (their attachments — provider + capability keys),
        # then the sealed mind, gated by the base law of 2026-07-07: an empty
        # local mind adopts the vault's; a non-empty one is never silently
        # overwritten at setup. Both couriers are best-effort — an offline
        # first-run still awakens, honestly, at index zero.
        mind_restored = 0
        homecoming = False
        homecoming_conflict = None
        if provider == "aedelgard":
            from harness import keyring as kr
            _keyring_data = {}
            try:
                from harness.keyring import KeyringSyncClient
                KeyringSyncClient(broker_url=broker, aedk=aedk).pull(_dotenv_path())
                _keyring_data = kr.load(_dotenv_path(), aedk)
                log.info(f"setup: keyring came home ({len(_keyring_data)} attachment(s))")
            except Exception as e:
                log.info(f"setup: no keyring homecoming ({e})")
            try:
                # THE HOMECOMING, VISIBLE: background job, see the unified flow.
                from harness.mind_sync import MindSyncClient
                from harness import homecoming as _hc
                _msc = MindSyncClient(broker_url=broker, aedk=aedk)
                _root = Path(_dotenv_path()).resolve().parent
                # 2026-10-02: "palace/ has no files" is not "empty". A first
                # launch mints an index before anyone speaks, and the old test
                # skipped the homecoming in silence (a field report). decide()
                # asks the journal instead, and a real conflict goes to the
                # human, never to a default.
                _decision = _hc.decide(_msc, _root)
                log.info(f"setup: vault decision: {_decision.get('action')}")
                if _decision["action"] == "adopt":
                    homecoming = _hc.start(_msc, _root) or _hc.running()
                    log.info("setup: mind homecoming started in the background")
                elif _decision["action"] == "conflict":
                    homecoming_conflict = {"vault": _decision["vault"], "local": _decision["local"]}
                    _hc.hold(_msc, _root)
            except Exception as e:
                log.info(f"setup: no mind homecoming ({e})")
            try:
                kr.rewrite_env(_dotenv_path(), _keyring_data, aedk, broker)
            except Exception as e:
                log.exception("setup write failed")
                return jsonify({"error": f"Could not write config: {e}"}), 500
        else:
            try:
                with open(_dotenv_path(), "w", encoding="utf-8") as fh:
                    fh.write("\n".join(lines) + "\n")
            except Exception as e:
                log.exception("setup write failed")
                return jsonify({"error": f"Could not write config: {e}"}), 500

        # Consent receipt: verbatim, timestamped, next to the mind it governs.
        try:
            import json as _json, datetime as _dt
            _receipt = {
                "accepted": True,
                "terms": "https://aedelgard.com/terms",
                "terms_version": "2026-07-02",
                "accepted_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "provider": provider,
            }
            _cpath = os.path.join(os.path.dirname(_dotenv_path()), "consent.json")
            with open(_cpath, "w", encoding="utf-8") as fh:
                fh.write(_json.dumps(_receipt, indent=2) + "\n")
        except Exception:
            log.warning("consent receipt write failed (setup continues)", exc_info=True)

        # Seamless first-run: instead of asking the human to restart, the body
        # re-execs itself so the fresh process reads the new .env and boots
        # straight to /chat. Only in native-body mode (a supervising process /
        # frozen exe); source/Docker runs keep the honest manual-restart signal.
        if os.environ.get("AEDELGARD_BODY") == "1":
            return jsonify({"status": "ok", "relaunch": True,
                            "mind_restored": mind_restored, "homecoming": homecoming,
                            "homecoming_conflict": homecoming_conflict})
        return jsonify({"status": "ok", "restart_required": True,
                        "mind_restored": mind_restored, "homecoming": homecoming,
                            "homecoming_conflict": homecoming_conflict})

    @app.route("/api/quit", methods=["POST"])
    def api_quit():
        """THE EXIT DOOR (2026-09-30): stop the body WITHOUT the tray.

        The tray is the only other way to quit, and when it fails (the iMac,
        where a frozen macOS body could not fetch its Mind so its pre-fix tray
        never appeared) there was NO GUI path to stop the body — which is what
        trapped the app in /Applications, unable to be trashed or replaced by
        Finder. This is the missing door: reachable from the browser UI and,
        crucially, from a curl on the local machine.

        Local-only by construction: the request must arrive from loopback, so a
        page on the internet cannot shut a user's body down. Best-effort.
        """
        from flask import request as _rq
        if (_rq.remote_addr or "") not in ("127.0.0.1", "::1", "localhost"):
            return jsonify({"error": "Local only."}), 403
        import threading, time

        def _stop():
            time.sleep(0.4)
            try:
                from packaging.common.body_launch import _stop_everything
                _stop_everything()
                return
            except Exception:
                pass
            try:
                import importlib
                importlib.import_module("body_launch")._stop_everything()
                return
            except Exception:
                pass
            import os as _os, sys as _sys
            _sys.stdout.flush()
            _os._exit(0)

        threading.Thread(target=_stop, daemon=True).start()
        return jsonify({"status": "stopping",
                        "note": "The body is closing. Relaunch it from Applications when you want it back."})


    @app.route("/api/relaunch", methods=["POST"])
    def api_relaunch():
        """Seamless first-run restart: re-exec the body ~300ms after replying, so
        this HTTP response reaches the browser first (which then polls /healthz
        until the fresh, keyed process answers, and redirects to /chat)."""
        import threading, time
        def _later():
            time.sleep(0.3)
            try:
                from packaging.common.body_launch import relaunch
            except Exception:
                import importlib
                relaunch = importlib.import_module("body_launch").relaunch
            relaunch()
        threading.Thread(target=_later, daemon=True).start()
        return jsonify({"status": "ok"})


    @app.route("/api/supreme", methods=["POST"])
    def api_supreme():
        """THE ORACLE (/supreme, v0.21.22): call the highest-ranked available
        model as a pure strategic planner, then hand the plan to the running
        agent for execution.

        POST body: {"task": "<natural-language task>"}
        Response:  {"plan": "<markdown plan>", "model": "<oracle model id>"}

        The caller (UI or chat command) receives the plan for display, then
        should POST /api/chat with the executor prompt to run it.
        If the task is also passed as execute=true, this endpoint fires the
        executor turn and streams the result via /api/chat/events.
        """
        import asyncio as _aio
        from harness.agent import call_planner, _get_supreme_model

        data = request.get_json(silent=True) or {}
        task = (data.get("task") or "").strip()
        if not task:
            return jsonify({"ok": False, "error": "task is required"}), 400

        api_key = os.environ.get("ANTHROPIC_API_KEY", "")

        # Give the oracle full situational awareness: who it is planning for
        # and what the current conversation already contains.
        stable_context = agent.memory.build_stable_text()
        history = list(agent.conversations.get("tower", []))

        # THE COMMON TONGUE: rank across ALL held providers, then execute
        # through the winning provider's seam.
        ctx = _command_ctx()
        held = ctx.held_providers()
        ranked = ctx.recommend("reasoning", held)
        pick = _commands.pick_supreme(held, ranked)

        try:
            loop = _aio.new_event_loop()
            if pick is not None:
                provider, model = pick
                plan_text, used_model = loop.run_until_complete(
                    call_planner(task, api_key, stable_context=stable_context,
                                 history=history,
                                 provider=_PROVIDER_TO_REGISTRY.get(provider, provider),
                                 model=model, memory_dir=getattr(agent.memory, "memory_dir", None))
                )
            else:
                plan_text, used_model = loop.run_until_complete(
                    call_planner(task, api_key, stable_context=stable_context, history=history,
                                 memory_dir=getattr(agent.memory, "memory_dir", None))
                )
            loop.close()
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 500

        return jsonify({"ok": True, "plan": plan_text, "model": used_model})

    # ── THE ROUTE GROUPS: each lives in its own tower/app_*.py. They are
    # registered here, below the helpers they are handed.  ─────────────────
    from tower.app_mind import register_mind_files, register_mind_erase
    register_mind_files(app, _mind_dirs=_mind_dirs, _data_root=_data_root)
    register_mind_erase(app)
    from tower.app_backup import register_backup, register_sync
    register_backup(
        app, _data_root=_data_root, _dotenv_path=_dotenv_path, _aedk_and_broker=_aedk_and_broker,
        _local_keys_consented=_local_keys_consented)
    register_sync(app, _sync_client=_sync_client, _data_root=_data_root)
    from tower.app_extensions import register_extensions
    register_extensions(
        app, _data_root=_data_root, _aedk_and_broker=_aedk_and_broker, _ring_load=_ring_load)
    from tower.app_channels import register_channels
    register_channels(app, _data_root=_data_root)
    from tower.sanctified_routes import register_sanctified
    register_sanctified(app, _data_root=_data_root)
    from tower.app_scars import register_scars
    register_scars(app, _data_root=_data_root)
    from tower.app_notices import register_notices
    register_notices(app, _mind_dirs=_mind_dirs, _data_root=_data_root)
    from tower.app_palace import register_palace, register_palace_stats
    register_palace(app, agent, scheduler)
    register_palace_stats(app)
    from tower.app_views import register_drone_views, register_fold_delta_manifest
    register_drone_views(app)
    register_fold_delta_manifest(app, agent, _catalogue_view=_catalogue_view)
    from tower.app_controls import register_thinking, register_compass, register_scheduler
    register_thinking(app, agent, _persist_env_key=_persist_env_key)
    register_compass(app)
    register_scheduler(app, scheduler)
    from tower.app_keys import (
        register_keys_state, register_keys_add, register_keys_active, register_keys_github,
        register_keys_remove_test, register_aedk)
    register_keys_state(
        app, _stored_brain_defect=_stored_brain_defect, _data_root=_data_root,
        _dotenv_path=_dotenv_path, _aedk_and_broker=_aedk_and_broker,
        _uses_local_ring=_uses_local_ring, _ring_load=_ring_load)
    register_keys_add(
        app, _data_root=_data_root, _dotenv_path=_dotenv_path, _aedk_and_broker=_aedk_and_broker,
        _uses_local_ring=_uses_local_ring, _ring_load=_ring_load, _ring_save=_ring_save,
        _ring_config=_ring_config, _ring_push=_ring_push,
        _local_keys_consented=_local_keys_consented,
        _validate_endpoint_slot=_validate_endpoint_slot, _validate_brain_key=_validate_brain_key)
    register_keys_active(
        app, _dotenv_path=_dotenv_path, _aedk_and_broker=_aedk_and_broker,
        _uses_local_ring=_uses_local_ring, _ring_load=_ring_load, _ring_save=_ring_save,
        _ring_config=_ring_config, _ring_push=_ring_push,
        _local_keys_consented=_local_keys_consented)
    register_keys_github(
        app, _aedk_and_broker=_aedk_and_broker, _uses_local_ring=_uses_local_ring,
        _ring_load=_ring_load, _ring_save=_ring_save, _local_keys_consented=_local_keys_consented)
    register_keys_remove_test(
        app, _data_root=_data_root, _dotenv_path=_dotenv_path, _aedk_and_broker=_aedk_and_broker,
        _uses_local_ring=_uses_local_ring, _ring_load=_ring_load, _ring_save=_ring_save,
        _ring_config=_ring_config, _ring_push=_ring_push,
        _local_keys_consented=_local_keys_consented)
    register_aedk(
        app, _data_root=_data_root, _dotenv_path=_dotenv_path, _aedk_and_broker=_aedk_and_broker,
        _validate_brain_key=_validate_brain_key)
    from tower.app_setup import (
        register_setup_verify, register_setup_aedelsten, register_setup_probe,
        register_setup_homecoming)
    register_setup_verify(app, _validate_brain_key=_validate_brain_key)
    register_setup_aedelsten(
        app, _PROVIDER_TO_REGISTRY=_PROVIDER_TO_REGISTRY, catalogue_state=catalogue_state,
        _catalogue_view=_catalogue_view)
    register_setup_probe(app)
    register_setup_homecoming(app)

    # ── THE COMMON TONGUE (SPEC_common_tongue.md, CT2a): the web door ──────
    # The body's core defines each command once (harness/commands.py); this
    # door only renders the list and runs commands through the one registry.
    from harness import commands as _commands

    class _CommandCtx:
        """The door's host context: how the core reaches this body."""

        def __init__(self, channel="tower"):
            self.channel = channel

        def catalogue(self):
            out = []
            for row in _catalogue_view():
                if not row.get("selectable"):
                    continue
                out.append({
                    "id": row.get("id"),
                    "provider": row.get("provider"),
                    "label": row.get("label"),
                    "tier": row.get("tier"),
                    "status": None,
                    "chat": row.get("chat", True),
                    "tools": row.get("tools", True),
                    "price": row.get("cost_str"),
                    "key_health": row.get("key_health"),
                })
            return out

        def held_providers(self):
            return sorted({r.get("provider") for r in _catalogue_view()
                           if r.get("key_present") and r.get("provider")})

        def current_model(self):
            if agent is None:
                return (None, None)
            mid = getattr(agent, "model", None)
            pname = getattr(getattr(agent, "provider", None), "name", None)
            for row in _catalogue_view():
                if row.get("id") == mid and _PROVIDER_TO_REGISTRY.get(row.get("provider")) == pname:
                    return (row.get("provider"), mid)
            return (pname, mid)

        def switch_model(self, provider, mid):
            payload, _status = _switch_model(mid, provider)
            if payload.get("ok"):
                return None
            return payload.get("error") or "Could not switch."

        def recommend(self, task, providers, budget_per_1m=None):
            from harness.agent import _query_aedelsten
            return _query_aedelsten(task=task, providers=",".join(providers),
                                   budget_per_1m=budget_per_1m, features="tool_use")

        def _drone_store(self):
            from harness.drone_setup import QualificationStore
            # One store, one root: the same data root drone_service was
            # configured with (a pick stored elsewhere was never qualified).
            return QualificationStore(Path(_data_root()) / "drone_state.json")

        def current_drone(self):
            try:
                sel = self._drone_store().selected()
            except Exception:
                return None
            if not sel:
                return None
            source = sel.get("source")
            model = sel.get("model")
            if not source or not model:
                return None
            return (source, model)

        def drone_state(self):
            from harness import drone_service
            return drone_service.state()

        def set_drone(self, provider, mid):
            try:
                self._drone_store().select(provider, mid)
            except Exception as e:
                return str(e) or "Could not store the drone selection."
            return None

        def run_supreme(self, task, provider, model):
            from harness.agent import call_planner
            stable_context = agent.memory.build_stable_text()
            history = list(agent.conversations.get(self.channel, []))
            loop = asyncio.new_event_loop()
            try:
                plan_text, _used = loop.run_until_complete(
                    call_planner(task, os.environ.get("ANTHROPIC_API_KEY", ""),
                                 stable_context=stable_context, history=history,
                                 provider=_PROVIDER_TO_REGISTRY.get(provider, provider),
                                 model=model, memory_dir=getattr(agent.memory, "memory_dir", None))
                )
            finally:
                loop.close()
            return plan_text

        def drone_status(self):
            try:
                from harness import drone_setup
                from harness import local_keyring as lk
                _aedk = ""
                try:
                    _aedk, _ = _aedk_and_broker()
                    ring = _ring_load(_aedk)
                except (ValueError, OSError, NameError):
                    ring = lk.load(_dotenv_path()) if lk.exists(_dotenv_path()) else {}
                cands = drone_setup.drone_candidates(ring, bool(_aedk))
                return {"configured": False, "source": None,
                        "candidates": [c["source"] for c in cands if c.get("available")]}
            except Exception:
                return {"configured": False, "source": None, "candidates": []}

        def drone_qualify(self):
            from harness import drone_service
            return drone_service.qualify(trial=True)

        def runtime_status(self):
            from harness import runtime
            return runtime.status(Path(_data_root()))

        def runtime_install(self):
            from harness import runtime
            return runtime.install(Path(_data_root()))

        def runtime_remove(self):
            from harness import runtime
            runtime.remove(Path(_data_root()))
            return {"removed": True}

        def runtime_venv(self, path):
            from harness import runtime
            root = Path(_data_root())
            out = runtime.ensure_venv(root, path)
            out.update(runtime.install_requirements(root, path))
            return out

        def new_conversation(self):
            agent.clear_history(self.channel)
            return "Fresh conversation. History is archived, not lost."

        def compact(self):
            if agent is None:
                return "This body has no brain yet."
            if scheduler and getattr(scheduler, "_loop", None) \
                    and scheduler._loop.is_running():
                fut = asyncio.run_coroutine_threadsafe(
                    agent.compress_history(self.channel), scheduler._loop)
                result = fut.result(timeout=180)
            else:
                result = asyncio.run(agent.compress_history(self.channel))
            if result.get("compressed"):
                return (f"Conversation distilled \u2014 {result.get('archived_messages', 0)} "
                        "messages archived; the thread continues from a faithful summary.")
            return result.get("reason") or "Nothing to distil."

        def rollover(self):
            return rollover_reply(agent, self.channel)

        def status_text(self):
            return "\n".join(_status_lines())

        def soul_text(self):
            cfg = Path(agent.memory.config_dir)
            parts = []
            for name in ("SOUL.md", "MEMORY.md", "BODY.md"):
                f = cfg / name
                if not f.is_file():
                    continue
                try:
                    text = f.read_text(encoding="utf-8")
                except Exception:
                    continue
                parts.append(f"{name} ({len(text)} chars)")
            if not parts:
                return "No soul files found."
            return "Soul files: " + ", ".join(parts)

        # ── the /repo organ: trusted repositories + GitHub accounts ──────

        def repo_list(self):
            from harness import repos
            return repos.list_repos(Path(_data_root()))

        def repo_accounts(self):
            from harness import keyring as _kr
            from harness import repos
            dotenv = Path(_dotenv_path())
            ring = repos.load_active_ring(dotenv)
            return _kr.github_accounts(ring)

        def repo_add(self, slug, path=None, account=None, heading=None):
            from harness import repos
            dotenv = Path(_dotenv_path())
            ring = repos.load_active_ring(dotenv)
            target = (Path(path) if path
                      else Path(_data_root()) / "workspaces" / slug.split("/")[-1])
            target.mkdir(parents=True, exist_ok=True)
            return repos.add_repo(Path(_data_root()), slug=slug, path=target,
                                  account=account, heading=heading, keyring_data=ring)

        def repo_clone(self, slug, path=None, account=None, heading=None):
            from harness import repos
            dotenv = Path(_dotenv_path())
            ring = repos.load_active_ring(dotenv)
            return repos.clone_repo(Path(_data_root()), slug=slug, path=path,
                                    account=account, heading=heading, keyring_data=ring)

        def repo_heading(self, slug, heading):
            from harness import repos
            return repos.set_repo_heading(Path(_data_root()), slug, heading)

        def repo_remove(self, slug):
            from harness import repos
            return repos.remove_repo(Path(_data_root()), slug)

        def repo_use_account(self, slug, account):
            from harness import repos
            return repos.set_repo_account(Path(_data_root()), slug, account)

        # ── the /kin organ: the dead drop between imprinted kin ──────────

        def kin_dir(self):
            return Path(_data_root()) / "config" / "kin"

        # ── the /manifest organ: the build ledger (read-only) ────────────

        def memory_dir(self):
            return agent.memory.memory_dir

        def kin_default_name(self):
            """`as` from the kin settings, else this body's name (hostname)."""
            try:
                raw = json.loads((self.kin_dir() / "settings.json").read_text(encoding="utf-8"))
                if isinstance(raw, dict) and str(raw.get("as") or "").strip():
                    return str(raw["as"]).strip()
            except Exception:  # noqa: BLE001 - no settings yet is normal on a fresh body
                pass
            try:
                from harness import kin_watch
                settings = kin_watch.drop_settings(Path(_data_root()))
                if str(settings.get("as") or "").strip() and settings["as"] != "Kin":
                    return str(settings["as"]).strip()
            except Exception:  # noqa: BLE001
                pass
            try:
                import socket
                host = socket.gethostname().split(".")[0].strip()
            except Exception:  # noqa: BLE001
                host = ""
            return host or "Body"

        def kin_aedk(self):
            """The aedk from the ring (the source), else this body's file."""
            from harness.keyring import aedk_and_broker as _resolve
            try:
                aedk, _ = _resolve(_dotenv_path(), os.environ)
            except Exception:  # noqa: BLE001 - a body without a ring has no aedk
                aedk = ""
            return aedk

    def _command_ctx(channel="tower"):
        return _CommandCtx(channel)

    @app.route("/api/commands", methods=["GET"])
    def api_commands():
        reg = _commands.registry()
        return jsonify({"commands": _commands.describe(reg),
                        "hash": _commands.registry_hash(reg)})

    @app.route("/api/commands/run", methods=["POST"])
    def api_commands_run():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "A JSON body with a command name is required."}), 400
        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            return jsonify({"error": "A non-empty command name is required."}), 400
        args = data.get("args")
        if not isinstance(args, str):
            args = ""
        return jsonify(_commands.run(name, args, _command_ctx()))

    _commands.set_context_factory(lambda channel_id: _CommandCtx(channel_id))
    from tower.next_ui import register_next_ui
    register_next_ui(app, agent, scheduler)

    # THE EDGE DOOR (SPEC_edge.md §3, E1): the desk widget's routes, channel
    # and CORS. Registration must never break the Tower — a body without a
    # keyring yet still boots, and the Lodge mints the token later.
    try:
        from tower.edge import register_edge

        def _edge_ring_load():
            aedk, _ = _aedk_and_broker()
            return _ring_load(aedk)

        def _edge_ring_save(ring):
            aedk, _ = _aedk_and_broker()
            return _ring_save(aedk, ring)

        register_edge(app, agent, scheduler,
                      ring_load=_edge_ring_load, ring_save=_edge_ring_save)
    except Exception:
        log.warning("edge: registration failed — the Tower continues without it",
                    exc_info=True)

    # THE WORKER DRONE (SPEC_drone.md slice 3b): wire the service to this body's
    # data root and key ring at startup. Keys are read through the resolver and
    # never logged or returned.
    try:
        from harness import drone_service

        def _drone_key_for(source):
            try:
                _aedk = ""
                try:
                    _aedk, _ = _aedk_and_broker()
                    ring = _ring_load(_aedk)
                except (ValueError, OSError, NameError):
                    from harness import local_keyring as lk
                    ring = lk.load(_dotenv_path()) if lk.exists(_dotenv_path()) else {}
                entry = ring.get(source)
                if not isinstance(entry, dict):
                    env_key = os.environ.get(_PROVIDER_KEY_ENV.get(source, "") or "", "")
                    if env_key:
                        return {"key": env_key, "base_url": None}
                    return None
                return {"key": entry.get("key", ""),
                        "base_url": entry.get("base_url")}
            except Exception:
                return None

        def _drone_catalogue_row(source, model):
            row = _PRICE_INDEX.get(str(model).lower())
            if not isinstance(row, dict):
                return None
            if _PROVIDER_TO_REGISTRY.get(row.get("provider"), row.get("provider")) != source:
                return None
            return row

        def _ask_drone_consent(card):
            """The consent card, asked from a plain (non-async) thread.

            ``/drone setup`` runs in a Flask request thread, never on the event
            loop, so the gate is driven here (the scheduler's loop when one runs,
            so the chat page's SSE stream stays alive; else a private loop).
            Fail-closed: no loop, a refused or an unreachable answer all end as a
            refusal — the drone kit is NEVER fetched without an explicit 'allowed'.
            """
            from harness import ui_approval

            async def _gate():
                # No emit pipe here: /drone setup is not a chat turn. The card
                # still reaches every surface — the Tower and the Edge widget
                # poll /api/approvals, which reads the same registry.
                return await ui_approval.ask_consent(
                    card.get("title", ""), card.get("body", ""),
                    int(card.get("size_bytes") or 0),
                    command=card.get("command") or "")

            try:
                if scheduler is not None and getattr(scheduler, "_loop", None) \
                        and scheduler._loop.is_running():
                    fut = asyncio.run_coroutine_threadsafe(_gate(), scheduler._loop)
                    return str(fut.result(timeout=3600) or "failed")
                return str(asyncio.run(_gate()) or "failed")
            except Exception:
                log.warning("drone kit consent: the asking failed", exc_info=True)
                return "failed"

        drone_service.configure(_data_root(), _drone_key_for,
                                catalogue_row=_drone_catalogue_row,
                                auto_runtime=True,
                                ask_consent=_ask_drone_consent)

        # THE SEED IN THE PACKAGE (SPEC_runtime_seed.md §3): seed the runtime from
        # the bytes shipped inside the installer. ONE daemon thread, never the
        # network, and nothing blocks the Tower's startup.
        def _seed_runtime_at_boot():
            try:
                from harness import runtime

                result = runtime.seed_on_boot(Path(_data_root()))
            except Exception:
                log.warning("drone: runtime seed failed", exc_info=True)
                return
            if result is None:
                return
            if result.get("installed"):
                log.info("Runtime seeded from the package: %s", result.get("version"))
            else:
                log.warning("Runtime seed refused: %s", result.get("error"))

        _threading.Thread(target=_seed_runtime_at_boot, daemon=True).start()
    except Exception:
        log.warning("drone: service configuration failed", exc_info=True)

    return app

