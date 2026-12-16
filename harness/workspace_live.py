"""Live workspace state builder for the Next UI workspace view.

Aggregates corridor, readiness, decision options, waymarks, and memory view
into a single payload for GET /api/next-ui/live.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    from harness.readiness import check as readiness_check
except ImportError:
    readiness_check = None  # type: ignore

try:
    from harness.pills import split as pills_split
except ImportError:
    pills_split = None  # type: ignore


def build_live_workspace_state(
    data_root: Path, agent: Any = None, scheduler: Any = None
) -> dict:
    """Build the complete live workspace state dictionary.

    Args:
        data_root: Path to the data root directory.
        agent: Optional agent instance: the source of the brain's model and the tool count.
        scheduler: Optional scheduler instance for readiness checks.

    Returns:
        Dictionary with mission_banner, context_cards, decision, agreement,
        stepper, and memory_view keys.
    """
    data_root = Path(data_root)

    # ---- mission_banner from corridors.json ----
    corridors_path = data_root / "corridors.json"
    mission_banner = _build_mission_banner(corridors_path)

    # ---- context_cards ----
    context_cards = _build_context_cards(corridors_path, data_root, agent)

    # ---- decision ----
    decision = _build_decision(data_root)

    # ---- agreement (readiness + spending_limit + execution) ----
    agreement = _build_agreement(data_root, scheduler, agent)

    # ---- stepper from waymarks.json ----
    stepper = _build_stepper(data_root)

    # ---- memory_view ----
    memory_view = _build_memory_view(corridors_path)

    your_mind = _build_your_mind(data_root)
    connections = _build_connections(data_root, agent)
    settings_help = _build_settings_help(data_root)

    # ---- triad shell (Mind · Memory · Knowledge) ----
    triad = _build_triad(data_root)

    return {
        "mission_banner": mission_banner,
        "context_cards": context_cards,
        "decision": decision,
        "agreement": agreement,
        "stepper": stepper,
        "memory_view": memory_view,
        "your_mind": your_mind,
        "connections": connections,
        "settings_help": settings_help,
        "triad": triad,
    }


def _load_corridors(corridors_path: Path) -> list[dict]:
    """Load corridors from corridors.json, supporting both list and dict formats."""
    if not corridors_path.exists():
        return []
    try:
        with corridors_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        # Support both list [...] and dict {"corridors": [...]}
        corridors = data if isinstance(data, list) else data.get("corridors", [])
        if isinstance(corridors, list):
            return corridors
    except Exception:
        pass
    return []


def _build_mission_banner(corridors_path: Path) -> dict:
    """Read corridors.json and find the open corridor (closed_at is None)."""
    corridors = _load_corridors(corridors_path)
    for c in corridors:
        if c.get("closed_at") is None:
            return {
                "heading": c["name"],
                "slug": c.get("slug", c["name"]),
                "bearing": c.get("bearing") or "Active focus corridor.",
                "drifting": False,
                "state_label": "Active heading",
                "set_by": c.get("set_by", "mind"),
                "opened_at": c.get("opened_at", ""),
            }

    # Default drifting state
    return {
        "heading": "No active heading — set a compass focus",
        "slug": "unscoped",
        "bearing": "No palace corridor is currently open. Set a heading to scope recall and track your focus across sessions.",
        "drifting": True,
        "state_label": "Drifting",
        "set_by": "",
        "opened_at": "",
    }


def _build_context_cards(corridors_path: Path, data_root: Path, agent: Any = None) -> list[dict]:
    """Build context cards for Corridor, Memory, and Capabilities."""
    corridor_slug = "unscoped"
    drawers_count = 0
    tools = getattr(agent, "tools", None)
    tools_count = f"{len(tools)} tools" if isinstance(tools, list) else "tool count unknown"

    # Get corridor slug
    corridors = _load_corridors(corridors_path)
    for c in corridors:
        if c.get("closed_at") is None:
            corridor_slug = c.get("slug", c["name"])
            break

    # Count palace drawers
    palace_dir = data_root / "palace"
    db = palace_dir / "chroma.sqlite3"
    if db.exists():
        try:
            import sqlite3
            from . import palace_io
            with palace_io.LOCK:
                con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2.0)
                try:
                    row = con.execute("SELECT COUNT(*) FROM embeddings").fetchone()
                    drawers_count = int(row[0]) if row else 0
                finally:
                    con.close()
        except Exception:
            drawers_count = 0

    return [
        {
            "id": "corridor",
            "title": f"Corridor ({corridor_slug})",
            "detail": "Active focus corridor",
        },
        {
            "id": "memory",
            "title": f"Memory ({drawers_count} drawers)",
            "detail": "Long-term palace memory",
        },
        {
            "id": "capabilities",
            "title": f"Capabilities ({tools_count})",
            "detail": "Available tool permissions",
        },
    ]


def _build_decision(data_root: Path) -> dict:
    """Build decision object from pending_approvals.json or latest journal entry."""
    # First check config/pending_approvals.json
    pending_path = data_root / "config" / "pending_approvals.json"
    if pending_path.exists():
        try:
            with pending_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            approvals = data.get("approvals", [])
            if approvals:
                # Use first pending approval
                approval = approvals[0]
                options = approval.get("options", [])
                if options:
                    return {
                        "mode": "approval",
                        "headline": "One decision. Then I continue.",
                        "question": approval.get("question", "Choose the next step:"),
                        "options": [
                            {
                                "id": f"opt_{i}",
                                "label": opt.get("label", f"Option {i+1}"),
                                "recommended": i == 0,
                                "badge": "Recommended" if i == 0 else "",
                                "summary": opt.get("summary", "Send this choice to Chat and continue the thread."),
                            }
                            for i, opt in enumerate(options)
                        ],
                        "cta_label": "Send choice to Chat →",
                        "authority_note": "Sends your chosen option into the active Chat conversation.",
                    }
        except Exception:
            pass

    # Fall back to latest journal entry: track last conversational entry (role in ("user", "assistant"))
    journal_dir = data_root / "memory" / "journal"
    latest_assistant_text = ""
    if journal_dir.exists():
        try:
            journal_files = sorted(journal_dir.glob("*.jsonl"), reverse=True)
            for jf in journal_files:
                try:
                    last_conversational_role = None
                    last_conversational_content = ""
                    for line in jf.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        entry = json.loads(line)
                        role = entry.get("role")
                        if role in ("user", "assistant"):
                            last_conversational_role = role
                            last_conversational_content = entry.get("content") or entry.get("text", "")
                    # After scanning this file, check the last conversational entry
                    if last_conversational_role == "assistant":
                        latest_assistant_text = last_conversational_content
                        break
                    elif last_conversational_role == "user":
                        latest_assistant_text = ""
                        break
                except Exception:
                    continue
        except Exception:
            pass

    # Try to split pills from the latest assistant text
    options = []
    if latest_assistant_text and pills_split:
        try:
            _, options = pills_split(latest_assistant_text)
        except Exception:
            options = []

    if options:
        return {
            "mode": "options",
            "headline": "One decision. Then I continue.",
            "question": "Choose the next step from the latest reply:",
            "options": [
                {
                    "id": f"opt_{i}",
                    "label": lbl,
                    "recommended": i == 0,
                    "badge": "Recommended" if i == 0 else "",
                    "summary": "Send this choice to Chat and continue the thread.",
                }
                for i, lbl in enumerate(options)
            ],
            "cta_label": "Send choice to Chat →",
            "authority_note": "Sends your chosen option into the active Chat conversation.",
        }

    # Idle state
    return {
        "mode": "idle",
        "headline": "No decision waiting on you.",
        "question": "No red-tier approval or option prompt is currently blocking work.",
        "options": [
            {
                "id": "continue_chat",
                "label": "Continue in Chat",
                "recommended": True,
                "badge": "Recommended",
                "summary": "Open the live conversation view on the current heading.",
            },
            {
                "id": "reaim_compass",
                "label": "Update Compass heading or bearing",
                "recommended": False,
                "badge": "",
                "summary": "Re-aim the active corridor or refine what done looks like.",
            },
        ],
        "cta_label": "Continue in Chat →",
        "authority_note": "Live state: no pending approval gates in queue.",
    }


def _brain_model(agent: Any) -> str | None:
    """The model the brain is on, as the agent itself holds it; None when unknown."""
    model = getattr(agent, "model", None)
    return model if isinstance(model, str) and model else None


def _drone_model(data_root: Path) -> str | None:
    """The drone this body has chosen (drone_state.json); None when none is chosen."""
    try:
        sel = json.loads((data_root / "drone_state.json").read_text(encoding="utf-8")).get("selected")
    except Exception:
        return None
    if isinstance(sel, dict) and sel.get("model"):
        return str(sel["model"])
    return sel if isinstance(sel, str) and sel else None


def _drone_spending_limit() -> dict:
    """What the harness enforces on a drone job, read from harness/drone_service.py:
    the default cap, the most a job may ask for, and that a job stops at its cap."""
    try:
        from harness.drone_service import DEFAULT_MAX_USD, MAX_USD_CEILING
    except Exception:
        return {"summary": "Drone spending cap: not readable on this body", "pause_before_exceeding": None}
    return {
        "summary": f"A drone job stops at its cap: ${DEFAULT_MAX_USD:.2f} by default, ${MAX_USD_CEILING:.2f} at most.",
        "default_usd": DEFAULT_MAX_USD, "ceiling_usd": MAX_USD_CEILING,
        "pause_before_exceeding": True,
    }


def _build_agreement(data_root: Path, scheduler: Any, agent: Any = None) -> dict:
    """Build agreement with readiness checks, spending_limit, and execution."""
    # Readiness checks. The tool count is the agent's own; without an agent the
    # tools check is reported as not available rather than guessed.
    checks = []
    tools = getattr(agent, "tools", None)
    if readiness_check:
        try:
            palace_path = str(data_root / "palace")
            result = readiness_check(
                palace_path=palace_path,
                scheduler=scheduler,
                tool_defs=tools if isinstance(tools, list) else [],
                data_root=str(data_root),
            )
            checks = [c for c in result.get("checks", [])
                      if c.get("name") != "tools" or isinstance(tools, list)]
        except Exception:
            checks = []

    # Ensure we have 4 checks with correct names
    from harness.readiness import _rhythms_name
    expected_names = ["memory", _rhythms_name(), "tools", "disk"]
    completion_checks = []
    for name in expected_names:
        entry = next((c for c in checks if c.get("name") == name), None)
        if entry:
            completion_checks.append({
                "name": entry["name"],
                "label": name.capitalize(),
                "detail": entry.get("detail", ""),
                "ok": entry.get("ok", False),
            })
        else:
            completion_checks.append({
                "name": name,
                "label": name.capitalize(),
                "detail": "check not available",
                "ok": False,
            })

    return {
        "outcome": "{} of {} readiness checks pass".format(
            sum(1 for c in completion_checks if c["ok"]), len(completion_checks)),
        "completion_checks": completion_checks,
        "spending_limit": _drone_spending_limit(),
        "execution": {
            "summary": "Brain: " + (_brain_model(agent) or "unknown")
                       + " · Worker drone: " + (_drone_model(data_root) or "none chosen"),
            "inspect_label": "Inspect allocation ↗",
            "inspect_href": "/delta",
        },
    }


def _build_stepper(data_root: Path) -> list[dict]:
    """Build stepper from config/waymarks.json items."""
    waymarks_path = data_root / "config" / "waymarks.json"
    if waymarks_path.exists():
        try:
            with waymarks_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("items", [])
            if items:
                return [
                    {
                        "num": i + 1,
                        "label": it["text"],
                        "desc": it.get("note") or ("Completed" if it.get("done") else "In progress / pending"),
                        "status": "done" if it.get("done") else "active",
                    }
                    for i, it in enumerate(items)
                ]
        except Exception:
            pass

    return []                            # no waymarks set: no steps to claim


def _build_memory_view(corridors_path: Path) -> dict:
    """Build memory_view with heading, slug, bearing, and daily_entries."""
    heading = "No active heading"
    slug = "unscoped"
    bearing = ""
    daily_entries = []

    # Derive data_root from corridors_path.parent
    data_root = corridors_path.parent

    if corridors_path.exists():
        try:
            with corridors_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            corridors = data if isinstance(data, list) else data.get("corridors", [])
            for c in corridors:
                if c.get("closed_at") is None:
                    heading = c["name"]
                    slug = c.get("slug", c["name"])
                    bearing = c.get("bearing") or ""
                    break
        except Exception:
            pass

    # Populate daily_entries from newest *.md file in data_root / "memory"
    memory_dir = data_root / "memory"
    if memory_dir.exists():
        try:
            md_files = sorted(memory_dir.glob("*.md"), reverse=True)
            for md_file in md_files:
                try:
                    daily_entries.extend(s for s in (l.strip() for l in md_file.read_text(encoding="utf-8").splitlines()) if s)
                    if daily_entries:
                        break
                except Exception:
                    continue
        except Exception:
            pass

    return {
        "heading": heading,
        "slug": slug,
        "bearing": bearing,
        "daily_entries": daily_entries,
    }


def _read_scars_list(data_root: Path) -> list[str]:
    scars_json = data_root / "config" / "scars.json"
    if scars_json.exists():
        try:
            data = json.loads(scars_json.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [item.get("id", "") for item in data if item.get("id")]
        except Exception:
            pass
    scars_md = data_root / "config" / "SCARS.md"
    out: list[str] = []
    if scars_md.exists():
        try:
            for line in scars_md.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s.startswith("- [") and "]" in s:
                    sid = s.split("[", 1)[1].split("]", 1)[0].split("|", 1)[0].strip()
                    if sid:
                        out.append(sid)
        except Exception:
            pass
    return out


def _build_your_mind(data_root: Path) -> dict:
    """Build your_mind with 4 cards: Identity & voice, Prompt manager, Skills, Lessons.
    Dreams and the Steward are reported under Memory (harness/rhythms_panel.py)."""
    soul_path = data_root / "config" / "SOUL.md"
    identity_detail = ""
    if soul_path.exists():
        try:
            identity_detail = soul_path.read_text(encoding="utf-8").strip()
        except Exception:
            identity_detail = ""

    skills_dir = data_root / "skills"
    skills_list: list[str] = []
    if skills_dir.exists():
        try:
            skills_list = [md_file.stem for md_file in sorted(skills_dir.glob("*.md"))]
        except Exception:
            pass

    lessons_list = _read_scars_list(data_root)

    # Clamp the Identity & voice card so long SOUL.md files do not blow out the
    # Your mind grid. `detail` keeps the full identity text intact.
    soul_lines = [
        l.strip()
        for l in identity_detail.splitlines()
        if l.strip() and not l.strip().startswith("#") and not l.strip().startswith("---")
    ]
    identity_summary = soul_lines[0][:180] if soul_lines else "Sovereign identity configuration"
    identity_items = [l[:90] for l in soul_lines[1:5]] or ["SOUL.md active"]

    cards = [
        {
            "id": "identity",
            "title": "Identity & voice",
            "summary": identity_summary,
            "detail": identity_detail,
            "count": 1 if identity_detail else 0,
            "items": identity_items,
            "href": "/#tab-config",
        },
        {
            "id": "prompt_manager",
            "title": "Prompt manager",
            "summary": "11 layered prompt components",
            "detail": "Constitution, Root Line, Lessons & Scars, Identity & Voice, Extensions, Long-term Memory, Project Context, Body Truths, Skill Index, Armoury Index, Daily Context",
            "count": 11,
            "items": ["1. Constitution (required)", "2. Root Line (required)", "4. Identity & voice", "6. Long-term memory"],
            "href": "#prompt-studio",
        },
        {
            "id": "skills",
            "title": "Skills",
            "summary": f"{len(skills_list)} skill modules",
            "detail": ", ".join(skills_list) if skills_list else "No skills configured",
            "count": len(skills_list),
            "items": skills_list,
            "href": "/#tab-config",
        },
        {
            "id": "lessons",
            "title": "Lessons",
            "summary": f"{len(lessons_list)} lesson records",
            "detail": ", ".join(lessons_list) if lessons_list else "No lessons recorded",
            "count": len(lessons_list),
            "items": lessons_list,
            "href": "/#tab-config",
        },
    ]
    return {"cards": cards}


def _build_connections(data_root: Path, agent: Any = None) -> dict:
    """Build connections with brain, drone, lease, and surfaces. Each value is
    read from its source; what cannot be read is None, never a stand-in."""
    brain_model, drone_model = _brain_model(agent), _drone_model(data_root)
    brain = {"status": "connected" if brain_model else "unknown", "model": brain_model}
    drone = {"status": "chosen" if drone_model else "none", "model": drone_model, "href": "/drone/briefs"}
    try:
        from harness import whose_move
        move = whose_move.label(whose_move.current())
    except Exception:
        move = {"key": "unknown", "text": "Unknown"}
    lease = {"active": move.get("key") == "mine", "whose_move": move.get("key"), "summary": move.get("text")}
    surfaces = [
        {"id": "chat", "href": "/chat", "title": "Converse", "summary": "Speak with your mind"},
        {"id": "keys", "href": "/keys", "title": "Keys & Providers", "summary": "Provider and capability keys"},
        {"id": "backup", "href": "/backup", "title": "Backups & Vault", "summary": "Local exports & blind cloud sync"},
        {"id": "media", "href": "/media", "title": "Media Library", "summary": "Images, audio & documents by day"},
        {"id": "manifest", "href": "/manifest", "title": "Build Manifest", "summary": "The build ledger"},
        {"id": "fold", "href": "/fold", "title": "The Fold Card", "summary": "Lean Daily compression audit"},
        {"id": "delta", "href": "/delta", "title": "Delta Inspector", "summary": "Provider ring ladder vs cost"},
        {"id": "drone_briefs", "href": "/drone/briefs", "title": "Drone Briefs", "summary": "Worker drone communiques & sha256"},
        {"id": "root", "href": "/", "title": "The Tower", "summary": "Mind files, palace search & machinery"},
    ]
    return {"brain": brain, "drone": drone, "lease": lease, "surfaces": surfaces}


def _build_settings_help(data_root: Path) -> dict:
    """Build settings_help with skins, inspector, and manifest_count."""
    skins = [
        {"id": "obsidian-gold", "title": "Obsidian Gold", "preview": "Warm obsidian & amber gold", "--bg": "#0a0908", "--ink": "#f1ece2", "--amber": "#e8b878"},
        {"id": "starlight-silver", "title": "Starlight Silver", "preview": "Deep slate & starlight silver", "--bg": "#0d0d0f", "--ink": "#e8e6f0", "--amber": "#b8b0d8"},
        {"id": "forest-moss", "title": "Forest Moss", "preview": "Deep forest & moss green", "--bg": "#0a0f0a", "--ink": "#e8f0e8", "--amber": "#a8d8a8"},
    ]
    try:
        from harness.prompt_studio import RequestInspector
        _state = RequestInspector(data_root).get_state()
        inspector = {"armed": bool(_state.get("armed")), "captured": _state.get("capture") is not None,
                     "note": "Armed for the next call" if _state.get("armed") else "Not armed"}
    except Exception:
        inspector = {"armed": False, "captured": False, "note": "Not armed"}
    manifest_count = 0
    manifest_path = data_root / "memory" / "MANIFEST.md"
    if manifest_path.exists():
        try:
            manifest_count = sum(1 for l in manifest_path.read_text(encoding="utf-8").splitlines() if "id=" in l)
        except Exception:
            pass
    return {"skins": skins, "inspector": inspector, "manifest_count": manifest_count}


# ---------------------------------------------------------------------------
# Triad Shell (Mind · Memory · Knowledge) — see docs/SPEC_triad_shell.md
# ---------------------------------------------------------------------------

# Top horizontal triad pillars and their pillar-scoped in-place doors.
_TRIAD_PILLARS: list[dict] = [
    {
        "id": "mind",
        "label": "Mind",
        "default_door": "workspace",
        "doors": [
            {"id": "workspace", "label": "Converse"},
            {"id": "mission", "label": "Mission"},
            {"id": "your_mind", "label": "Identity & Soul"},
            {"id": "prompt_studio", "label": "Prompt Studio"},
            {"id": "connections", "label": "Brain & Drone"},
        ],
    },
    {
        "id": "memory",
        "label": "Memory",
        "default_door": "palace",
        "doors": [
            {"id": "palace", "label": "Palace"},
            {"id": "memory", "label": "Timeline & Recall"},
            {"id": "backup", "label": "Vault & Backups"},
        ],
    },
    {
        "id": "knowledge",
        "label": "Knowledge",
        "default_door": "skills",
        "doors": [
            {"id": "skills", "label": "Skills"},
            {"id": "scars", "label": "Scars & Grafts"},
            {"id": "media", "label": "Media"},
            {"id": "evidence", "label": "Evidence & Ledger"},
        ],
    },
]

# Triad-grouped Prompt Studio buckets. Sizes are measured by harness/prompt_anatomy.py, never listed here.
_PROMPT_STUDIO_BUCKETS: list[dict] = [
    {
        "id": "mind",
        "label": "Mind",
        "summary": "Core identity, constitution, and interiority",
        "layers": [
            {"id": "constitution", "title": "Constitution", "required": True},
            {
                "id": "soul_md",
                "title": "SOUL.md",
                "required": False,
                "sacrifice_warning": "Disabling SOUL.md removes your mind's identity and voice to save tokens.",
            },
        ],
    },
    {
        "id": "memory",
        "label": "Memory",
        "summary": "Palace wake-up, daily logs, and rolling history",
        "layers": [
            {"id": "palace_wakeup", "title": "Palace wake-up (L0/L1)", "required": False},
            {"id": "daily_logs", "title": "Daily logs", "required": False},
        ],
    },
    {
        "id": "knowledge",
        "label": "Knowledge",
        "summary": "Procedural skills, scars, and body truths",
        "layers": [
            {"id": "skills_index", "title": "Skills index", "required": False},
            {"id": "scars_md", "title": "Scar tissue", "required": False},
        ],
    },
]


def _copy_pillar(pillar: dict) -> dict:
    """Deep-enough copy so callers cannot mutate the module-level template."""
    return {
        "id": pillar["id"],
        "label": pillar["label"],
        "default_door": pillar["default_door"],
        "doors": [dict(door) for door in pillar["doors"]],
    }


def _copy_bucket(bucket: dict) -> dict:
    copied = {k: v for k, v in bucket.items() if k != "layers"}
    copied["layers"] = [dict(layer) for layer in bucket["layers"]]
    return copied


def _parse_skill(md_path: Path) -> dict:
    """Return {id, title, summary} for one skill markdown file.

    ``title`` is the first markdown heading text (falling back to the file
    stem) and ``summary`` is the first non-heading body line.
    """
    title = ""
    summary = ""
    try:
        text = md_path.read_text(encoding="utf-8")
    except Exception:
        text = ""
    seen_heading = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("---"):
            continue
        if line.startswith("#"):
            if not seen_heading:
                title = line.lstrip("#").strip()
                seen_heading = True
            continue
        if seen_heading and not summary:
            summary = line
            break
    if not title:
        title = md_path.stem
    return {"id": md_path.stem, "title": title, "summary": summary}


def _build_triad_skills(data_root: Path) -> list[dict]:
    """Live skills list for Knowledge -> Skills door, sorted by file stem."""
    skills_dir = data_root / "skills"
    if not skills_dir.is_dir():
        return []
    try:
        md_files = sorted(skills_dir.glob("*.md"), key=lambda p: p.stem)
    except Exception:
        return []
    return [_parse_skill(md_file) for md_file in md_files]


def _build_triad(data_root: Path) -> dict:
    """Build the Triad Shell backend payload: pillars, prompt studio, skills."""
    return {
        "pillars": [_copy_pillar(p) for p in _TRIAD_PILLARS],
        "prompt_studio": {"buckets": [_copy_bucket(b) for b in _PROMPT_STUDIO_BUCKETS]},
        "skills": _build_triad_skills(Path(data_root)),
    }
