"""SANCTIFIED RECIPES in the Tower — SPEC_sanctified_recipes.md §3.

Two doors, both narrow:

- ``GET /api/sanctified`` lists every stored trust pin with its live verdict
  (``intact`` only when the seal verifies, the recipe exists, and its bytes
  still hash to the pinned SHA-256).
- ``DELETE /api/sanctified/<name>`` revokes one seal. Revoking trust is a
  governance act, so it is gated by the same ``approval_guard`` as an approval.

``sanctify_from_pending`` is the "allow & sanctify" half of
``POST /api/approval/<id>``: it seals the recipe a RED card was actually built
from, and only while the recipe still hashes to the SHA-256 on that card
(TOCTOU guard).
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from flask import Flask, jsonify

from harness import reflex_arc, sanctified

log = logging.getLogger("aedelgard.tower")

_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")


def commands_dir_for(data_root) -> Path:
    """The commands dir for one body: the env override, else ``<root>/commands``."""
    return reflex_arc.commands_dir(Path(data_root) / "memory")


def sanctify_from_pending(data_root, gate) -> bool:
    """Honor ``allow & sanctify`` on a live gate. True only when it sealed.

    Requires a RED gate carrying ``recipe_name`` + ``recipe_sha256``, and a live
    recipe that still hashes to that same SHA-256 — a recipe edited between the
    card opening and the click is never sealed unseen.
    """
    if not isinstance(gate, dict):
        return False
    if gate.get("tier") != "red":
        return False
    name = str(gate.get("recipe_name") or "")
    recorded = str(gate.get("recipe_sha256") or "")
    if not _NAME_RE.match(name) or not recorded:
        return False
    cdir = commands_dir_for(data_root)
    try:
        live = sanctified.recipe_sha256(cdir, name)
    except Exception as e:
        log.warning("sanctify refused for %s: %s", name, e)
        return False
    if live != recorded:
        log.warning("sanctify refused for %s: recipe changed since the card "
                    "opened (TOCTOU)", name)
        return False
    try:
        entry = sanctified.sanctify(Path(data_root), cdir, name, surface="tower")
    except Exception as e:
        log.warning("sanctify failed for %s: %s", name, e)
        return False
    return bool(entry)


def sanctify_on_allow(data_root, data, approval_id) -> tuple[bool, bool]:
    """The "allow & sanctify" half of ``POST /api/approval/<id>``.

    Returns ``(asked, sealed)``: ``asked`` says whether the click carried the
    sanctify verb at all, ``sealed`` is True only when the seal actually landed.
    Never raises — a refused seal must never swallow the human's allow.
    """
    if not isinstance(data, dict) or not data.get("sanctify"):
        return False, False
    if not bool(data.get("allow")):
        return True, False
    try:
        from harness import ui_approval
        gate = ui_approval.get_pending(approval_id)
        return True, bool(sanctify_from_pending(data_root, gate))
    except Exception as e:
        log.warning("sanctify on approval failed: %s", e)
        return True, False


def register_sanctified(app: Flask, *, _data_root) -> None:
    """Wire the sanctified-recipes endpoints onto the Tower app."""

    @app.route("/api/sanctified", methods=["GET"])
    def api_sanctified():
        root = Path(_data_root())
        try:
            recipes = sanctified.list_sanctified(root, commands_dir_for(root))
        except Exception as e:
            log.warning("listing sanctified recipes failed: %s", e)
            return jsonify({"recipes": [], "error": "could not read the trust store"}), 500
        return jsonify({"recipes": recipes})

    @app.route("/api/sanctified/<name>", methods=["DELETE"])
    def api_sanctified_revoke(name):
        from tower.keychain_routes import approval_guard
        refused = approval_guard(app)
        if refused is not None:
            return refused
        if not _NAME_RE.match(name or ""):
            return jsonify({"error": "invalid recipe name"}), 400
        root = Path(_data_root())
        try:
            revoked = sanctified.revoke(root, name)
        except Exception as e:
            log.warning("revoke of %s failed: %s", name, e)
            return jsonify({"error": "could not revoke the seal"}), 500
        return jsonify({"status": "ok", "name": name, "revoked": bool(revoked)})
