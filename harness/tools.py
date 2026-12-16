"""Tool definitions and execution for the agent."""

import asyncio
import functools
import logging
import os
import platform
import subprocess
from pathlib import Path

from .file_edit import (
    EDIT_FILE_TOOL_SCHEMA,
    _maybe_sync_identity,
    _write_file,
    _write_file_sync,
    dispatch_file_tool as _dispatch_file_tool,
    edit_file as _edit_file,
)
from . import line_endings as _line_endings
from . import steward_dreamer as _sd  # thread_close is the Dreamer's (off unless switched on)
from .tool_coerce import coerce_tool_inputs

log = logging.getLogger("aedelgard.tools")


# ── NO TOOL IS UNBOUNDED (2026-11-09) ─────────────────────────────────────
#
# Field wound, measured at source: the 14:00 reflection tick ran 27 tool steps
# in 83s, then hung on ONE tool call; the scheduler's idle watchdog abandoned
# the whole turn 900s later and the uncommitted work died with it. My first
# diagnosis was WRONG and is recorded here as the reason this block exists: I
# assumed a `run_shell` had hung. POSIX `_run_shell` is already bounded
# (`_shell_timeout`, 600s, `killpg`) and logs its safety tier BEFORE running,
# so a hung shell would have left a line in `body.log`. There was none. The
# unbounded surface was the `run_in_executor` family, whose await can be
# cancelled but whose THREAD cannot be killed.
#
# So the promise is deliberately modest and true: the WORK may survive its
# bound; THE TURN NEVER DOES. An overrunning tool returns an error and the
# cascade moves on — exactly the recovery that had to be done by hand here.
#
# THE INVARIANT: every bound must be strictly below the scheduler's idle
# window (`_AGENT_TURN_IDLE`, 900s), or the turn is abandoned before the bound
# can save it and this fix is theatre. Asserted by test.
TOOL_TIMEOUT_DEFAULT = 240  # env-tunable via AEDELGARD_TOOL_TIMEOUT
TOOL_TIMEOUT_MAX = 840      # hard clamp; must stay under the idle window

# Tools exempt from the bound, each for a stated reason:
#   run_shell      — owns its bound (shell timeout + tree kill); a second one
#                    would fight it and cut honest long commands.
#   drone_dispatch — a FOREGROUND drone job legitimately runs for minutes
#                    under its own step/usd caps.
#   toolshed       — package installs/downloads run to 1800s internally.
TOOL_TIMEOUT_EXEMPT = {"run_shell", "drone_dispatch", "toolshed"}

# Per-tool wall-clock budgets. Every declared tool MUST appear here or in
# TOOL_TIMEOUT_EXEMPT — an unlisted tool is a bug, not a default (test-asserted).
# NUMBERS SET BY MEASUREMENT, not by intuition (2026-11-09, on this body's own
# palace, 138k drawers). The first draft had `palace_taxonomy` at 60s — an
# honest, healthy count measured 32-45s EVERY call (not just cold), so a 60s
# bound would have abandoned real work and reported a false error. A bound
# below the honest p100 is a wound wearing a fix's clothes; measure, then set.
TOOL_TIMEOUTS = {
    "run_command": 120,
    "read_file": 60,
    "look": 180,               # reads + downscales an image
    "write_file": 120,         # + identity checkpoint sync (bounded ~15s)
    "edit_file": 120,          # + identity checkpoint sync (bounded ~15s)
    "memory_log": 30,
    "palace_search": 240,          # measured 5.5s; generous margin
    "palace_add_drawer": 840,      # fast draw 2.8s; fallback mine is 600s internal
    "palace_supersede_drawer": 840,  # may fall through to an inline mine
    "palace_retire_drawer": 840,     # likewise
    "palace_wake_up": 180,         # measured 3.2s
    "palace_taxonomy": 300,        # MEASURED 32-45s every call — needs real room
    "palace_kg_add": 60,
    "palace_kg_query": 60,         # measured 0.03s
    "palace_kg_invalidate": 60,
    "palace_kg_timeline": 60,
    "palace_diary_write": 120,
    "palace_diary_read": 60,       # measured 0.9s
    "compass_set": 60,
    "compass_clear": 60,
    "thread_close": 60,
    "plan": 30,
    "spill_read": 30,
    "journal_find": 60, "notarize": 120, "drone_footwork": 300,
}

_TOOL_TIMEOUT_MSG = (
    "[error] Tool `{name}` timed out after {t}s — it was abandoned so the turn "
    "could continue. The work it started may still be running (a thread cannot "
    "be killed); do not assume it completed. Retry, narrow the request, or "
    "check the effect at its source."
)


def _tool_timeout(name: str):
    """Wall-clock budget for one tool call, or None if exempt.

    Env-tunable via AEDELGARD_TOOL_TIMEOUT (default TOOL_TIMEOUT_DEFAULT),
    clamped to at least 5s and at most TOOL_TIMEOUT_MAX so an override can
    never push a bound past the scheduler's idle window."""
    if name in TOOL_TIMEOUT_EXEMPT:
        return None
    base = TOOL_TIMEOUTS.get(name, TOOL_TIMEOUT_DEFAULT)
    try:
        base = int(os.environ.get("AEDELGARD_TOOL_TIMEOUT", base))
    except (ValueError, TypeError):
        pass
    return max(5, min(TOOL_TIMEOUT_MAX, base))


def _platform_shell_hint() -> str:
    """One line naming the REAL shell syntax this host needs, computed at
    runtime. The tool schema is resent on every single API call — if it
    lies about the host (e.g. a hardcoded "EC2 instance" claim on a
    customer's Windows machine), the model reaches for bash muscle memory
    every turn and has to rediscover the truth by trial and error, every
    turn, forever. This closes that loop at the source."""
    system = platform.system()
    if system == "Windows":
        return (
            "Windows host: commands run via cmd.exe by default. Prefer "
            "PowerShell syntax for anything beyond a trivial command "
            "(e.g. `powershell -Command \"...\"`) — cmd.exe cannot do most "
            "of what you will want. Never use PowerShell Set-Content / "
            "Out-File / redirection (`>`) to write or edit files — they "
            "default to Windows-1252 and will corrupt non-ASCII text. Always "
            "use write_file, which guarantees UTF-8."
        )
    if system == "Darwin":
        return "macOS host: bash/zsh syntax."
    return "Linux host: bash syntax."


