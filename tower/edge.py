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
from harness import pills
from harness import ui_approval

log = logging.getLogger("aedelgard.tower")

_EDGE_PREFIX = "/api/edge/"
_CORS_HEADERS = "X-Edge-Token, X-Edge-Boot, Content-Type"
_CORS_METHODS = "GET, POST, OPTIONS"
_FEATURES = ["chat", "stream", "approvals", "push", "images", "status", "new"]
_MEDIA_ID_RE = re.compile(r"^[0-9a-f]{32}$|^[0-9a-f]{64}$")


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
        self.state.outbox.push(text)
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
        })

    # ── history ──────────────────────────────────────────────────────
    @app.route("/api/edge/history", methods=["GET", "OPTIONS"])
    def edge_history():
        pf = _preflight()
        if pf is not None:
            return pf
        if not _token_ok():
            return _forbidden()
        import json as _json
        from datetime import datetime as _datetime, timezone as _tz, timedelta as _td
        items = []
        today = _datetime.now(_tz.utc).date()
        for d in range(13, -1, -1):
            items.extend(agent.journal.read_day((today - _td(days=d)).isoformat()))
        items.sort(key=lambda i: i.get("ts", ""))
        # The journal is read day-by-day; a day-file may be re-read (or a
        # caller may return the same rows for several days), so collapse
        # duplicates by timestamp before rendering the tail.
        seen_ts = set()
        unique = []
        for it in items:
            ts = it.get("ts", "")
            if ts in seen_ts:
                continue
            seen_ts.add(ts)
            unique.append(it)
        items = unique
        history = []
        for it in items:
            if it.get("channel") != "tower":
                continue
            role = it.get("role")
            if role == "event":
                if it.get("content") == "[conversation cleared]":
                    history = []
                continue
            if role not in ("user", "assistant"):
                continue
            text = it.get("content", "")
            if text[:1] == "[":
                try:
                    blocks = _json.loads(text)
                    if isinstance(blocks, list):
                        texts = [b.get("text", "") for b in blocks
                                 if isinstance(b, dict) and b.get("type") == "text"]
                        text = "\n".join(t for t in texts if t) or "[attachment]"
                except Exception:
                    pass
            display_text = present(text, agent) if role == "assistant" else text
            if role == "assistant" and state.media_dirs:
                meta = it.get("meta") or {}
                media_ids = meta.get("media") or []
                if media_ids:
                    from harness import media
                    mem = Path(state.media_dirs[0]).parent
                    host_url = request.host_url.rstrip("/")
                    marker_lines = []
                    for mid in media_ids:
                        try:
                            rec = media.get(mem, mid)
                        except Exception:
                            rec = None
                        if not rec:
                            continue
                        kind = rec.get("kind")
                        if kind not in ("image", "audio"):
                            continue
                        signed = edge.sign_file(state.token, mid, time.time(), ttl=600)
                        url = host_url + "/api/edge/file/" + signed
                        if kind == "image":
                            marker_lines.append("[IMG]:" + url)
                        elif kind == "audio":
                            marker_lines.append("[AUDIO]:" + url)
                    if marker_lines:
                        display_text = display_text + "\n" + "\n".join(marker_lines)
            history.append({
                "role": "gal" if role == "assistant" else "usr",
                "text": text,
                "display_text": display_text,
                "time": "",
            })
        return jsonify({"messages": history[-40:]})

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
                text = await agent.respond(content, channel_id="tower",
                                           progress=_progress,
                                           turn_id=mind_turn)
                done = {"t": "done", "v": str(text),
                        "display_v": present(text, agent)}
                recs = (getattr(agent, "last_media", None) or {}).get("tower")
                if isinstance(recs, list) and recs:
                    media_items = []
                    lines = []
                    for rec in recs:
                        if not isinstance(rec, dict) or not rec.get("id"):
                            continue
                        signed = edge.sign_file(state.token, rec["id"], time.time(), ttl=600)
                        url = host_url + "/api/edge/file/" + signed
                        kind = rec.get("kind")
                        media_items.append({"id": rec["id"], "kind": kind, "url": url})
                        if kind == "image":
                            lines.append("[IMG]:" + url)
                        elif kind == "audio":
                            lines.append("[AUDIO]:" + url)
                    if media_items:
                        done["media"] = media_items
                        done["v"] = done["v"] + "\n" + "\n".join(lines)
                        done["display_v"] = done["display_v"] + "\n" + "\n".join(lines)
                q.put(done)
            except Exception as e:
                from harness.error_humanizer import humanize_anthropic_error
                q.put({"t": "error",
                       "v": humanize_anthropic_error(e) or str(e)})
            finally:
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
        item = state.outbox.pop()
        pending, closed = edge.approval_view()
        turns = state.turns.view()
        if item is None and not pending and not closed and turns is None:
            return ("", 204)
        body = dict(item) if item else {"type": "status"}
        body["approvals"] = pending
        body["approvals_closed"] = closed
        if turns is not None:
            body["edge_turns"] = turns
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
        return jsonify({"report": (res or {}).get("text", ""), "pill_label_max": pills.label_max()})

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
