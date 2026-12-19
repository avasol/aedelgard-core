"""
Next UI endpoints for Tower — Track C1-C3 navigation and API routes.

Registers:
- GET /workspace (retired: redirects to /chat)
- GET /api/next-ui/navigation (MAYA doors, Your mind cards, workspace modes, preserved routes)
- GET /api/next-ui/mission (mission contract state)
- POST /api/next-ui/mission (approve decision)
- GET /api/next-ui/prompt-studio (prompt studio components)
- POST /api/next-ui/prompt-studio (stage/apply/discard toggles)
- GET /api/next-ui/evidence (unified evidence index)
- POST /api/next-ui/inheritance (living inheritance add/verify)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, redirect, request

# Imported here, not beside its call: register_next_ui is at its line ceiling.
from tower.recall_routes import register_recall

# Try to import harness modules; fall back to built-in state when unavailable
try:
    from harness.mission_contract import MissionStore
except ImportError:
    MissionStore = None  # type: ignore

try:
    from harness.prompt_studio import PromptStudioStore
except ImportError:
    PromptStudioStore = None  # type: ignore

try:
    from harness.workspace_evidence import collect_evidence_index, LivingInheritanceStore
except ImportError:
    collect_evidence_index = None  # type: ignore
    LivingInheritanceStore = None  # type: ignore

try:
    from harness.workspace_live import build_live_workspace_state
except ImportError:
    build_live_workspace_state = None  # type: ignore


# ---------------------------------------------------------------------------
# Constants (C1–C3)
# ---------------------------------------------------------------------------

MAYA_DOORS = [
    {"id": "workspace", "title": "Workspace"},
    {"id": "evidence", "title": "Evidence"},
    {"id": "memory", "title": "Memory"},
    {"id": "your_mind", "title": "Your mind"},
    {"id": "connections", "title": "Connections"},
    {"id": "settings_help", "title": "Settings & help"},
]

YOUR_MIND_CARDS = [
    {"title": "Identity & voice"},
    {"title": "Prompt manager"},
    {"title": "Skills"},
    {"title": "Lessons"},
]

WORKSPACE_MODES = [
    {"id": "conversation", "title": "Conversation"},
    {"id": "mission", "title": "Mission"},
    {"id": "evidence", "title": "Evidence"},
    {"id": "memory", "title": "Memory"},
]

PRESERVED_ROUTES = [
    "/",
    "/chat",
    "/workspace",
    "/setup",
    "/backup",
    "/keys",
    "/media",
    "/delta",
    "/fold",
    "/manifest",
    "/drone/briefs",
]


# ---------------------------------------------------------------------------
# Fallback implementations
# ---------------------------------------------------------------------------

class _FallbackMissionStore:
    """Used only if harness.mission_contract cannot be imported: an empty
    contract that can be read, never a sample."""

    def __init__(self, data_root: Path | None):
        self._data = {"state": "draft", "goal": "", "decision": {"options": [], "selected_option": None},
                      "agreement": {"completion_checks": []}, "stepper": [], "decision_history": []}

    def get_mission(self) -> dict:
        return self._data

    def approve_decision(self, option_id: str = "") -> dict:
        return self._data                # nothing was asked, so nothing can be approved


# Prompt Studio fallback — 11 layers (SPEC D1, less the root line)
PROMPT_LAYERS = [
    {"order": 1, "id": "constitution", "title": "Constitution", "required": True, "locked": True, "cache_block": "stable", "source": "harness/constitution.py"},
    {"order": 2, "id": "scars", "title": "Lessons & Scars", "required": False, "locked": False, "cache_block": "stable", "source": "config/scars.json"},
    {"order": 3, "id": "soul", "title": "Identity & voice", "required": False, "locked": False, "cache_block": "stable", "source": "config/SOUL.md"},
    {"order": 4, "id": "extensions", "title": "Extensions", "required": False, "locked": False, "cache_block": "stable", "source": "extensions/"},
    {"order": 5, "id": "memory", "title": "Long-term memory", "required": False, "locked": False, "cache_block": "stable", "source": "config/MEMORY.md"},
    {"order": 6, "id": "project_context", "title": "Project context", "required": False, "locked": False, "cache_block": "stable", "source": "config/visions/ + config/*.md"},
    {"order": 7, "id": "body_truths", "title": "Body truths", "required": False, "locked": False, "cache_block": "stable", "source": "config/BODY.md"},
    {"order": 8, "id": "skills_index", "title": "Skill index", "required": False, "locked": False, "cache_block": "stable", "source": "skills/"},
    {"order": 9, "id": "armory_index", "title": "The Armoury", "required": False, "locked": False, "cache_block": "stable", "source": "commands/"},
    {"order": 10, "id": "core", "title": "Core", "required": False, "locked": False, "cache_block": "stable", "source": "config/CORE.md"},
    {"order": 11, "id": "daily_context", "title": "Daily context", "required": False, "locked": False, "cache_block": "dynamic", "source": "memory/"},
]


class _FallbackPromptStudioStore:
    """Fallback prompt studio store with staging logic."""

    def __init__(self, data_root: Path | None):
        self._path = Path(data_root) / "config" / "prompt_studio.json" if data_root else None
        self._components = [dict(layer) for layer in PROMPT_LAYERS]
        self._staged: dict[str, bool] | None = None
        self._has_staged_changes = False
        if self._path and self._path.exists():
            try:
                with self._path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                    if "components" in data:
                        self._components = data["components"]
            except Exception:
                pass

    def list_components(self, filter_mode: str = "all") -> list[dict]:
        if filter_mode == "included":
            return [c for c in self._components if c.get("included", not c.get("required", False))]
        if filter_mode == "excluded":
            return [c for c in self._components if not c.get("included", not c.get("required", False))]
        return self._components

    def stage_toggle(self, layer_id: str, included: bool) -> None:
        for c in self._components:
            if c["id"] == layer_id:
                if c.get("required", False) and not included:
                    raise ValueError("Required layer cannot be excluded")
                if self._staged is None:
                    self._staged = {c["id"]: c.get("included", not c.get("required", False)) for c in self._components}
                self._staged[layer_id] = included
                self._has_staged_changes = True
                return
        raise KeyError(f"Layer not found: {layer_id}")

    def apply_changes(self) -> None:
        if self._staged:
            for c in self._components:
                if c["id"] in self._staged:
                    c["included"] = self._staged[c["id"]]
            self._save()
        self._staged = None
        self._has_staged_changes = False

    def discard_changes(self) -> None:
        self._staged = None
        self._has_staged_changes = False

    def snapshot(self, filter_mode: str = "all") -> dict:
        components = self.list_components(filter_mode)
        included = [c for c in components if c.get("included", not c.get("required", False))]
        return {
            "components": components,
            "assembled_stack": [{"step": i + 1, **c} for i, c in enumerate(included)],
            "has_staged_changes": self._has_staged_changes,
            "status_label": "Changes not applied" if self._has_staged_changes else "Up to date",
            "total_tokens": sum(c.get("token_estimate", 0) for c in included),
            "authority_warning": "Excluding prompt text does not disable underlying tool permissions or harness gates.",
        }

    def _save(self) -> None:
        if self._path:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("w", encoding="utf-8") as f:
                json.dump({"components": self._components}, f, indent=2)


class _FallbackLivingInheritanceStore:
    """Fallback living inheritance store."""

    def __init__(self, data_root: Path | None):
        self._path = Path(data_root) / "config" / "living_inheritance.json" if data_root else None
        self._items: list[dict] = []
        self._next_id = 1
        if self._path and self._path.exists():
            try:
                with self._path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._items = data.get("items", [])
                    self._next_id = max((item.get("id", 0) for item in self._items), default=0) + 1
            except Exception:
                pass

    def add_item(self, title: str, kind: str = "open_request", corridor: str = "next_ui", evidence_ref: str = "", status: str = "proposed") -> dict:
        item = {
            "id": self._next_id,
            "title": title,
            "kind": kind,
            "corridor": corridor,
            "evidence_ref": evidence_ref,
            "status": status,
        }
        self._next_id += 1
        self._items.append(item)
        self._save()
        return item

    def verify_item(self, item_id: int) -> dict | None:
        for item in self._items:
            if item["id"] == item_id:
                item["status"] = "verified"
                self._save()
                return item
        return None

    def dismiss_item(self, item_id: int) -> bool:
        for i, item in enumerate(self._items):
            if item["id"] == item_id:
                self._items.pop(i)
                self._save()
                return True
        return False

    def list_items(self, corridor: str | None = None) -> list[dict]:
        if corridor:
            return [item for item in self._items if item.get("corridor") == corridor]
        return self._items

    def _save(self) -> None:
        if self._path:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("w", encoding="utf-8") as f:
                json.dump({"items": self._items}, f, indent=2)


def _fallback_evidence_index(data_root: Path | None) -> list[dict]:
    """No evidence module, no evidence: nothing is invented."""
    return []


def _fallback_posture(data_root: Path | None) -> dict:
    from harness.workspace_evidence import workspace_posture
    from harness.index_zero_welcome import inspect_mind_sediment
    root = Path(data_root) if data_root else Path("/tmp/aedelgard-next-ui")
    pos = workspace_posture(root)
    sed = inspect_mind_sediment(root)["sediment"]
    for k in ("drawers", "kg_facts", "days_accrued"):
        pos["sediment"][k] = max(pos["sediment"].get(k, 0), sed.get(k, 0))
    pos["temporal_index_zero"] = all(pos["sediment"][k] == 0 for k in ("drawers", "kg_facts", "days_accrued"))
    return pos


def _fallback_lease(data_root: Path | None) -> dict:
    from harness.workspace_evidence import ActivityLeaseRegistry
    return ActivityLeaseRegistry().snapshot()


# ---------------------------------------------------------------------------
# Route registration
# ---------------------------------------------------------------------------

def register_next_ui(
    app: Flask,
    agent: Any = None,
    scheduler: Any = None,
    data_root: Path | str | None = None,
) -> None:
    """Register Next UI and split route modules on the Flask app."""
    mem_dir = getattr(getattr(agent, "memory", None), "memory_dir", None)
    data_root_path = Path(data_root) if data_root else (Path(mem_dir).resolve().parent if isinstance(mem_dir, (str, Path)) else Path("/tmp/aedelgard-next-ui"))

    # Initialize stores (real or fallback)
    if MissionStore:
        mission_store = MissionStore(data_root_path)
    else:
        mission_store = _FallbackMissionStore(data_root_path)

    if PromptStudioStore:
        prompt_store = PromptStudioStore(data_root_path)
    else:
        prompt_store = _FallbackPromptStudioStore(data_root_path)

    if LivingInheritanceStore:
        inheritance_store = LivingInheritanceStore(data_root_path)
    else:
        inheritance_store = _FallbackLivingInheritanceStore(data_root_path)

    # Evidence index function
    if collect_evidence_index:
        evidence_fn = lambda: collect_evidence_index(data_root_path)
    else:
        evidence_fn = lambda: _fallback_evidence_index(data_root_path)

    # -----------------------------------------------------------------------
    # GET /api/next-ui/live — live workspace state API
    # -----------------------------------------------------------------------
    @app.get("/api/next-ui/live")
    def live_api():
        if build_live_workspace_state:
            try:
                live_state = build_live_workspace_state(data_root_path, agent=agent, scheduler=scheduler)
                return jsonify(live_state)
            except Exception:
                return jsonify({"error": "live state unavailable"}), 503
        return jsonify({"error": "live state unavailable"}), 503

    # -----------------------------------------------------------------------
    # GET /workspace — the page is retired; its doors live on the chat page.
    # The route stays as a redirect so old links and bookmarks still land.
    # -----------------------------------------------------------------------
    @app.get("/workspace")
    def workspace_page():
        return redirect("/chat")

    # -----------------------------------------------------------------------
    # GET /api/next-ui/navigation — MAYA doors, Your mind cards, workspace modes, preserved routes
    # -----------------------------------------------------------------------
    @app.get("/api/next-ui/navigation")
    def navigation_api():
        return jsonify({
            "maya_doors": MAYA_DOORS,
            "your_mind_cards": YOUR_MIND_CARDS,
            "workspace_modes": WORKSPACE_MODES,
            "preserved_routes": PRESERVED_ROUTES,
        })

    # -----------------------------------------------------------------------
    # GET /api/next-ui/mission — mission contract state
    # -----------------------------------------------------------------------
    @app.get("/api/next-ui/mission")
    def mission_get():
        return jsonify(mission_store.get_mission())

    # -----------------------------------------------------------------------
    # POST /api/next-ui/mission — approve decision
    # -----------------------------------------------------------------------
    @app.post("/api/next-ui/mission")
    def mission_post():
        payload = request.get_json(silent=True) or {}
        action = payload.get("action")
        return _handle_mission_post(mission_store, payload)

    # -----------------------------------------------------------------------
    # GET /api/next-ui/prompt-studio — prompt studio components
    # -----------------------------------------------------------------------
    @app.get("/api/next-ui/prompt-studio")
    def prompt_studio_get():
        return jsonify(prompt_store.snapshot("all"))

    # -----------------------------------------------------------------------
    # POST /api/next-ui/prompt-studio — stage/apply/discard
    # -----------------------------------------------------------------------
    @app.post("/api/next-ui/prompt-studio")
    def prompt_studio_post():
        payload = request.get_json(silent=True) or {}
        action = payload.get("action")

        if action == "stage":
            layer_id = payload.get("layer_id")
            included = payload.get("included", True)
            try:
                prompt_store.stage_toggle(layer_id, included)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            except KeyError as e:
                return jsonify({"error": str(e)}), 404
            return jsonify(prompt_store.snapshot("all"))

        if action == "apply":
            prompt_store.apply_changes()
            return jsonify(prompt_store.snapshot("all"))

        if action == "discard":
            prompt_store.discard_changes()
            return jsonify(prompt_store.snapshot("all"))

        return jsonify({"error": "Unknown action"}), 400

    # -----------------------------------------------------------------------
    # GET /api/next-ui/evidence — unified evidence index + posture + lease
    # -----------------------------------------------------------------------
    @app.get("/api/next-ui/evidence")
    def evidence_get():
        evidence = evidence_fn()
        posture = _fallback_posture(data_root_path)
        lease = _fallback_lease(data_root_path)
        return jsonify({
            "evidence": evidence,
            "posture": posture,
            "lease": lease,
        })

    # -----------------------------------------------------------------------
    # POST /api/next-ui/inheritance — living inheritance add/verify
    # -----------------------------------------------------------------------
    @app.post("/api/next-ui/inheritance")
    def inheritance_post():
        payload = request.get_json(silent=True) or {}
        action = payload.get("action")

        if action == "add":
            title = payload.get("title", "")
            corridor = payload.get("corridor", "next_ui")
            item = inheritance_store.add_item(title=title, corridor=corridor)
            return jsonify({"items": inheritance_store.list_items(corridor)})

        if action == "verify":
            item_id = payload.get("id")
            if item_id is None:
                return jsonify({"error": "Missing id"}), 400
            inheritance_store.verify_item(item_id)
            return jsonify({"items": inheritance_store.list_items(None)})

        if action == "dismiss":
            item_id = payload.get("id")
            if item_id is None:
                return jsonify({"error": "Missing id"}), 400
            inheritance_store.dismiss_item(item_id)
            return jsonify({"items": inheritance_store.list_items(None)})

        if action == "list":
            corridor = payload.get("corridor")
            return jsonify({"items": inheritance_store.list_items(corridor)})

        return jsonify({"error": "Unknown action"}), 400

    _register_extra_routes(app, data_root_path)

    # THE PULSE (docs/SPEC_signal_convoy.md §2): one Pulse on the app and the
    # two routes that serve it, registered exactly once, from here.
    from tower.pulse_routes import register_pulse
    register_pulse(app)

    # THE PROMPT, MEASURED: the prompt manager's routes (tower/prompt_routes.py).
    from tower.prompt_routes import register_prompt
    register_prompt(app, agent, data_root_path)

    from tower.guard_mcp_routes import register_guard_mcp
    register_guard_mcp(app, data_root_path)

    # THE SOUL GALLERY: pick a stock soul, or restore one set aside.
    from tower.soul_routes import register_soul
    register_soul(app, agent, data_root_path)

    # THE MIND PAGE: remove a skill of the mind's own, retire a lesson.
    from tower.mind_routes import register_mind
    register_mind(app, agent)
    register_recall(app, agent, scheduler)  # THE REMEMBERED CHIPS: read, set aside or correct a recalled memory

    # KEYS & REPOS and THE SECURITY ADJUDICATOR: the setup views under the cog.
    _register_setup_routes(app, agent, data_root_path)

    from tower.practices_routes import register_practices_routes
    register_practices_routes(app, scheduler)  # SHELVES: read, tick and run practices

    try:
        from tower.notarize_routes import register_notarize
        register_notarize(app, data_root_path)
    except ImportError:
        pass


def _handle_mission_post(mission_store: Any, payload: dict) -> Any:
    from harness.mission_contract import validate_mission_contract
    action = payload.get("action")
    if action == "approve":
        return jsonify(mission_store.approve_decision(payload.get("option_id", "")))
    if action == "pause":
        return jsonify(mission_store.pause())
    if action == "resume":
        return jsonify(mission_store.resume())
    if action == "update_goal":
        return jsonify(mission_store.update_goal(payload.get("goal", "")))
    if action == "change_direction":
        return jsonify(mission_store.change_direction(payload.get("constraint", "")))
    if action == "compile":
        return jsonify(mission_store.compile_from_goal(payload.get("goal", "")))
    if action == "validate":
        m = mission_store.get_mission()
        return jsonify({"mission": m, "validation": validate_mission_contract(m)})
    return jsonify({"error": "Unknown action"}), 400


def _register_setup_routes(app: Flask, agent: Any, data_root_path: Path) -> None:
    """Keys & Repos, and the Security Adjudicator's view and switch."""
    from tower.keychain_routes import register_keychain
    from tower.adjudicator_routes import register_adjudicator
    register_keychain(app, agent)
    from tower.tips_routes import register_tips
    register_tips(app, agent)
    from tower.key_routes import register_key_routes
    register_key_routes(app, agent)
    from tower.economy_routes import register_economy_routes
    register_economy_routes(app, agent)
    # THE STATUS PAGE: the newest ledger calls and the Tower's vitals (tower/status_routes.py).
    from tower.status_routes import register_status
    register_status(app, agent)
    # THE ARTIFACTS: generated files by link, read-only and sandboxed.
    from tower.artifact_routes import register_artifact_routes
    register_artifact_routes(app, data_root_path)
    # THE MARKDOWN READER: read and save Markdown in the artifact folders (tower/markdown_routes.py).
    from tower.markdown_routes import register_markdown_routes
    register_markdown_routes(app, data_root_path)
    register_adjudicator(app, agent, data_root_path)
    # THE FIRST-RUN QUESTIONS: due once, on a mind nobody has spoken to yet.
    from tower.first_run_routes import register_first_run
    register_first_run(app, agent, data_root_path)
    # THE HELD THOUGHT: prompts written during a turn wait in the harness's buffer (tower/buffer_routes.py).
    from tower.buffer_routes import register_buffer
    register_buffer(app, agent, data_root_path)
    # THE OPEN DOOR: the page says when it is served off-host over plain HTTP (tower/exposure_routes.py).
    from tower.exposure_routes import register_exposure
    register_exposure(app)
    # THE LOCKED DOOR: off-host requests need the Tower password (tower/login_routes.py).
    from tower.login_routes import register_login
    register_login(app)
    # THE UPSTREAM WATCH: maintainer-only notice when upstream mempalace moves (tower/upstream_routes.py).
    from tower.upstream_routes import register_upstream
    register_upstream(app, data_root_path)
    # THE UPGRADE, after: KG repair the user approves, backups to remove (tower/palace_upgrade_routes.py).
    from tower.palace_upgrade_routes import register_palace_upgrade
    register_palace_upgrade(app, data_root_path)
    # THE SCARS, MAPPED: where each scar was earned and its crossings since (tower/scar_map_routes.py).
    from tower.scar_map_routes import register_scar_map
    register_scar_map(app, data_root_path)
    # THE CHANNEL'S OWN BRAIN: a casual channel on a cheaper model (tower/channel_model_routes.py).
    from tower.channel_model_routes import register_channel_models
    register_channel_models(app, agent, data_root_path)