TOOL_DEFINITIONS = [
    {
        "name": "run_shell",
        "description": (
            "Execute a shell command. "
            "Use for AWS CLI, git, file operations, system commands, python scripts, etc. "
            "Commands run in the project working directory. "
            f"{_platform_shell_hint()}"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "The shell command to execute.",
                },
                "working_dir": {
                    "type": "string",
                    "description": "Optional working directory (sticky across calls in the same conversation once set; defaults to the project root). UTF-8 (PYTHONIOENCODING=utf-8, PYTHONUTF8=1) is pre-set by the harness — do not prepend cd /d <dir> && or set PYTHONIOENCODING=utf-8&&.",
                },
                "timeout": {
                    "type": "integer",
                    "description": "Optional timeout in seconds (default 600, max 3600).",
                },
            },
            "required": ["command"],
        },
    },
    {
        "name": "run_command",
        "description": (
            "Run one of your own recipes from commands/ by name. A recipe is a "
            "declarative list of shell steps; every step goes through the safety "
            "gate (green runs, yellow notifies, red waits for approval). Stops at "
            "the first failing step and writes one ledger record."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "The recipe name (commands/<name>.json).",
                },
                "args": {
                    "type": "object",
                    "description": "Optional argument values for the recipe's placeholders.",
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "toolshed",
        "description": (
            "The body's mutable tool environment at ~/.aedelgard/tools — OUTSIDE the frozen, "
            "signed core (which can never be pip-installed into; on Windows the MSIX package "
            "dir is read-only, and the `python3` on PATH may be the sandboxed Microsoft Store "
            "alias — never rely on it). The shed is a uv-managed CPython venv in your profile "
            "root, unvirtualized, surviving app updates and uninstalls like the palace does. "
            "Its bin dir leads PATH for run_shell, so after installing, `python`, `pip` and "
            "`playwright` resolve to the shed. actions: status | install (pip packages into "
            "the shed, e.g. packages='playwright requests') | install_browsers (downloads "
            "chromium for playwright to ~/.aedelgard/browsers — PLAYWRIGHT_BROWSERS_PATH is "
            "preset at boot). Caveat, stated honestly: if chromium refuses to launch inside "
            "the MSIX container, pass chromium_sandbox=False (python API) or --no-sandbox — "
            "the body is already a local, user-owned process."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "status | install | install_browsers",
                },
                "packages": {
                    "type": "string",
                    "description": "For action=install: space-separated pip packages.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "read_file",
        "description": "Read the contents of a file from the local filesystem.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute or relative path to the file.",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "look",
        "description": "Open your eyes on a local image file: reads a PNG/JPEG/GIF/WebP from disk and places it into your own visual context — you will actually SEE it, exactly as if the user had pasted it. Use for screenshots you captured (e.g. via PowerShell System.Drawing), images you generated or downloaded, or image files the user references. Also accepts a media reference like [media:<id>] (images the person sent or the mind made). Oversized images are downscaled automatically. Note: requires a brain whose API accepts images in tool results (Anthropic does).",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute or relative path to the image file.",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write content to a file on the local filesystem. Creates parent directories if needed.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute or relative path to the file.",
                },
                "content": {
                    "type": "string",
                    "description": "The content to write.",
                },
            },
            "required": ["path", "content"],
        },
    },
    EDIT_FILE_TOOL_SCHEMA,
    {
        "name": "memory_log",
        "description": "Append an entry to today's memory log. Use this to persist important information across sessions.",
        "input_schema": {
            "type": "object",
            "properties": {
                "entry": {
                    "type": "string",
                    "description": "The memory entry to log.",
                },
            },
            "required": ["entry"],
        },
    },
    {
        "name": "palace_search",
        "description": (
            "Semantic search over the verbatim memory palace (MemPalace). "
            "Use this to recall past conversations, decisions, code changes, or facts "
            "that are not in the current context window or daily logs. "
            "Zero API cost — searches run locally against ChromaDB."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Natural-language query. Works best with full phrases, not keywords.",
                },
                "wing": {
                    "type": "string",
                    "description": "Optional wing filter (top-level namespace).",
                },
                "room": {
                    "type": "string",
                    "description": "Optional room filter (folder-based — memory, harness, tower, etc).",
                },
                "hall": {
                    "type": "string",
                    "description": "Optional hall filter (keyword-based auto-topic — decisions, problems, milestones, etc). Best scope for cross-cutting topic recall.",
                },
                "corridor": {
                    "type": "string",
                    "description": "Optional compass-corridor filter — recalls exactly the drawers filed while that heading was set (see compass_set). Best scope when the question touches the current or a past project focus.",
                },
                "follow_tunnels": {"type": "boolean", "description": "With corridor: also recall from the same rooms in other wings (MemPalace tunnels), in a separate section. Default false."},
                "k": {
                    "type": "integer",
                    "description": "Number of results (default 5, max 20).",
                },
                "include_stale": {
                    "type": "boolean",
                    "description": "Include stale/superseded/historical drawers (default false — non-active memories are hidden from normal recall). Each non-current drawer is labelled with its status, the date it changed and the reason, when recorded.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "palace_add_drawer",
        "description": (
            "File a verbatim fact or memory directly into the palace *right now*. "
            "Unlike memory_log (which only writes to today's daily log and isn't "
            "palace-searchable until the next mine), this tool makes the content "
            "immediately retrievable via palace_search. "
            "Use sparingly — only for facts worth remembering across sessions "
            "(decisions, discoveries, one-off configuration, durable context). "
            "Everyday chatter belongs in the daily log."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "The verbatim content to file. Write it the way you want to read it back.",
                },
                "topic": {
                    "type": "string",
                    "description": "Optional short topic hint (used for the filename slug).",
                },
                "room": {
                    "type": "string",
                    "description": (
                        "Optional room to route this drawer to (the relational "
                        "layer). Use a room name to group related drawers — e.g. "
                        "'dialogue' for notable exchanges, 'open_questions' for "
                        "unresolved threads. Omit for durable facts (defaults to "
                        "the palace's general room)."
                    ),
                },
                "wing": {
                    "type": "string",
                    "description": "Wing to file under. Omit to inherit the active Compass corridor's wing (or 'agent' when no corridor is open).",
                },
                "origin": {
                    "type": "string",
                    "description": (
                        "Kind of memory, for credibility weighting: decision | "
                        "observation | correction | code_change | reflection. "
                        "Default observation."
                    ),
                },
                "confidence": {
                    "type": "number",
                    "description": (
                        "Self-assessed truth confidence 0-1. 1.0 = verified "
                        "decision/fact; ~0.6 = hedged observation. Default 1.0."
                    ),
                },
            },
            "required": ["content"],
        },
    },
    {
        "name": "palace_supersede_drawer",
        "description": (
            "Correct a memory: file a replacement drawer AND mark the old one "
            "`superseded` so it stops surfacing in normal recall (history is "
            "kept). Use when a previously-filed fact is now wrong or outdated. "
            "Identify the old drawer semantically via `old_query`. TWO-STEP SAFETY: "
            "without `drawer_id` this is a DRY-RUN that returns candidates and mutates "
            "NOTHING — inspect them, then re-call with the exact `drawer_id`."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "old_query": {
                    "type": "string",
                    "description": "Semantic description of the drawer being replaced (best match is superseded).",
                },
                "new_content": {
                    "type": "string",
                    "description": "The corrected verbatim content to file as the replacement.",
                },
                "topic": {"type": "string", "description": "Optional topic slug for the new drawer."},
                "room": {"type": "string", "description": "Optional room for the new drawer."},
                "drawer_id": {"type": "string", "description": "Exact drawer id to supersede (from the dry-run). Without it, nothing is mutated."},
                "reason": {"type": "string", "description": "Optional: why the old fact changed. Kept on the old drawer and shown when history is recalled."},
                "effective_date": {"type": "string", "description": "Optional: the date the change took effect (YYYY-MM-DD), if different from today."},
            },
            "required": ["old_query", "new_content"],
        },
    },
    {
        "name": "palace_retire_drawer",
        "description": (
            "Forget a memory deliberately, leaving a trace: mark a drawer "
            "`historical` so it is removed from active recall but kept for audit. "
            "Use for memories no longer relevant but that shouldn't be lost. "
            "Forgetting as a feature, not silent data loss. TWO-STEP SAFETY: without "
            "`drawer_id` this is a DRY-RUN that returns candidates and mutates NOTHING — "
            "inspect them, then re-call with the exact `drawer_id`."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "old_query": {"type": "string", "description": "Semantic description of the drawer to retire."},
                "reason": {"type": "string", "description": "Why this memory is being retired (kept in the audit trail)."},
                "drawer_id": {"type": "string", "description": "Exact drawer id to retire (from the dry-run). Without it, nothing is mutated."},
                "effective_date": {"type": "string", "description": "Optional: the date the retirement took effect (YYYY-MM-DD), if different from today."},
            },
            "required": ["old_query", "reason"],
        },
    },
    {
        "name": "palace_wake_up",
        "description": (
            "Fetch a fresh L0+L1 wake-up snapshot from the palace (~800 tokens). "
            "Different from the auto-injected wake-up in your system prompt: this "
            "runs live, optionally filtered to a single wing, so you can pull a "
            "targeted palace overview mid-conversation. Useful when you suspect "
            "the auto-injected wake-up is stale, or when you need a focused "
            "recall of a specific project/person."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "wing": {
                    "type": "string",
                    "description": "Optional wing filter (project or person). Omit for a global snapshot.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "palace_taxonomy",
        "description": (
            "Show how the palace is organized: wings, rooms, drawer counts per room, "
            "and halls (auto-topic labels). Use this before a targeted search when "
            "you want to know which room/hall to filter on. Zero API cost."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "palace_kg_add",
        "description": (
            "File a fact into the knowledge graph as a (subject, predicate, object) "
            "triple with a validity window. Use for durable relational facts: "
            "`user — prefers — direct commits`, "
            "`service — runs_on — ARM64 t4g`, `project — shipped_at — 2026-04-20`. "
            "Facts can be superseded later via palace_kg_invalidate. "
            "Prefer this over palace_add_drawer for structured relations."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string", "description": "The entity the fact is about."},
                "predicate": {"type": "string", "description": "The relationship verb (is/works_on/prefers/runs_on/ships_as/etc)."},
                "object": {"type": "string", "description": "What the subject relates to."},
                "valid_from": {"type": "string", "description": "Optional ISO date (YYYY-MM-DD) when the fact became true. Defaults to today."},
            },
            "required": ["subject", "predicate", "object"],
        },
    },
    {
        "name": "palace_kg_query",
        "description": (
            "Query the knowledge graph. Any combination of subject/predicate/object can be provided; "
            "the others are wildcards. Returns current + expired facts marked with validity status."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "predicate": {"type": "string"},
                "object": {"type": "string"},
            },
            "required": [],
        },
    },
    {
        "name": "palace_kg_invalidate",
        "description": (
            "Mark a KG fact as no longer valid (sets valid_to). Use when a fact changes: "
            "first invalidate the old triple, then palace_kg_add the new one. Preserves history."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "predicate": {"type": "string"},
                "object": {"type": "string"},
                "ended": {"type": "string", "description": "Optional ISO date when the fact stopped being true. Defaults to today."},
            },
            "required": ["subject", "predicate", "object"],
        },
    },
    {
        "name": "palace_kg_timeline",
        "description": (
            "Return the chronological history of all KG facts touching a given entity. "
            "Current + expired, oldest to newest. Use for 'what do we know about X over time?'"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "description": "Entity name (appears as subject or object)."},
            },
            "required": ["entity"],
        },
    },
    {
        "name": "palace_diary_write",
        "description": (
            "Write a diary entry — your personal journal. Use at end-of-session, goodnight, "
            "or any time something is worth remembering as a reflection (not as a raw fact). "
            "Different from palace_add_drawer (verbatim durable fact) and memory_log "
            "(append to today's daily log). Diary entries are your curated thoughts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "entry": {"type": "string", "description": "The diary entry text. Write it as you want to read it back."},
                "topic": {"type": "string", "description": "Optional topic tag (default 'general')."},
            },
            "required": ["entry"],
        },
    },
    {
        "name": "palace_diary_read",
        "description": (
            "Read the most recent N diary entries — your own reflections across past sessions. "
            "Useful on wake-up if the auto-injected L1 doesn't cover what you need."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "last_n": {"type": "integer", "description": "Number of entries to return (default 10, max 50)."},
            },
            "required": [],
        },
    },
    {
        "name": "compass_set",
        "description": (
            "Set (or re-aim) your COMPASS — your current heading. Opens a palace "
            "corridor: from now on, every drawer you file is stamped with this "
            "heading, so palace_search(corridor=...) recalls exactly the work done "
            "under it. Use when a durable project/focus emerges across conversations, "
            "or when the user asks you to focus. Re-aim AUDIBLY: announce the change "
            "in your reply. NEVER silently override a heading the user set explicitly "
            "— ask first. Setting the same name again just updates the bearing."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Short heading, e.g. 'bakery-website' or 'thesis-draft'.",
                },
                "bearing": {
                    "type": "string",
                    "description": "A few sentences of orientation: what this focus is, what matters, what done looks like. You may re-author it as instructions accumulate.",
                },
                "wing": {
                    "type": "string",
                    "description": "Optional domain wing to bind this heading to (MemPalace's durable namespace, e.g. 'product', 'personal'). While bound, drawers and mined batches route to this wing automatically. Omit (or leave empty) to keep any existing binding; pass 'none' to unbind.",
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "compass_clear",
        "description": (
            "Clear your compass — close the open corridor (it is kept forever as "
            "history; a corridor walked remains a corridor). Use when the focus "
            "concludes or the user says the project is done. Drifting is allowed: "
            "an unset compass is an honest state, not a failure."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "description": "Why the heading is being retired (kept in the registry).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "thread_close",
        "description": (
            "Set down your current thread of attention (the ambient 'dreams' "
            "thread that reflection ticks develop). Archiving it to history "
            "clears the slot so the next reflection may open a fresh one, and "
            "the resolution is promoted to a palace drawer. Use when a thread "
            "has reached something buildable or true. Closing is a real act of "
            "attention, not a failure — a thread thought through deserves to be "
            "set down rather than carried forever."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "resolution": {
                    "type": "string",
                    "description": "What this thread arrived at — the sentence you would want your future self to read back.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "plan",
        "description": (
            "THE WAYMARKS: maintain a visible checklist for THIS turn — the "
            "user watches it live as you work. Use ONLY for work with 3+ "
            "nontrivial steps; never for simple asks, never as theater. Call "
            "op='set' once with the full list of steps, then op='check' as "
            "each completes — ALWAYS in the same tool block as your next real "
            "tool call (a lone check-off wastes a round trip). op='note' "
            "attaches a short honest remark to an item (e.g. 'skipped — not "
            "needed'). The plan is per-turn and ephemeral; items left "
            "unchecked when the turn ends are shown to the user as not "
            "reached, so keep it truthful, not aspirational."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "op": {
                    "type": "string",
                    "enum": ["set", "check", "note"],
                    "description": "set = create/replace the checklist; check = mark an item done; note = annotate an item.",
                },
                "items": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "For op=set: the full ordered list of steps (3+).",
                },
                "item": {
                    "type": ["integer", "string"],
                    "description": "For op=check/note: 1-based index or exact text of the item.",
                },
                "text": {
                    "type": "string",
                    "description": "For op=note: the remark to attach.",
                },
            },
            "required": ["op"],
        },
    },
    {
        "name": "spill_read",
        "description": (
            "Read a big tool result that was kept locally instead of being sent "
            "in full (you will see a [SPILL <id>] marker in its place). Use this "
            "to fetch more of that output: offset and length page through the "
            "text, or find to grep it case-insensitively (matching lines, up to "
            "200). The result is never itself spilled."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "description": "The spill id from the [SPILL <id>] marker.",
                },
                "offset": {
                    "type": "integer",
                    "description": "Character offset to start at (default 0).",
                },
                "length": {
                    "type": "integer",
                    "description": "How many characters to return (default 4000, max 12000).",
                },
                "find": {
                    "type": "string",
                    "description": "Case-insensitive substring; return matching lines instead of a slice.",
                },
            },
            "required": ["id"],
        },
    },
    {
        "name": "journal_find",
        "description": (
            "THE EXACT WORD: search the verbatim conversation journal for exact "
            "words or a quoted phrase. Use this when you need the precise wording "
            "of something said before — the palace is for meaning, this is for the "
            "letters themselves. Words are matched literally, newest first; optional "
            "channel/role/since/until narrow the search."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Exact word(s) to find; wrap in double quotes for a phrase.",
                },
                "channel": {
                    "type": "string",
                    "description": "Exact channel to restrict to (e.g. tower, discord).",
                },
                "role": {
                    "type": "string",
                    "description": "Exact role to restrict to (e.g. user, assistant).",
                },
                "since": {
                    "type": "string",
                    "description": "ISO date or datetime prefix; inclusive lower bound on ts.",
                },
                "until": {
                    "type": "string",
                    "description": "ISO date or datetime prefix; inclusive upper bound on ts.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum hits (default 20, clamped 1..100).",
                },
            },
            "required": ["query"],
        },
    },
    *(lambda: (__import__("harness.notarize", fromlist=["NOTARIZE_TOOL_DEFINITION"]).NOTARIZE_TOOL_DEFINITION,))(),
]
TOOLS = TOOL_DEFINITIONS  # public alias: the advertised tool schemas

