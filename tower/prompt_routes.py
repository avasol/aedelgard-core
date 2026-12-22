"""THE PROMPT MANAGER'S ROUTES — the prompt as it is assembled now, measured.

    GET  /api/prompt/anatomy        every layer: exact size, hash, cache side,
                                    budget (harness/prompt_budget.py),
                                    estimated tokens; the last call's provider
                                    usage; the cache; the quicksets
    GET  /api/prompt/layer/<id>     one layer's verbatim text (secrets veiled);
                                    "tools" for the tool definitions, "all" for
                                    the whole system prompt
    GET  /api/prompt/download       the whole system prompt as a text file
    POST /api/prompt/layers         {"quickset": id} or {"included": {id: bool}}
                                    applies at once and answers with the anatomy

The numbers come from harness/prompt_anatomy.py. Nothing here asks a model
anything. ``tower/app.py`` is at its line ceiling, so the routes live here and
``register_next_ui`` registers them once.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from flask import Response, jsonify, request

from harness import prompt_anatomy, prompt_budget
from harness.prompt_studio import PromptStudioStore, quickset_included


def _veil(text: str) -> str:
    try:
        from harness.redact import redact_text
        return redact_text(text)[0]
    except Exception:
        return text


def _tools(agent) -> list:
    try:
        tools = agent._current_tools()
    except Exception:
        tools = getattr(agent, "tools", None)
    return tools if isinstance(tools, list) else []


def _parts(agent):
    """(stable pieces incl. switched-off layers, dynamic pieces, excluded ids),
    or None when this body has no real memory manager (a test double)."""
    memory = getattr(agent, "memory", None)
    try:
        stable, dynamic = memory._stable_parts(every=True), memory._dynamic_parts()
        excluded = memory._excluded_prompt_layers()
    except Exception:
        return None
    if not isinstance(stable, list) or not isinstance(dynamic, list) or not isinstance(excluded, set):
        return None
    return stable, dynamic, excluded


def _anatomy(agent):
    got = _parts(agent)
    if got is None:
        return None
    stable, dynamic, excluded = got
    from harness import cache_ttl, prefix_fingerprint, volatile_tail
    from harness.prompt_trace import read_recent
    try:
        records = read_recent(str(agent.memory.memory_dir), n=60)
    except Exception:
        records = []
    sent_text = prompt_anatomy.SEP.join(t for lid, t in stable if lid not in excluded)
    window = getattr(agent, "context_window", 0)
    sent = getattr(agent, "_prefix_fp", None)
    return prompt_anatomy.build(
        stable, dynamic, excluded, tools=_tools(agent), records=records,
        context_window=window if isinstance(window, int) else 0,
        ttl=cache_ttl.ttl(), now=time.time(),
        prefix_now=prefix_fingerprint.fingerprint([{"text": sent_text, "cache_control": True}]),
        prefix_sent=sent if isinstance(sent, str) else None,
        volatile_tail=volatile_tail.enabled(),
        provider=getattr(agent, "provider_name", "") or getattr(getattr(agent, "provider", None), "name", "") or "",
        model=getattr(agent, "model", "") or "",
        budgets=prompt_budget.load(agent.memory.config_dir),
        caps=prompt_budget.load_caps(agent.memory.config_dir))


def _layer_text(agent, layer_id: str):
    got = _parts(agent)
    if got is None:
        return None
    stable, dynamic, excluded = got
    if layer_id == "tools":
        return json.dumps(_tools(agent), ensure_ascii=False, indent=2, default=str)
    if layer_id == "all":
        pieces = [t for lid, t in stable if lid not in excluded] + [t for _, t in dynamic]
        return prompt_anatomy.SEP.join(pieces)
    for lid, text in prompt_anatomy.group(stable) + prompt_anatomy.group(dynamic):
        if lid == layer_id:
            return text
    return None


def register_prompt(app, agent, data_root: Path) -> None:
    unavailable = ({"error": "this body has no prompt to measure"}, 503)

    @app.get("/api/prompt/anatomy")
    def prompt_anatomy_get():
        data = _anatomy(agent)
        return jsonify(data) if data is not None else unavailable

    @app.get("/api/prompt/layer/<layer_id>")
    def prompt_layer_get(layer_id):
        text = _layer_text(agent, layer_id)
        if text is None:
            return jsonify({"error": "unknown layer"}), 404
        return jsonify({"id": layer_id, "text": _veil(text)})

    @app.get("/api/prompt/download")
    def prompt_download_get():
        text = _layer_text(agent, "all")
        if text is None:
            return unavailable
        return Response(_veil(text), mimetype="text/plain; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="aedelgard-system-prompt.txt"'})

    @app.post("/api/prompt/layers")
    def prompt_layers_post():
        payload = request.get_json(silent=True) or {}
        try:
            if "quickset" in payload:
                included = quickset_included(str(payload["quickset"]))
            else:
                included = payload.get("included")
                if not isinstance(included, dict) or not included:
                    return jsonify({"error": "send a quickset or an included map"}), 400
            # write where this body's memory manager reads (config/prompt_studio.json)
            config_dir = getattr(getattr(agent, "memory", None), "config_dir", None)
            home = Path(config_dir).parent if isinstance(config_dir, (str, Path)) else data_root
            PromptStudioStore(home).set_included(included)
        except KeyError as e:
            return jsonify({"error": str(e.args[0])}), 404
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        data = _anatomy(agent)
        return jsonify(data) if data is not None else unavailable