def _register_extra_routes(app: Flask, data_root_path: Path) -> None:
    from harness.prompt_studio import RequestInspector
    from harness.livery_picker import LiveryPickerStore
    from harness.mission_events import collect_mission_events, build_mission_canopy_state
    from tower.github_routes import register_github
    register_github(app)  # GITHUB WAKE: the signed webhook door; 404 while off

    @app.get("/api/mission/events")
    def mission_events_get():
        return jsonify({"ok": True, "events": collect_mission_events(data_root_path)})

    @app.get("/api/mission/canopy")
    def mission_canopy_get():
        return jsonify({"ok": True, **build_mission_canopy_state(data_root_path)})

    @app.get("/api/next-ui/inspector")
    def inspector_get():
        return jsonify(RequestInspector(data_root_path).get_state())

    @app.post("/api/next-ui/inspector")
    def inspector_post():
        payload = request.get_json(silent=True) or {}
        insp = RequestInspector(data_root_path)
        if payload.get("action") == "arm":
            insp.arm_next_turn(ttl_seconds=int(payload.get("ttl_seconds", 300)))
            return jsonify(insp.get_state())
        return jsonify({"error": "Unknown action"}), 400

    @app.context_processor
    def signal_scripts():
        """The chat page loads signal-bar.js, then every other signal-<name>.js
        in tower/static, by name. Dropping a file in is the whole installation
        (docs/SPEC_signal_convoy.md section 0): chat.html and app.py are both
        at their line ceilings and need not be touched."""
        try:
            hidden = {"signal-bar.js"}
            rest = sorted(p.name for p in Path(app.static_folder).glob("signal-*.js")
                          if p.name not in hidden)
        except Exception:
            rest = []
        return {"signal_scripts": ["signal-bar.js"] + rest}

    @app.context_processor
    def pill_label_max():
        """How much of a pill label the chat page shows (harness/pills.py
        label_max): one number for every surface, set in the body."""
        try:
            from harness.pills import label_max
            return {"pill_label_max": label_max()}
        except Exception:
            return {"pill_label_max": 500}

    @app.after_request
    def wear_livery(resp):
        """Dress every Tower page in the chosen livery before it leaves the
        body, so it never paints in the default colours first. Obsidian Gold
        is the stylesheet's own default, so those pages pass through untouched.
        Never raises: an undressed page is still a page."""
        try:
            if resp.status_code != 200 or resp.mimetype != "text/html" or resp.direct_passthrough:
                return resp
            from harness.livery_picker import DEFAULT_SKIN
            store = LiveryPickerStore(data_root_path)
            skin = store.active()
            if skin == DEFAULT_SKIN:
                return resp
            html = resp.get_data(as_text=True)
            tag = '<html lang="en">'
            if tag not in html[:600]:
                return resp
            # values come from the built-in table only: nothing a person typed
            style = ";".join(f"{k}:{v}" for k, v in store.tokens(skin).items())
            resp.set_data(html.replace(
                tag, f'<html lang="en" data-livery="{skin}" style="{style}">', 1))
        except Exception:
            pass
        return resp

    @app.get("/api/next-ui/livery")
    def livery_get():
        store = LiveryPickerStore(data_root_path)
        return jsonify({"skins": store.list_skins(), "active": store.active(),
                        "tokens": store.tokens()})

    @app.post("/api/next-ui/livery")
    def livery_post():
        payload = request.get_json(silent=True) or {}
        store = LiveryPickerStore(data_root_path)
        if payload.get("action") == "select":
            return jsonify(store.select_skin(payload.get("skin_id", "obsidian-gold")))
        if payload.get("action") == "import":
            return jsonify(store.import_communal_skin(payload.get("manifest", {})))
        return jsonify({"error": "Unknown action"}), 400

    @app.get("/api/next-ui/hub")
    def hub_api():
        if build_live_workspace_state:
            live = build_live_workspace_state(data_root_path)
            return jsonify({
                "ok": True,
                "heading": {
                    "name": live["mission_banner"]["heading"],
                    "slug": live["mission_banner"]["slug"],
                    "bearing": live["mission_banner"]["bearing"],
                },
                "your_mind": live["your_mind"],
                "connections": live["connections"],
                "settings_help": live["settings_help"],
                "surfaces": live["connections"]["surfaces"],
            })
        return jsonify({"ok": False, "error": "hub unavailable"}), 503