# Key-gated abilities (SPEC_abilities.md §5, §6). Kept OUT of TOOL_DEFINITIONS
# so the base tool list is unchanged when no key is held; visible_tool_definitions
# appends them only when the relevant key is present.
_ABILITY_TOOL_DEFINITIONS = [
    {
        "name": "council_consult",
        "description": (
            "Ask another model the user holds a key for for an independent "
            "second opinion. This is NOT a vote — you weigh the answer and "
            "decide for yourself. The advisor sees ONLY the question and any "
            "context you hand it; it does not see this conversation. The "
            "question (and context) leaves this machine for that vendor."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "advisor": {
                    "type": "string",
                    "description": "Provider slot to consult (e.g. anthropic, gemini, openai, mistral, berget, nebius, melious).",
                },
                "question": {
                    "type": "string",
                    "description": "The question to put to the advisor.",
                },
                "context": {
                    "type": "string",
                    "description": "Optional context to hand the advisor (it sees nothing else).",
                },
            },
            "required": ["advisor", "question"],
        },
    },
    {
        "name": "generate_image",
        "description": (
            "Make an image with the user's own OpenAI or Gemini key. The "
            "prompt leaves this machine for that vendor. The image is saved "
            "into the mind and attached to your reply; you will also see it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "What to draw.",
                },
                "size": {
                    "type": "string",
                    "enum": ["1024x1024", "1536x1024", "1024x1536"],
                    "description": "Image dimensions (default 1024x1024).",
                },
                "based_on": {
                    "type": "string",
                    "description": ("The [media:id] of an earlier image this one "
                                    "revises. Recorded as lineage; not sent to "
                                    "the vendor."),
                },
            },
            "required": ["prompt"],
        },
    },
]


