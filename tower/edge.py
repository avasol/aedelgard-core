"""EDGE on the Tower (SPEC_edge.md §3, E1).

The desk widget (avasol/xeneon-edge-companion, Edge Protocol v1.1) talks to
``/api/edge/*``. Every route needs the Edge token in the ``X-Edge-Token``
header (never the query string); file links carry their own signature instead.
The origin gate lets ``/api/edge/*`` through only with a valid token. Edge is a
channel on the hub, shows the owner's main conversation ('tower'), and reads
approvals from the same registry the app's chat window uses, so a card settled
anywhere closes everywhere. The Lodge mints and replaces the token.

The pure parts live in ``harness.edge``; this module wires them into routes.
"""
from __future__ import annotations

import io
import json
import logging
import os
import queue
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

from flask import Response, jsonify, request, send_file

from harness import edge
from harness import edge_skins
from harness import pill_sync
from harness import pills
from harness import ui_approval
from tower.pill_sync_routes import (abort_owner_turn, already_settled, begin_owner_turn, claim_or_settle_inbound,
                                    edge_done_media, edge_history_messages,
                                    edge_media_markers, edge_unseen_owner_turn, edge_unseen_settled,
                                    finish_owner_turn, owner_aliases)

log = logging.getLogger("aedelgard.tower")

_EDGE_PREFIX = "/api/edge/"
_CORS_HEADERS = "X-Edge-Token, X-Edge-Boot, Content-Type"
_CORS_METHODS = "GET, POST, OPTIONS"
_FEATURES = ["chat", "stream", "approvals", "push", "images", "status", "new"]
_MEDIA_ID_RE = re.compile(r"^[0-9a-f]{32}$|^[0-9a-f]{64}$")


def _widget_version() -> str:
    """The Edge widget's manifest version, or a sane fallback."""
    try:
        path = Path(__file__).resolve().parent / "edge_widget" / "manifest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        ver = data.get("version")
        if isinstance(ver, str) and ver:
            return ver
    except Exception:
        pass
    return "1.4.14"


class EdgeState:
    """Everything the Edge routes need to remember between requests."""

    def __init__(self, loader=None, saver=None, media_dirs=None, trace_dir=None):
        self.turns = edge.TurnTracker()
        self.outbox = edge.Outbox()
        self.media_dirs = list(media_dirs or [])
        self.trace_dir = trace_dir if trace_dir is not None else Path("edge_trace")
        self.loader = loader
        self.saver = saver
        self.last_poll = None
        self._token = None
        self.data_root = None
        self.skin_choice = None

    @property
    def token(self):
        if self._token is None and self.loader is not None:
            try:
                loaded = self.loader()
            except Exception:
                loaded = None
            if isinstance(loaded, str) and loaded:
                self._token = loaded
        return self._token

    def set_token(self, tok):
        """Set the in-memory token only — never touches the keyring."""
        self._token = tok

    def token_valid(self, supplied) -> bool:
        return edge.token_ok(self.token, supplied)

    def file_url(self, name: str) -> str:
        return "/api/edge/file/" + edge.sign_file(self.token, name, time.time())


class EdgeChannel:
    """Edge as a channel on the hub: push messages, ask approvals."""

    name = "edge"
    # The widget already renders every gate in the shared pending registry as
    # a card, so ONE ASKING must not ask it separately (SPEC_convoy5 A1.3).
    reads_pending = True

    def __init__(self, state: EdgeState):
        self.state = state

    def connected(self) -> bool:
        if self.state.last_poll is None:
            return False
        return time.monotonic() - self.state.last_poll < 90

    async def deliver(self, text) -> bool:
        from harness import ask_grid
        self.state.outbox.push(ask_grid.as_plain(text))
        return True

    async def ask_approval(self, command, tier) -> bool:
        async def emit(**kw):
            return None
        outcome = await ui_approval.request_approval_outcome(command, tier, emit)
        return outcome == "allowed"


