"""THE REVIEW, from Tower (harness/scar_review.py, tower/static/signal-scar-review.js).

    GET  /api/scars/review                        what waits on the person
    POST /api/scars/review  {"id","decision","text"}  their verdict on one scar
    POST /api/scars/draft   {"id"}                draft a skill from one scar

Both writes pass the approval guard: a verdict is the person's own, and a draft
asks the model once. The draft runs here because this process holds the model's
key and the mind's shell, by design, does not. It still waits for a blessing.
"""
from __future__ import annotations

import logging
import threading

from flask import jsonify, request

log = logging.getLogger("aedelgard.tower")
_drafting = threading.Lock()
HAND = "the human, via Tower > Scars"


def _asked_scar() -> tuple[dict, str]:
    data = request.get_json(force=True, silent=True)
    data = data if isinstance(data, dict) else {}
    return data, str(data.get("id") or "").strip()


def register_scar_review(app, data_root) -> None:
    from tower.keychain_routes import approval_guard

    @app.get("/api/scars/review")
    def api_scars_review():
        from harness import scar_review
        return jsonify(scar_review.queue(data_root()))

    @app.post("/api/scars/review")
    def api_scars_judge():
        refused = approval_guard(app)
        if refused is not None:
            return refused
        from harness import scar_review
        data, sid = _asked_scar()
        try:
            out = scar_review.record(data_root(), sid, str(data.get("decision") or ""),
                                     str(data.get("text") or ""), by=HAND)
        except OSError as e:
            log.warning("scar verdict not kept: %s", e)
            return jsonify({"error": "The verdict could not be saved. Try again."}), 500
        if not out["ok"]:
            return jsonify({"error": out["error"]}), out["status"]
        return jsonify(dict(scar_review.queue(data_root()), ok=True))

    @app.post("/api/scars/draft")
    def api_scars_draft():
        refused = approval_guard(app)
        if refused is not None:
            return refused
        from harness import graft, scar_ladder, scars
        _, sid = _asked_scar()
        if sid not in {s["id"] for s in scars.list_scars()}:
            return jsonify({"error": f"no scar {sid!r}"}), 404
        if not _drafting.acquire(blocking=False):
            return jsonify({"error": "A skill is being drafted already. Wait for it to finish."}), 409
        try:
            if sid in {d["scar_id"] for d in graft.list_drafts() + scar_ladder.blessed()}:
                return jsonify({"error": f"{sid} has a skill or a draft already."}), 409
            msg = graft.graft(sid)
        except Exception as e:  # noqa: BLE001 - no key, no network, a provider's refusal
            log.warning("skill draft for %s failed: %s", sid, e)
            return jsonify({"error": f"The skill could not be drafted: {_veil(e)}"}), 502
        finally:
            _drafting.release()
        if not msg.startswith("Grafted"):
            return jsonify({"error": msg}), 409
        slug = next((d["slug"] for d in graft.list_drafts() if d["scar_id"] == sid), "")
        return jsonify({"ok": True, "slug": slug})


def _veil(error: Exception) -> str:
    try:
        from harness.redact import redact_text
        return redact_text(str(error))[0][:300]
    except Exception:  # noqa: BLE001
        return type(error).__name__