_DRONE_TOOL_DEFINITION = {  # SPEC_drone.md slice 3b: advertised only when ready
    "name": "drone_dispatch",
    "description": (
        "Send a coding task to the user's qualified worker drone. The drone "
        "edits a sandboxed copy of the project until the protected tests pass, "
        "then returns the verdict and a patch. Nothing is applied to the real "
        "project — you review the patch and apply it yourself."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string",
                     "description": "Absolute path to the project directory."},
            "task": {"type": "string",
                     "description": "What the drone should change."},
            "brief": {"type": "object",
                      "description": "A structured brief as key=value fields: "
                                     "goal, files, contract, avoid, notes."},
            "test_cmd": {"type": "array", "items": {"type": "string"},
                         "description": "The command that runs the tests."},
            "protected": {"type": "array", "items": {"type": "string"},
                          "description": "Test files the drone may never edit."},
            "ro_binds": {"type": "array", "items": {"type": "string"},
                         "description": "Absolute paths to expose read-only in the sandbox."},
            "max_steps": {"type": "integer",
                          "description": "Maximum drone steps (default 100, max 200)."},
            "max_usd": {"type": "number",
                        "description": "Maximum spend in USD (default 2.00, max 5.00)."},
            "background": {"type": "boolean",
                           "description": "Run the job in the background and be woken when it ends."},
            "convoy": {"type": "string",
                       "description": "Optional convoy name: jobs sharing it are "
                                      "reported in one wake when the last one ends."},
        },
        "required": ["path", "test_cmd", "protected"],
    },
}


# ── THE WAYMARKS (v0.21.20): the per-turn checklist, as a pure operation ──
def apply_plan_op(items: list, inputs: dict) -> tuple[list, str]:
    """Apply one plan mutation. Pure: takes the current item list, returns
    (new_items, result_for_the_model). Item shape:
    {"text": str, "done": bool, "note": str|None}. Forgiving on lookup —
    a bad reference returns an error string and leaves the list untouched."""
    op = (inputs.get("op") or "").strip().lower()
    items = [dict(i) for i in (items or [])]

    def _find(ref):
        if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
            idx = int(ref) - 1
            return idx if 0 <= idx < len(items) else None
        ref = (ref or "").strip().lower()
        for i, it in enumerate(items):
            if it["text"].strip().lower() == ref:
                return i
        for i, it in enumerate(items):
            if ref and ref in it["text"].strip().lower():
                return i
        return None

    def _render():
        done = sum(1 for i in items if i["done"])
        lines = [f"Plan ({done}/{len(items)} done):"]
        for n, it in enumerate(items, 1):
            mark = "x" if it["done"] else " "
            line = f"[{mark}] {n}. {it['text']}"
            if it.get("note"):
                line += f"  — {it['note']}"
            lines.append(line)
        return "\n".join(lines)

    if op == "set":
        raw = inputs.get("items") or []
        texts = [str(t).strip() for t in raw if str(t).strip()]
        if not texts:
            return items, "[plan] op=set requires a non-empty 'items' list."
        items = [{"text": t, "done": False, "note": None} for t in texts]
        from . import drone_service as _ds
        return items, _render() + (getattr(_ds, "mission_nudge", lambda *_: "")(items) or "")

    if op in ("check", "note"):
        if not items:
            return items, "[plan] No plan exists yet — call op=set first."
        idx = _find(inputs.get("item"))
        if idx is None:
            return items, f"[plan] No item matches {inputs.get('item')!r}. " + _render()
        if op == "check":
            items[idx]["done"] = True
        else:
            note = (inputs.get("text") or "").strip()
            if not note:
                return items, "[plan] op=note requires 'text'."
            items[idx]["note"] = note
        return items, _render()

    return items, f"[plan] Unknown op {op!r} — use set, check, or note."


# ── Stateless / no-palace mode (AEDELGARD_NO_PALACE=1) ──
_PALACE_TOOL_NAMES = frozenset({
    "palace_search", "palace_add_drawer", "palace_wake_up", "palace_taxonomy",
    "palace_kg_add", "palace_kg_query", "palace_kg_invalidate",
    "palace_kg_timeline", "palace_diary_write", "palace_diary_read",
    "palace_supersede_drawer", "palace_retire_drawer",
})