def _forbidden():
    return jsonify({"error": "Forbidden: wrong or missing Edge token."}), 403


def _drain_after_ended(q: queue.Queue, grace_s: float = 0.25) -> tuple[list[dict], bool]:
    """Drain `q` briefly when liveness flips to `ended` so a racing done/error lands."""
    deadline = time.monotonic() + grace_s
    drained: list[dict] = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return drained, False
        try:
            ev = q.get(timeout=min(0.05, remaining))
        except queue.Empty:
            continue
        drained.append(ev)
        if ev.get("t") in ("done", "error"):
            return drained, True


def _drain_sse_after_ended(q: queue.Queue, dumps, grace_s: float = 0.25):
    """Yield drained SSE frames on liveness=ended, or stream_ended if no done/error lands."""
    drained, done = _drain_after_ended(q, grace_s=grace_s)
    for ev in drained:
        yield "data: " + dumps(ev) + "\n\n"
    if not done:
        yield "data: " + dumps({"t": "stream_ended"}) + "\n\n"


def register_edge(app, agent, scheduler, ring_load=None, ring_save=None):
    """Wire the Edge routes, channel and CORS onto ``app``."""
    memory_dir = getattr(getattr(agent, "memory", None), "memory_dir", None)
    if isinstance(memory_dir, (str, Path)):
        media_dirs = [Path(memory_dir) / "media"]
        trace_dir = Path(memory_dir) / "edge_trace"
    else:
        media_dirs = []
        trace_dir = Path("edge_trace")

    loader = None
    if ring_load is not None:
        def loader():
            ring = ring_load() or {}
            return (ring.get("edge") or {}).get("key")

    def saver(tok):
        if ring_save is None or ring_load is None:
            raise RuntimeError("No keyring on this body yet: open Keys first.")
        ring = ring_load() or {}
        ring["edge"] = {"key": tok}
        ring_save(ring)

    state = EdgeState(loader=loader, saver=saver,
                      media_dirs=media_dirs, trace_dir=trace_dir)
    if agent is not None:
        try:
            state.data_root = Path(agent.memory.memory_dir).resolve().parent
        except Exception:
            state.data_root = None
    else:
        dotenv = os.environ.get("AEDELGARD_DOTENV")
        state.data_root = Path(dotenv).resolve().parent if dotenv else None
    app.edge = state

    def _current():
        return edge_skins.get_choice(state.data_root, fallback=state.skin_choice)

    channels = getattr(agent, "channels", None)
    try:
        from harness.channels import ChannelHub
        if isinstance(channels, ChannelHub):
            channels.register(EdgeChannel(state))
    except Exception:
        log.warning("edge: could not register the Edge channel", exc_info=True)

    # ── CORS + preflight ─────────────────────────────────────────────
    @app.after_request
    def _edge_cors(resp):
        if request.path.startswith(_EDGE_PREFIX):
            resp.headers["Access-Control-Allow-Origin"] = "*"
            resp.headers["Access-Control-Allow-Headers"] = _CORS_HEADERS
            resp.headers["Access-Control-Allow-Methods"] = _CORS_METHODS
        return resp

    def _preflight():
        if request.method == "OPTIONS":
            return ("", 204)
        return None

    def _token_ok():
        return state.token_valid(request.headers.get("X-Edge-Token", ""))

    # ── hello ────────────────────────────────────────────────────────
    @app.route("/api/edge/hello", methods=["GET", "OPTIONS"])
    def edge_hello():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        entry = edge_skins.find(state.data_root, _current())
        return jsonify({
            "body": "aedelgard-body",
            "version": os.environ.get("AEDELGARD_BODY_VERSION", ""),
            "protocol": "1.1",
            "features": list(_FEATURES),
            "skin": entry["skin_id"] if entry else "aedelgard",
            "widget_version": _widget_version(),
        })

    # ── history ──────────────────────────────────────────────────────
    @app.route("/api/edge/history", methods=["GET", "OPTIONS"])
    def edge_history():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        aliases = owner_aliases(state.data_root
                                or Path(agent.memory.memory_dir).resolve().parent)
        tail = edge_history_messages(
            agent, state, request.host_url.rstrip("/"), aliases=aliases)
        pills_state = pill_sync.state_view("tower")
        active_id = (pills_state.get("active") or {}).get("id")
        if active_id:
            for row in reversed(tail):
                if row.get("role") == "gal":
                    row["pill_group_id"] = active_id
                    break
        return jsonify({"messages": tail, "pills": pills_state})

    # ── stream ───────────────────────────────────────────────────────
    @app.route("/api/edge/stream", methods=["POST", "OPTIONS"])
    def edge_stream():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        data = request.get_json(silent=True) or {}
        message = (data.get("message") or "").strip()
        images = data.get("images") or []
        files = data.get("files") or []
        if not message and not images:
            return jsonify({"error": "Empty message"}), 400
        if len(message) > 200000:
            return jsonify({"error": "Message too long"}), 400
        if files:
            return jsonify({"error": "Files are not supported on this body yet; "
                                     "paste the text instead."}), 400
        if images:
            from tower.app import _build_content
            content, img_err = _build_content(
                message, [{"data": im.get("b64") or im.get("data") or ""}
                          for im in images])
            if img_err:
                return jsonify({"error": img_err}), 400
        else:
            content = message
        pill_group_id = str(data.get("pill_group_id") or "").strip()
        claimed = claim_or_settle_inbound(message, pill_group_id, surface="edge")
        if already_settled(claimed):
            # $0.00 duplicate tap: another surface already answered this group,
            # so no turn runs — the widget is told the settled truth instead.
            answered = state.turns.begin()
            state.turns.end(answered)
            frame = {"t": "done", "v": "", "display_v": "",
                     "already_settled": True, "settled": claimed}
            body = ("data: " + _json_dumps({"t": "turn", "v": answered}) + "\n\n"
                    + "data: " + _json_dumps(frame) + "\n\n")
            return Response(body, mimetype="text/event-stream",
                            headers={"Cache-Control": "no-cache"})
        if not (scheduler and getattr(scheduler, "_loop", None)
                and scheduler._loop.is_running()):
            return jsonify({"error": "streaming unavailable", "fallback": True}), 503

        # ONE TURN, TWO IDS — and they must never be confused (2026-11-07).
        # `turn`  is the Edge Protocol v1.1 counter: the INTEGER the widget's
        #         poll/ack loop keys on and /api/edge/turn/<int>/ack books.
        # `mind_turn` is the identity the MIND is given and answers about:
        #         Agent._running_turns is a set of uuid4().hex strings, so
        #         turn_liveness() asked about anything else reports running=False.
        # Since 105cde1 (I-027) the liveness question was asked with `turn`,
        # so an int was membership-tested against a set of strings, the verdict
        # came back "ended" and the generator CLOSED a live stream in ~0ms —
        # the field symptom of 2026-11-07: "Connection closed before a reply
        # arrived" twice, reply never delivered. A value's shape at the
        # destination, not its shape at the source (scar S001).
        turn = state.turns.begin()
        mind_turn = uuid.uuid4().hex
        q = queue.Queue()
        host_url = request.host_url.rstrip("/")

        def _progress(ev):
            try:
                kind = ev.get("type")
                if kind == "tool_start":
                    q.put({"t": "progress", "v": ev.get("name") or "working"})
                elif kind == "text":
                    q.put({"t": "status", "display": ev.get("text", "")})
            except Exception:
                pass

        async def _run():
            try:
                await begin_owner_turn(agent, scheduler, message,
                                       origin_surface="edge",
                                       turn_id=mind_turn)
                text = await agent.respond(content, channel_id="tower",
                                           progress=_progress,
                                           turn_id=mind_turn)
                from harness import ask_grid
                done = {"t": "done", "v": str(text),
                        "display_v": present(ask_grid.as_plain(str(text)), agent)}
                gid = await finish_owner_turn(agent, scheduler, message, str(text),
                                              origin_surface="edge",
                                              turn_id=mind_turn)
                if gid:
                    done["pill_group_id"] = gid
                edge_done_media(done, agent, state, host_url)
                q.put(done)
            except Exception as e:
                from harness.error_humanizer import humanize_anthropic_error
                await abort_owner_turn(agent, scheduler, mind_turn,
                                       origin_surface="edge")
                q.put({"t": "error",
                       "v": humanize_anthropic_error(e) or str(e)})
            finally:
                await abort_owner_turn(agent, scheduler, mind_turn,
                                       origin_surface="edge")
                state.turns.end(turn)

        import asyncio
        asyncio.run_coroutine_threadsafe(_run(), scheduler._loop)

        # LIVENESS, not silence (I-027): the SAME pure verdict the Tower asks.
        # A quiet-but-live turn is never "abandoned" here; the Edge surfaces it
        # to the same machine truth so the two surfaces cannot disagree.
        from harness import stream_watch
        _hb = {"t": time.time()}
        _stall_said = {"v": False}

        def _liveness(quiet_s):
            try:
                if agent is not None and hasattr(agent, "turn_liveness"):
                    return agent.turn_liveness(mind_turn, quiet_s=quiet_s)["verdict"]
            except Exception:
                pass
            return "live"

        def _gen():
            yield "data: " + _json_dumps({"t": "turn", "v": turn}) + "\n\n"
            last = time.time()
            while True:
                try:
                    ev = q.get(timeout=2)
                except queue.Empty:
                    quiet = time.time() - last
                    v = _liveness(quiet)
                    if v == "ended":
                        yield from _drain_sse_after_ended(q, _json_dumps)
                        break
                    if v == "stalled" and not _stall_said["v"]:
                        _stall_said["v"] = True
                        yield "data: " + _json_dumps(
                            {"t": "stall", "quiet_s": round(quiet)}) + "\n\n"
                    elif time.time() - _hb["t"] >= stream_watch.QUIET_HEARTBEAT_S:
                        _hb["t"] = time.time()
                        yield "data: " + _json_dumps(
                            {"t": "heartbeat", "quiet_s": round(quiet)}) + "\n\n"
                    else:
                        yield ": keep\n\n"
                    continue
                last = time.time()
                _stall_said["v"] = False
                yield "data: " + _json_dumps(ev) + "\n\n"
                if ev.get("t") in ("done", "error"):
                    break

        return Response(_gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache",
                                 "X-Accel-Buffering": "no"})

    # ── poll ─────────────────────────────────────────────────────────
    @app.route("/api/edge/poll", methods=["GET", "OPTIONS"])
    def edge_poll():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        state.last_poll = time.monotonic()
        unseen_pills = edge_unseen_settled(state, "tower")
        hub = getattr(scheduler, "hub", None) or getattr(agent, "channels", None)
        owner_turn = edge_unseen_owner_turn(state, hub)
        item = state.outbox.pop()
        pending, closed = edge.approval_view()
        turns = state.turns.view()
        # Once the widget tracks owner_turn transitions, an all-acked turn list
        # is not news: steady polls must return 204 instead of echoing history.
        if (turns is not None and not turns.get("unacked")
                and "_seen_owner_turn_seq" in state.__dict__):
            turns = None
        if (item is None and not pending and not closed and turns is None
                and not unseen_pills and owner_turn is None):
            return ("", 204)
        body = dict(item) if item else {"type": "status"}
        body["approvals"] = pending
        body["approvals_closed"] = closed
        if turns is not None:
            body["edge_turns"] = turns
        body["pills_settled"] = unseen_pills
        body["pills_active"] = pill_sync.active_group("tower")
        if owner_turn is not None:
            body["owner_turn"] = owner_turn
        return jsonify(body)

    # ── turn ack ─────────────────────────────────────────────────────
    @app.route("/api/edge/turn/<int:turn_id>/ack", methods=["POST", "OPTIONS"])
    def edge_turn_ack(turn_id):
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        if state.turns.ack(turn_id):
            return jsonify({"status": "ok"})
        return jsonify({"error": "unknown turn"}), 404

    # ── approve ──────────────────────────────────────────────────────
    @app.route("/api/edge/approve/<approval_id>/<decision>",
               methods=["POST", "OPTIONS"])
    def edge_approve(approval_id, decision):
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        allow = str(decision).lower() in ("yes", "approve", "allow", "1", "true")
        if not ui_approval.resolve(approval_id, allow, surface="edge"):
            return jsonify({"error": "unknown or expired approval"}), 404
        return jsonify({"ok": True, "approved": allow})

    # ── approval seen ────────────────────────────────────────────────
    @app.route("/api/edge/approval/<approval_id>/seen",
               methods=["POST", "OPTIONS"])
    def edge_approval_seen(approval_id):
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        if ui_approval.mark_seen(approval_id):
            return jsonify({"ok": True})
        return jsonify({"error": "unknown or expired approval"}), 404

    # ── new ──────────────────────────────────────────────────────────
    @app.route("/api/edge/new", methods=["POST", "OPTIONS"])
    def edge_new():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        agent.clear_history("tower")
        # A fresh thread retires the question the old one was still asking.
        pill_sync.settle_for_freeform("tower", surface="edge")
        return jsonify({"status": "ok"})

    # ── status ───────────────────────────────────────────────────────
    @app.route("/api/edge/status", methods=["GET", "OPTIONS"])
    def edge_status():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        from harness import commands
        res = commands.run("status", "", commands.context_for("tower"))
        return jsonify({"report": (res or {}).get("text", ""), "pill_label_max": pills.label_max(), "widget_version": _widget_version()})

    # ── logs ─────────────────────────────────────────────────────────
    @app.route("/api/edge/logs", methods=["GET", "OPTIONS"])
    def edge_logs():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        path = (Path(state.data_root) / "body.log") if state.data_root \
            else Path("/nonexistent/body.log")
        try:
            out = edge.log_tail(path, request.args.get("cursor", ""))
        except ValueError:
            return jsonify({"error": "Invalid log cursor"}), 400
        except Exception:
            return jsonify({"error": "Logs unavailable; retry shortly"}), 503
        resp = jsonify(out)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ── trace ────────────────────────────────────────────────────────
    @app.route("/api/edge/trace", methods=["POST", "OPTIONS"])
    def edge_trace():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        data = request.get_json(silent=True)
        try:
            lines = edge.clean_trace(data, recv=datetime.now().isoformat(timespec="seconds"))
        except ValueError:
            return jsonify({"error": "invalid trace"}), 400
        try:
            n = edge.write_trace(state.trace_dir, lines,
                                 day=datetime.now().strftime("%Y-%m-%d"))
        except OSError:
            return jsonify({"error": "trace unavailable"}), 503
        return jsonify({"written": n})

    # ── media panel ──────────────────────────────────────────────────
    @app.route("/api/edge/media", methods=["GET", "OPTIONS"])
    def edge_media():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        from harness import media
        if not state.media_dirs:
            return jsonify({"items": [], "count": 0})
        mem = Path(state.media_dirs[0]).parent
        kind = request.args.get("type") or None
        try:
            limit = int(request.args.get("limit", "200"))
        except ValueError:
            limit = 200
        base = request.host_url.rstrip("/")
        items = []
        for rec in media.list_records(mem, kind=kind, limit=limit):
            mid = rec.get("id")
            if not mid:
                continue
            signed = edge.sign_file(state.token, mid, time.time(), ttl=600)
            items.append({
                "id": mid,
                "type": rec.get("kind"),
                "filename": rec.get("name"),
                "prompt": rec.get("prompt") or rec.get("caption"),
                "model": (rec.get("generator") or {}).get("model") if isinstance(rec.get("generator"), dict) else None,
                "size_bytes": rec.get("size"),
                "created_at": rec.get("ts"),
                "file_missing": bool(rec.get("file_missing")),
                "url": base + "/api/edge/file/" + signed,
            })
        return jsonify({"items": items, "count": len(items)})

    # ── signed file ──────────────────────────────────────────────────
    @app.route("/api/edge/file/<path:signed>", methods=["GET", "OPTIONS"])
    def edge_file(signed):
        pf = _preflight()
        if pf is not None:
            return pf
        name = edge.verify_file(state.token, signed, time.time())
        if name is None:
            return _forbidden()
        if _MEDIA_ID_RE.match(name):
            from harness import media
            for d in state.media_dirs:
                rec = media.get(Path(d).parent, name)
                if rec is not None:
                    resp = send_file(rec["abs_path"],
                                     mimetype=rec.get("media_type") or "application/octet-stream")
                    resp.headers["Cache-Control"] = "private, max-age=86400"
                    return resp
        for d in state.media_dirs:
            try:
                base = Path(d).resolve()
                candidate = (base / name).resolve()
                if base not in candidate.parents:
                    continue
                if candidate.is_file():
                    import mimetypes
                    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                    resp = send_file(str(candidate), mimetype=mime)
                    resp.headers["Cache-Control"] = "private, max-age=86400"
                    return resp
            except Exception:
                continue
        return jsonify({"error": "not found"}), 404

    # ── the Lodge mints the token ────────────────────────────────────
    @app.route("/api/lodge/edge", methods=["GET"])
    def lodge_edge():
        return jsonify({"configured": bool(state.token),
                        "tower_url": request.host_url.rstrip("/"),
                        "skins": [edge_skins.public(e)
                                  for e in edge_skins.list_skins(state.data_root)],
                        "skin": _current()})

    @app.route("/api/lodge/edge/skin", methods=["POST"])
    def lodge_edge_skin():
        data = request.get_json(silent=True) or {}
        sid = data.get("skin")
        if edge_skins.find(state.data_root, sid) is None:
            return jsonify({"error": "unknown skin"}), 400
        edge_skins.set_choice(state.data_root, sid)
        state.skin_choice = sid
        return jsonify({"skin": sid})

    @app.route("/api/lodge/edge/widget", methods=["GET"])
    def lodge_edge_widget():
        sid = request.args.get("skin") or _current()
        entry = edge_skins.find(state.data_root, sid)
        if entry is None:
            return jsonify({"error": "unknown skin"}), 404
        try:
            filename, data = edge_skins.build_widget(entry)
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        return send_file(io.BytesIO(data), mimetype="application/zip",
                         as_attachment=True, download_name=filename)

    @app.route("/api/lodge/edge/widget/save", methods=["POST"])
    def lodge_edge_widget_save():
        data = request.get_json(silent=True) or {}
        sid = data.get("skin") or _current()
        entry = edge_skins.find(state.data_root, sid)
        if entry is None:
            return jsonify({"error": "unknown skin"}), 404
        try:
            filename, blob = edge_skins.build_widget(entry)
            path = edge_skins.downloads_dir() / filename
            path.write_bytes(blob)
        except OSError as e:
            return jsonify({"error": str(e)}), 500
        return jsonify({"path": str(path), "name": filename})

    @app.route("/api/lodge/edge/token", methods=["POST"])
    def lodge_edge_token():
        tok = edge.new_token()
        try:
            state.saver(tok)
        except Exception as e:
            return jsonify({"error": str(e)}), 409
        state.set_token(tok)
        return jsonify({"token": tok})

    return state


def _json_dumps(obj) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False)


# ``present`` is imported lazily to avoid a circular import at module load.
def present(text, agent=None):
    from harness.response_status import present as _present
    return _present(text, agent)