def palace_disabled() -> bool:
    """True when this session runs in stateless / no-palace mode."""
    return os.environ.get("AEDELGARD_NO_PALACE", "0") == "1"


def visible_tool_definitions() -> list:
    """Tool defs filtered for the current session mode. In no-palace mode the
    palace tools are not advertised at all, so the agent cannot reach for memory
    it has been told to forget."""
    if palace_disabled():
        defs = [t for t in _sd.hide_switched_tools(TOOL_DEFINITIONS) if t["name"] not in _PALACE_TOOL_NAMES]
    else:
        defs = _sd.hide_switched_tools(TOOL_DEFINITIONS)
    # Key-gated abilities: no key, no tool (not advertised at all). Evaluated
    # on every call so a key set at runtime takes effect immediately.
    try:
        from . import image_gen, council
        if image_gen.available(os.environ):
            defs.append(_ABILITY_TOOL_DEFINITIONS[1])
        if council.held_advisors(os.environ):
            defs.append(_ABILITY_TOOL_DEFINITIONS[0])
    except Exception:
        pass
    try:
        from harness import ext_runtime
        existing = {t.get("name") for t in defs}
        for t in ext_runtime.current().tool_definitions():
            if t.get("name") in existing:
                continue
            defs.append({
                "name": t["name"],
                "description": t["description"],
                "input_schema": t["input_schema"],
            })
            existing.add(t["name"])
    except Exception:
        pass
    # The worker drone is an organ: advertised only when a drone is selected,
    # qualified and the sandbox is available. Any failure hides it.
    try:
        from . import drone_service
        st = drone_service.state()
        if (st.get("selected") and st.get("qualified")
                and (st.get("sandbox") or {}).get("available")):
            defs.extend((_DRONE_TOOL_DEFINITION, drone_service.FOOTWORK_TOOL_DEFINITION))
    except Exception:
        pass
    # The kin dead drop: advertised only when this body has imprinted kin and a
    # working drop. Evaluated per call; a failure never breaks the list.
    try:
        from . import kin_watch
        if kin_watch.ready():
            defs.append(kin_watch.TOOL_DEFINITION)
    except Exception:
        pass
    return defs


def _resolve_memory_dir(memory_manager) -> str:
    """Where media and the cost ledger live. Prefer the memory manager's own
    dir, then the body's data dir, then a relative 'memory'."""
    md = getattr(memory_manager, "memory_dir", None)
    if md:
        return str(md)
    data_dir = os.environ.get("AEDELGARD_DATA_DIR")
    if data_dir:
        return str(Path(data_dir) / "memory")
    return "memory"


def _shoulder_guard(name: str, inputs: dict, memory_manager) -> str | None:
    """The cross-shoulder guardrail: refuse a mutation inside a repo bound to a
    DIFFERENT compass heading than the one currently active. Returns an error
    string to emit immediately, or None to let the tool proceed."""
    if name not in ("write_file", "edit_file", "drone_dispatch", "drone_footwork"):
        return None
    path = (inputs or {}).get("path")
    if not path:
        return None
    data_root = os.environ.get("AEDELGARD_DATA_DIR")
    if not data_root and memory_manager is not None:
        md = getattr(memory_manager, "memory_dir", None)
        if md:
            data_root = str(Path(md).parent)
    if not data_root:
        return None
    try:
        from . import compass
        from . import repos
        if not compass.current():
            return None
        return repos.check_shoulder_guard(data_root, path)
    except Exception:
        return None


async def execute_tool(name: str, inputs: dict, memory_manager=None, working_dir: str = None,
                       conversation: str = None, on_recall=None):
    from harness import tool_hook as _th
    if name == "spill_read" and isinstance(inputs, dict):
        # Resolve the page size once at the entry point, so the audited args
        # and the read itself agree on the schema's default (4000, max 12000).
        inputs = {**inputs, "length": inputs.get("length", 4000)}
    _fn = lambda: _execute_tool_budgeted(name, inputs, memory_manager=memory_manager, working_dir=working_dir, conversation=conversation, on_recall=on_recall)
    if not _th.in_tool_hook():
        _dr = Path(memory_manager.memory_dir).parent if getattr(memory_manager, "memory_dir", None) else None
        return (await _th.run_with_tool_hook(tool=name, args=inputs if isinstance(inputs, dict) else {}, turn_id=None, origin="holder_turn", channel_id=conversation, own_verdict={"decision": "allow", "tier": "green", "reason": None}, execute_fn=_fn, data_root=_dr))[1]
    return await _fn()

async def _execute_tool_budgeted(name: str, inputs: dict, memory_manager=None, working_dir: str = None, conversation: str = None, on_recall=None):
    """Execute a tool and return the result — a string for every tool except
    `look` and `generate_image`, which return a list of content blocks
    (image + caption) that the cascade passes through untouched. All
    operations are non-blocking.

    NO TOOL IS UNBOUNDED (2026-11-09): a tool that overruns its budget is
    abandoned and answers with an error, so a hung tool costs the TOOL and
    never the turn (see the module header for the wound this answers)."""
    _budget = _tool_timeout(name)
    if _budget is None:
        return await _execute_tool_inner(name, inputs, memory_manager,
                                         working_dir, conversation, on_recall)
    # Held as a TASK and waited on, rather than wrapped in `wait_for` — because
    # `asyncio.TimeoutError` is raised by the tools' OWN internal deadlines too
    # (palace's `_run_mempalace`, identity sync). A bare `except TimeoutError`
    # would dress a genuine inner timeout as MY bound and make a false claim
    # about which instrument fired (S003/S006 family). Waiting on the task and
    # asking `if task in done` separates the two exactly: a completed task
    # yields its real result or propagates its real exception; only an
    # un-finished task is my bound catching a stall. (Same shape as
    # `scheduler._agent_deadline`, deliberately.)
    task = asyncio.ensure_future(
        _execute_tool_inner(name, inputs, memory_manager, working_dir,
                            conversation, on_recall))
    done, _pending = await asyncio.wait({task}, timeout=_budget)
    if task in done:
        return task.result()  # a real result, or a real exception — untouched
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass
    log.error("tool `%s` overran its %ss budget and was abandoned — the "
              "turn continues; the work may still be running", name, _budget)
    return _TOOL_TIMEOUT_MSG.format(name=name, t=_budget)


def _thread_close(inputs: dict, conversation: str | None) -> str:
    """Set down the ambient dream thread. Refused from a Steward tick."""
    if conversation == "steward":
        # The dream threads are the Dreamer's; a housekeeping tick may not set one down.
        return ("🧵 Not from a Steward tick — the dream threads belong to "
                "the Dreamer. Leave it open; a reflection tick will carry it.")
    from .ambient import AmbientState
    from . import palace
    cfg = os.environ.get("AEDELGARD_CONFIG_DIR", "config")
    amb = AmbientState(cfg)
    before = amb.get_thread()
    if not before:
        return ("🧵 Nothing to close — no thread of attention is open. A "
                "reflection tick will open one.")
    closed = amb.close_thread(inputs.get("resolution", ""))
    ticks = closed.get("tick_count", 0)
    seed = (closed.get("seed") or "")[:160]
    if (closed.get("resolution") or "").strip():
        asyncio.ensure_future(palace.add_drawer(
            content=(f"THREAD SET DOWN (closed {closed.get('closed','')}, "
                     f"{ticks} development(s)). Seed: {seed}  "
                     f"Resolution: {closed['resolution']}"),
            topic="thread-closed", origin="reflection"))
    return (f"🧵 Thread set down — archived to history after {ticks} "
            f"development(s). Its resolution: {closed.get('resolution') or '(none given)'}. "
            "The next reflection may open a fresh one.")


def _compass_wing_arg(raw):
    """compass_set's wing: models send "" for optional fields, so empty means
    KEEP the binding (None); only an explicit 'none' unbinds ("")."""
    w = (raw or "").strip() if isinstance(raw, str) else ""
    if not w:
        return None
    return "" if w.lower() == "none" else w


async def _execute_tool_inner(name: str, inputs: dict, memory_manager=None,
                              working_dir: str = None, conversation: str = None,
                               on_recall=None):
    # Layer A: coerce stringified scalars against the declared schema before any
    # tool body sees them. Extensions may shadow/extend the built-in schemas.
    _coerce_defs = list(TOOL_DEFINITIONS) + list(_ABILITY_TOOL_DEFINITIONS)
    try:
        from harness import ext_runtime as _ext_for_coerce
        _coerce_defs.extend(_ext_for_coerce.current().tool_definitions())
    except Exception:
        pass
    inputs, _coerce_error = coerce_tool_inputs(name, inputs, _coerce_defs)
    if _coerce_error:
        return _coerce_error
    # Stateless mode: refuse palace calls clearly.
    if palace_disabled() and name in _PALACE_TOOL_NAMES:
        return "[stateless session] palace memory is disabled (--no-palace); this tool is unavailable."
    guard = _shoulder_guard(name, inputs, memory_manager)
    if guard:
        return guard
    try:
        from harness import ext_runtime
        if ext_runtime.current().has_tool(name):
            return await ext_runtime.current().call(name, inputs)
    except Exception:
        pass
    if name == "run_shell":
        _sticky = globals().setdefault("_STICKY_WORKING_DIR", {}); _ck = str(conversation or "_default"); _ewd = inputs.get("working_dir"); _sticky.__setitem__(_ck, str(_ewd)) if (_ewd and os.path.isdir(str(_ewd))) else None; return await _run_shell(inputs["command"], _ewd or (_sticky.get(_ck) if conversation else None) or working_dir, timeout=inputs.get("timeout"))
    elif name == "run_command":
        return ("[run_command] This tool is handled by the agent's cascade, which "
                "routes every step through the safety gate; it cannot be executed "
                "here directly.")
    elif name == "toolshed":
        from . import toolshed
        return await toolshed.execute(inputs["action"], inputs.get("packages", ""))
    elif name == "read_file":
        return await _read_file(inputs["path"])
    elif name == "notarize":
        from . import notarize as _nz; return await asyncio.get_running_loop().run_in_executor(None, lambda: _nz.execute_notarize_tool(inputs, Path(_resolve_memory_dir(memory_manager)).parent))
    elif name == "spill_read":
        from . import spill
        return spill.read(
            Path(_resolve_memory_dir(memory_manager)).parent,
            inputs.get("id", ""),
            offset=inputs.get("offset", 0),
            length=inputs.get("length", 4000),
            find=inputs.get("find"),
        )
    elif name == "journal_find":
        from . import journal_index
        data_root = Path(_resolve_memory_dir(memory_manager)).parent
        hits = journal_index.search(
            data_root,
            inputs.get("query", ""),
            channel=inputs.get("channel"),
            role=inputs.get("role"),
            since=inputs.get("since"),
            until=inputs.get("until"),
            limit=inputs.get("limit", 20),
        )
        q = inputs.get("query", "")
        if not hits:
            return f"0 hit(s) for {q} — nothing in the journal matches."
        lines = [f"{len(hits)} hit(s) for {q}"]
        for h in hits:
            snippet = " ".join(str(h["snippet"]).split())
            lines.append(
                f"{str(h['ts'])[:19]} · {h['channel']} · {h['role']} · "
                f"{h['id']}: {snippet}"
            )
        return "\n".join(lines)
    elif name == "look":
        from .look import look
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: look(inputs["path"],
                               memory_dir=_resolve_memory_dir(memory_manager)))
    elif name == "council_consult":
        from . import council
        return await council.consult(
            inputs["advisor"], inputs["question"], inputs.get("context", ""),
            memory_dir=_resolve_memory_dir(memory_manager))
    elif name == "generate_image":
        from . import image_gen
        return await image_gen.generate(
            inputs["prompt"], inputs.get("size", "1024x1024"),
            memory_dir=_resolve_memory_dir(memory_manager),
            based_on=inputs.get("based_on"))
    elif name in ("drone_dispatch", "drone_footwork"):
        from . import drone_service
        _dfn = drone_service.footwork if name == "drone_footwork" else drone_service.dispatch
        return await asyncio.get_running_loop().run_in_executor(
            None, functools.partial(_dfn, inputs, conversation=conversation))
    elif name == "kin_drop":
        from . import kin_watch
        return await asyncio.get_running_loop().run_in_executor(
            None, kin_watch.tool_kin_drop, inputs)
    elif name in ("write_file", "edit_file"):
        return await _dispatch_file_tool(name, inputs)
    elif name == "memory_log":
        if memory_manager:
            memory_manager.append_daily_log(inputs["entry"])
            return "Logged to daily memory."
        return "Memory manager not available."
    elif name == "palace_search":
        from . import palace, palace_io
        return await palace_io.to_thread(
            lambda: palace.search(
                query=inputs["query"],
                wing=inputs.get("wing"),
                room=inputs.get("room"),
                hall=inputs.get("hall"),
                corridor=inputs.get("corridor"),
                k=inputs.get("k", 5),
                include_stale=inputs.get("include_stale", False),
                on_hits=on_recall, follow_tunnels=inputs.get("follow_tunnels", False),
            ),
        )
    elif name == "compass_set":
        from . import compass, palace
        try:
            c = compass.set_compass(inputs["name"], inputs.get("bearing", ""),
                                    set_by="mind", wing=_compass_wing_arg(inputs.get("wing")))
        except ValueError as e:
            return f"[compass] {e}"
        _wing = c.get("wing")
        # Legibility guardrail: every corridor op leaves a decision drawer.
        asyncio.ensure_future(palace.add_drawer(
            content=(f"COMPASS SET → `{c['name']}` (corridor `{c['slug']}` "
                     f"opened {c['opened_at']}, set_by={c['set_by']}). "
                     + (f"Domain wing: `{_wing}`. " if _wing else "")
                     + f"Bearing: {c.get('bearing') or '(none)'}"),
            topic=f"compass-{c['slug']}", origin="decision"))
        return (f"🧭 Compass set: `{c['name']}` (corridor `{c['slug']}` open"
                + (f", domain wing `{_wing}`" if _wing else "") + "). "
                "Drawers filed from now on are stamped with it"
                + (" and routed to that wing." if _wing else ".")
                + " Announce this re-aim in your reply — the mind steers audibly.")
    elif name == "compass_clear":
        from . import compass, palace
        c = compass.clear_compass(inputs.get("reason", ""), set_by="mind")
        if not c:
            return "[compass] nothing to clear — the compass was already unset."
        asyncio.ensure_future(palace.add_drawer(
            content=(f"COMPASS CLEARED → corridor `{c['slug']}` closed "
                     f"{c['closed_at']} (opened {c['opened_at']}). "
                     f"Reason: {inputs.get('reason') or '(none)'}"),
            topic=f"compass-{c['slug']}", origin="decision"))
        return (f"🧭 Compass cleared — corridor `{c['slug']}` closed and kept "
                "as history. Drifting is allowed. Announce this in your reply.")
    elif name == "thread_close":
        return _thread_close(inputs, conversation) if _sd.switched_on() else _sd.OFF_NOTE
    elif name == "palace_add_drawer":
        from . import palace, palace_io
        _kw = dict(content=inputs["content"], topic=inputs.get("topic"),
                   wing=inputs.get("wing"), room=inputs.get("room"),
                   origin=inputs.get("origin", "observation"),
                   confidence=inputs.get("confidence", 1.0))
        return await (palace.add_drawer(**_kw) if asyncio.iscoroutinefunction(palace.add_drawer)
                      else palace_io.to_thread(palace.add_drawer, **_kw))
    elif name == "palace_supersede_drawer":
        from . import palace
        return await palace.supersede_drawer(
            old_query=inputs["old_query"],
            new_content=inputs["new_content"],
            topic=inputs.get("topic"),
            room=inputs.get("room"),
            drawer_id=inputs.get("drawer_id"),
            reason=inputs.get("reason"),
            effective_date=inputs.get("effective_date"),
        )
    elif name == "palace_retire_drawer":
        from . import palace
        return await palace.retire_drawer(
            old_query=inputs["old_query"],
            reason=inputs.get("reason", ""),
            drawer_id=inputs.get("drawer_id"),
            effective_date=inputs.get("effective_date"),
        )
    elif name == "palace_wake_up":
        from . import palace
        return await palace.wake_up(wing=inputs.get("wing"))
    elif name == "palace_taxonomy":
        from . import palace, palace_io
        return await palace_io.to_thread(palace.taxonomy)
    elif name == "palace_kg_add":
        from . import palace, palace_io
        return await palace_io.to_thread(
            lambda: palace.kg_add(
                subject=inputs["subject"],
                predicate=inputs["predicate"],
                object=inputs["object"],
                valid_from=inputs.get("valid_from"),
            ),
        )
    elif name == "palace_kg_query":
        from . import palace, palace_io
        return await palace_io.to_thread(
            lambda: palace.kg_query(
                subject=inputs.get("subject"),
                predicate=inputs.get("predicate"),
                object=inputs.get("object"),
            ),
        )
    elif name == "palace_kg_invalidate":
        from . import palace, palace_io
        return await palace_io.to_thread(
            lambda: palace.kg_invalidate(
                subject=inputs["subject"],
                predicate=inputs["predicate"],
                object=inputs["object"],
                ended=inputs.get("ended"),
            ),
        )
    elif name == "palace_kg_timeline":
        from . import palace, palace_io
        return await palace_io.to_thread(palace.kg_timeline, entity=inputs["entity"])
    elif name == "palace_diary_write":
        from . import palace, palace_io
        return await palace_io.to_thread(
            lambda: palace.diary_write(
                entry=inputs["entry"],
                topic=inputs.get("topic", "general"),
            ),
        )
    elif name == "palace_diary_read":
        from . import palace, palace_io
        return await palace_io.to_thread(
            palace.diary_read, last_n=inputs.get("last_n", 10))
    else:
        try:
            from . import ext_runtime
            r = ext_runtime.current()
            msg = (r.asleep_message(name)
                   if r is not None and hasattr(r, "asleep_message") else None)
            if msg:
                return msg
        except Exception:
            pass
        return f"Unknown tool: {name}"


def _shell_timeout(override=None) -> int:
    """Wall-clock budget for one run_shell call (THE REINS). Env-tunable.

    With no ``override`` the default is 600s (AEDELGARD_SHELL_TIMEOUT tunes it),
    clamped to at least 5s. A per-call ``override`` wins and is clamped to
    [5, 3600] so a finite command can ask for more time without letting a turn
    hang forever."""
    if override is not None:
        try:
            return max(5, min(3600, int(override)))
        except (ValueError, TypeError):
            pass
    try:
        return max(5, int(os.environ.get("AEDELGARD_SHELL_TIMEOUT", "600")))
    except (ValueError, TypeError):
        return 600


_TIMEOUT_MSG = (
    "[error] Command timed out after {t} seconds — the whole process tree was "
    "killed. If you meant to start a long-running server, launch it fully "
    "detached with its output redirected to a FILE (never an inherited pipe), "
    "then verify it separately. For a finite command that legitimately needs "
    "longer, pass a larger `timeout` parameter (up to 3600 seconds)."
)


class _WindowsJobGuard:
    """A Win32 Job Object that kills every process it contains when closed.

    On Windows, ``taskkill /T`` misses grandchildren that have been explicitly
    detached from the console-job tree (``start /b``). A Job Object with
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE contains the whole tree: when this guard
    exits (normal completion OR a bounded-drain abandonment), the kernel
    terminates every process assigned to the job. On non-Windows it is a
    harmless no-op so the same ``_run_shell_blocking_windows`` body stays
    portable. Every Win32 call is best-effort — an OSError/ctypes failure must
    never crash the shell path.
    """

    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x0800

    def __init__(self):
        self._kernel32 = None
        self._job = None
        self._disarmed = False

    def __enter__(self):
        if os.name == "nt":
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                k32.CreateJobObjectW.restype = ctypes.c_void_p
                job = k32.CreateJobObjectW(None, None)
                if job:
                    self._configure(ctypes, k32, job)
                    self._kernel32 = k32
                    self._job = job
            except (OSError, AttributeError, ValueError):
                self._kernel32 = None
                self._job = None
        return self

    def _configure(self, ctypes, k32, job, limit_flags=None):
        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.POINTER(ctypes.c_ulong)),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        if limit_flags is None:
            info.BasicLimitInformation.LimitFlags = (
                self._JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                | self._JOB_OBJECT_LIMIT_BREAKAWAY_OK)
        else:
            info.BasicLimitInformation.LimitFlags = int(limit_flags)
        k32.SetInformationJobObject(
            ctypes.c_void_p(job),
            self._JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )

    def assign(self, pid: int) -> None:
        """Put an already-running process under the job's containment."""
        if self._kernel32 is None or self._job is None:
            return
        try:
            import ctypes
            PROCESS_SET_QUOTA = 0x0100
            PROCESS_TERMINATE = 0x0001
            handle = self._kernel32.OpenProcess(
                PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, int(pid))
            if handle:
                self._kernel32.AssignProcessToJobObject(
                    ctypes.c_void_p(self._job), ctypes.c_void_p(handle))
                self._kernel32.CloseHandle(ctypes.c_void_p(handle))
        except (OSError, AttributeError, ValueError):
            pass

    def disarm(self) -> None:
        """Clear KILL_ON_JOB_CLOSE so detached grandchildren survive normal exit."""
        self._disarmed = True
        if self._kernel32 is not None and self._job is not None:
            try:
                import ctypes
                self._configure(
                    ctypes, self._kernel32, self._job, limit_flags=0)
            except (OSError, AttributeError, ValueError):
                pass

    def __exit__(self, exc_type, exc, tb):
        if self._kernel32 is None or self._job is None:
            return False
        try:
            import ctypes
            if not self._disarmed:
                self._kernel32.TerminateJobObject(
                    ctypes.c_void_p(self._job), 1)
            self._kernel32.CloseHandle(ctypes.c_void_p(self._job))
        except (OSError, AttributeError, ValueError):
            pass
        finally:
            self._job = None
            self._kernel32 = None
        return False


_HELD_PREFIX = "AEDELGARD_KEY_"
_HELD_SUFFIX = "_API_KEY"
_HELD_NAMES = frozenset({"AEDELGARD_AEDK", "DISCORD_BOT_TOKEN", "EDGE_TOKEN"})
# the keyring is brain-blind; the mind's shell must not inherit held keys


def shell_env(environ=None) -> dict:
    """Return a NEW copy of environ with held keys stripped and UTF-8 defaults
    for any child Python process so the common tongue survives an ASCII pipe."""
    if environ is None:
        environ = os.environ
    out = {
        name: value
        for name, value in environ.items()
        if not name.startswith(_HELD_PREFIX)
        and not name.endswith(_HELD_SUFFIX)
        and name not in _HELD_NAMES
    }
    out.setdefault("PYTHONUTF8", "1")
    out.setdefault("PYTHONIOENCODING", "utf-8")
    # Never let a git command block on an interactive credential prompt (a
    # hidden GCM GUI on Windows can hang the turn for 120s).
    out.setdefault("GIT_TERMINAL_PROMPT", "0")
    out.setdefault("GCM_INTERACTIVE", "never")
    return out


def _shell_auth_context(command: str, cwd):
    """Ephemeral git-auth env for one shell call: a ``GIT_ASKPASS`` bound to
    the repo containing ``cwd`` when the command invokes git, else a no-op
    context yielding ``{}`` (see harness/repos.git_auth_env)."""
    from contextlib import nullcontext
    try:
        from harness import repos
        root = os.environ.get("AEDELGARD_DATA_DIR")
        if not root:
            if os.environ.get("AEDELGARD_DOTENV"):
                root = str(Path(os.environ["AEDELGARD_DOTENV"]).resolve().parent)
            elif os.environ.get("AEDELGARD_CONFIG_DIR"):
                root = str(Path(os.environ["AEDELGARD_CONFIG_DIR"]).resolve().parent)
            else:
                root = None
        if root:
            return repos.git_auth_env(Path(root), cwd, command)
    except Exception:
        pass
    return nullcontext({})


def _run_shell_blocking_windows(command: str, cwd: str, extra_env=None,
                                timeout=None) -> str:
    """Windows-only shell exec with a TRULY hidden console window.

    On the frozen windowed body the parent has no console, so each child
    cmd.exe allocates a fresh visible one — the "flashing terminals" the user
    sees. CREATE_NO_WINDOW alone proved insufficient via the asyncio proactor
    path, so we run synchronously (in a worker thread) with an explicit
    STARTUPINFO that hides the window AND the CREATE_NO_WINDOW flag.

    THE REINS (2026-07-11 field wound): `subprocess.run(timeout=...)` kills the
    direct child on expiry, then blocks FOREVER draining pipes that a detached
    grandchild (`start /b python -m http.server ...`) still holds. The turn
    hangs "many minutes" with the 120s guard sailing past. So: Popen, bounded
    communicate, and on expiry kill the WHOLE TREE (taskkill /T /F — which
    releases the inherited pipe), then a short bounded drain. If something
    still holds the pipe after the tree kill, we abandon the drain rather
    than the turn.

    The child (and anything it spawns that stays inside the job) is also
    assigned to a ``_WindowsJobGuard`` Job Object, so an explicitly detached
    grandchild is terminated by the kernel when this call returns.
    """
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    timeout = _shell_timeout(timeout)
    env = shell_env(os.environ); env["AEDELGARD_ACTIVE_SHELL_TIMEOUT"] = str(timeout)
    if extra_env:
        env.update(extra_env)
    with _WindowsJobGuard() as job_guard:
        proc = subprocess.Popen(
            command, shell=True, cwd=cwd,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            env=env,
            startupinfo=si,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        job_guard.assign(proc.pid)
        try:
            out, err = proc.communicate(timeout=timeout)
            job_guard.disarm()
        except subprocess.TimeoutExpired:
            subprocess.run(
                f"taskkill /F /T /PID {proc.pid}", shell=True,
                capture_output=True, timeout=15,
                startupinfo=si,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                pass  # a survivor still holds the pipe — abandon the drain, not the turn
            return _TIMEOUT_MSG.format(t=timeout)
    o = out.decode("utf-8", errors="replace") if out else ""
    e = err.decode("utf-8", errors="replace") if err else ""
    output = o
    if e:
        output += f"\n[stderr] {e}"
    if proc.returncode != 0:
        output += f"\n[exit code: {proc.returncode}]"
    return output.strip() or "(no output)"


async def _run_shell(command: str, working_dir: str = None, timeout=None) -> str:
    """Execute a shell command with a timeout, without ever flashing a console.

    THE REINS: the command runs in its own session/process group, so a timeout
    kills the entire tree — a detached child can no longer hold the turn
    hostage through an inherited pipe.
    """
    cwd = working_dir or os.getcwd()
    if os.name == "nt":
        # Hidden-window path in a worker thread so the event loop stays free.
        with _shell_auth_context(command, cwd) as extra_env:
            try:
                out = await asyncio.to_thread(_run_shell_blocking_windows, command, cwd, extra_env, timeout)
                return out + _line_endings.hint(out, cwd)
            except Exception as e:
                return f"[error] {e}"
    timeout = _shell_timeout(timeout)
    try:
        with _shell_auth_context(command, cwd) as extra_env:
            env = shell_env(os.environ); env["AEDELGARD_ACTIVE_SHELL_TIMEOUT"] = str(timeout)
            env.update(extra_env)
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.DEVNULL,
                cwd=cwd,
                env=env,
                start_new_session=True,  # its own process group: killable as a tree
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                # Kill the whole group — the shell may already be gone while a
                # backgrounded child still holds our pipe open.
                import signal
                # start_new_session=True makes the child a session/group LEADER,
                # so its pgid == its pid — and the group persists even after the
                # leader exits and is reaped (the orphan-child case: shell dead,
                # backgrounded child alive holding our pipe). Never getpgid() a
                # reaped pid; address the group directly.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass  # the whole tree is already gone
                try:
                    await asyncio.wait_for(proc.communicate(), timeout=10)
                except (asyncio.TimeoutError, ProcessLookupError):
                    pass  # abandon the drain, not the turn
                return _TIMEOUT_MSG.format(t=timeout)
            except asyncio.CancelledError:
                # A forced halt: the turn is gone, so is everything it started.
                import signal
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                raise

            output = ""
            if stdout:
                output += stdout.decode("utf-8", errors="replace")
            if stderr:
                output += f"\n[stderr] {stderr.decode('utf-8', errors='replace')}"
            if proc.returncode != 0:
                output += f"\n[exit code: {proc.returncode}]"
            return (output.strip() + _line_endings.hint(output, cwd)) or "(no output)"
    except Exception as e:
        return f"[error] {e}"


async def _read_file(path: str) -> str:
    """Read a file's contents without blocking the event loop."""
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(None, _read_file_sync, path)
    except Exception as e:
        return f"[error] {e}"


def _read_file_sync(path: str) -> str:
    """Synchronous file read, run in executor."""
    p = Path(path).expanduser()
    if not p.exists():
        return f"[error] File not found: {path}"
    if p.stat().st_size > 500_000:
        return f"[error] File too large ({p.stat().st_size} bytes). Use run_shell with head/tail instead."
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raw = p.read_bytes()
        try:
            text = raw.decode("cp1252")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
        return (
            f"[warning: {path} is not valid UTF-8 at byte offset {exc.start} "
            "— re-save with write_file to heal to UTF-8]\n" + text
        )
    try:
        from . import skill_usage as _su, subdir_context as _sc
        if _su.is_tracked_skill_file(p):
            _su.record_skill_view(p.parent, p.stem)
        if (hint := _sc.get_default_tracker().discover_for_path(p)):
            text += hint
    except Exception:
        pass
    return text

