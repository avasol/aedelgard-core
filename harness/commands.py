"""THE COMMON TONGUE (SPEC_common_tongue.md, CT1): one command registry in the
body core; every door only renders it.

Pure stdlib. This module never imports Flask, discord.py, or any other harness
module — the door's host supplies a ``ctx`` object with the methods documented
in the spec.
"""
from __future__ import annotations

import hashlib
import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

from harness import guides

_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_ARG_KINDS = ("none", "text", "choice")

# The door's host registers a factory that builds a ctx for a conversation.
_factory = None


def set_context_factory(fn) -> None:
    """Register (or clear, with None) the door's per-conversation ctx factory."""
    global _factory
    _factory = fn


def context_for(channel_id):
    """The ctx for a conversation, or None when no factory is registered."""
    if _factory is None:
        return None
    return _factory(channel_id)

# Catalogue tier order; unknown tiers sort after these, then by id.
_TIER_ORDER = [
    "flagship",
    "fast-flagship",
    "fast",
    "reasoning",
    "micro",
    "unclassified",
    "legacy",
]
_PAGE_SIZE = 24

# The drone is the cheap coder; the mind is the expensive judge.
DRONE_BUDGET_PER_1M = 1.0


@dataclass(frozen=True)
class Command:
    name: str
    description: str
    arg: str
    handler: Callable[[object, str], dict]
    owner_only: bool = True


def validate(cmds: Iterable[Command]) -> None:
    """Raise ValueError if any command breaks the strictest door's rules."""
    seen = set()
    for c in cmds:
        if not _NAME_RE.fullmatch(c.name):
            raise ValueError(f"bad command name: {c.name!r}")
        if not (1 <= len(c.description) <= 100):
            raise ValueError(f"bad description length for {c.name!r}")
        if c.arg not in _ARG_KINDS:
            raise ValueError(f"bad arg kind for {c.name!r}: {c.arg!r}")
        if c.name in seen:
            raise ValueError(f"duplicate command name: {c.name!r}")
        seen.add(c.name)


# ── handlers ────────────────────────────────────────────────────────────────


def _h_new(ctx, args):
    return {"kind": "text", "text": ctx.new_conversation()}


def _h_status(ctx, args):
    return {"kind": "text", "text": ctx.status_text()}


def _h_compact(ctx, args):
    return {"kind": "text", "text": ctx.compact()}


def _h_soul(ctx, args):
    return {"kind": "text", "text": ctx.soul_text()}


def _is_active(row):
    return row.get("status") in (None, "active")


_KEY_FAILED_BADGE = "⚠ key failed"


def _flagged(row):
    """§3: a row is flagged when its key failed its last test."""
    return row.get("key_health") == "failed"


def _key_failed_text(provider):
    return (
        f"The {provider} key failed its last test. "
        "Fix or replace it on the Keys page, then press Test."
    )


def _tier_key(row):
    tier = row.get("tier")
    try:
        idx = _TIER_ORDER.index(tier)
    except ValueError:
        idx = len(_TIER_ORDER)
    return (idx, row.get("id") or "")


def _active_rows(ctx, provider):
    rows = [r for r in ctx.catalogue() if r.get("provider") == provider and _is_active(r)]
    rows.sort(key=_tier_key)
    return rows


def _chat_ok(row):
    """§5.2: a row without the key is kept; only an explicit False drops it."""
    return row.get("chat", True) is not False


def _tools_ok(row):
    return row.get("tools", True) is not False


def _eligible_rows(ctx, provider=None, tools=False):
    """Active catalogue rows that can hold a conversation (and tools)."""
    held = list(ctx.held_providers())
    out = []
    for r in ctx.catalogue():
        if provider is not None:
            if r.get("provider") != provider:
                continue
        elif r.get("provider") not in held:
            continue
        if not _is_active(r) or not _chat_ok(r):
            continue
        if tools and not _tools_ok(r):
            continue
        out.append(r)
    return out


def _parse_page(tokens):
    """Pull a '--page N' pair out of tokens; return (tokens, page)."""
    page = 1
    out = []
    i = 0
    while i < len(tokens):
        if tokens[i] == "--page" and i + 1 < len(tokens):
            try:
                page = int(tokens[i + 1])
            except ValueError:
                page = 1
            i += 2
            continue
        out.append(tokens[i])
        i += 1
    if page < 1:
        page = 1
    return out, page


def _h_model(ctx, args):
    tokens, page = _parse_page(args.split())
    held = list(ctx.held_providers())
    catalogue = list(ctx.catalogue())
    current = ctx.current_model()
    cur_provider, cur_id = (current[0], current[1]) if current else (None, None)

    if not tokens:
        providers = sorted(
            p for p in held if any(_is_active(r) and _chat_ok(r) for r in catalogue if r.get("provider") == p)
        )
        options = []
        for p in providers:
            n = len([r for r in catalogue if r.get("provider") == p and _is_active(r) and _chat_ok(r)])
            options.append(
                {
                    "label": f"{p} ({n} models)",
                    "value": f"model {p}",
                    "hint": "current" if p == cur_provider else "",
                    "current": p == cur_provider,
                }
            )
        options.append({"label": "Add a model…", "value": "model add", "hint": "new key"})
        if not providers:
            return {"kind": "choice", "question": "No model yet. Which provider do you want to add?",
                    "options": options}
        return {"kind": "choice", "question": "Which provider?", "options": options}

    if tokens[0] == "add":
        held_set = set(ctx.held_providers())
        opts = [
            {
                "label": g["title"],
                "value": "model add " + g["id"],
                "href": "/guide/providers/" + g["id"],
                "web": g["web"],
                "hint": "",
                "icon": "/guides/logos/" + g["logo"],
            }
            for g in guides.load("providers")["guides"]
            if g["id"] not in held_set
        ]
        if len(tokens) > 1:
            gid = tokens[1]
            g = guides.get("providers", gid)
            if g is None:
                return {"kind": "text", "text": f"No provider named {gid}."}
            return {
                "kind": "text",
                "text": f"{g['title']}: open the guide in the app at /guide/providers/{g['id']} or on the web at {g['web']}",
            }
        if not opts:
            return {"kind": "text", "text": "Every provider with a guide already has a key here."}
        return {"kind": "choice", "question": "Which provider do you want to add?", "options": opts}

    known_providers = {r.get("provider") for r in catalogue}
    known_providers |= set(held)

    if len(tokens) == 1:
        token = tokens[0]
        if token in known_providers:
            if token not in held:
                return {
                    "kind": "text",
                    "text": f"{token} has no key here. Add one under Keys in the app.",
                }
            rows = [r for r in _active_rows(ctx, token) if _chat_ok(r)]
            offset = (page - 1) * _PAGE_SIZE
            window = rows[offset : offset + _PAGE_SIZE]
            options = []
            for r in window:
                rid = r.get("id")
                label = r.get("label") or rid
                hint = r.get("tier") or ""
                is_current = (token, rid) == (cur_provider, cur_id)
                if is_current:
                    hint = f"{hint} · current" if hint else "current"
                flagged = _flagged(r)
                badges = []
                if flagged:
                    badges.append(_KEY_FAILED_BADGE)
                    hint = f"{hint} · {_KEY_FAILED_BADGE}" if hint else _KEY_FAILED_BADGE
                options.append(
                    {
                        "label": label,
                        "value": f"model {token} {rid}",
                        "hint": hint,
                        "tier": r.get("tier") or "",
                        "price": r.get("price") or "",
                        "current": is_current,
                        "badges": badges,
                        "attention": True if flagged else None,
                        "vision": r.get("vision"),
                    }
                )
            if offset + _PAGE_SIZE < len(rows):
                options.append(
                    {
                        "label": "More…",
                        "value": f"model {token} --page {page + 1}",
                        "hint": "",
                    }
                )
            return {
                "kind": "choice",
                "question": f"Which {token} model?",
                "options": options,
            }

        # A bare id: switch only when exactly one held-provider active row has it.
        matches = [
            r
            for r in catalogue
            if r.get("provider") in held and _is_active(r) and _chat_ok(r) and r.get("id") == token
        ]
        if len(matches) == 1:
            p = matches[0].get("provider")
            if _flagged(matches[0]):
                return {"kind": "text", "text": _key_failed_text(p)}
            err = ctx.switch_model(p, token)
            if err:
                return {"kind": "text", "text": str(err)}
            label = matches[0].get("label") or token
            return {
                "kind": "text",
                "text": f"Brain is now {label} ({p}). Same mind, different brain power.",
            }
        return {"kind": "text", "text": f"No model or provider named {token} is available on this body."}

    # Two tokens: provider + id.
    provider, mid = tokens[0], tokens[1]
    if provider not in held:
        return {
            "kind": "text",
            "text": f"{provider} has no key here. Add one under Keys in the app.",
        }
    row = next(
        (
            r
            for r in catalogue
            if r.get("provider") == provider and r.get("id") == mid and _is_active(r) and _chat_ok(r)
        ),
        None,
    )
    if row is None:
        return {
            "kind": "text",
            "text": f"No model named {mid} is available for {provider}.",
        }
    if _flagged(row):
        return {"kind": "text", "text": _key_failed_text(provider)}
    err = ctx.switch_model(provider, mid)
    if err:
        return {"kind": "text", "text": str(err)}
    label = row.get("label") or mid
    return {
        "kind": "text",
        "text": f"Brain is now {label} ({provider}). Same mind, different brain power.",
    }


def pick_supreme(held, ranked):
    """First ranked row whose provider is held and whose model id is a
    non-empty string. Returns (provider, model_id) or None."""
    held = set(held or [])
    for row in ranked or []:
        if not isinstance(row, dict):
            continue
        provider = row.get("provider")
        mid = row.get("model_id") or row.get("id")
        if provider in held and isinstance(mid, str) and mid:
            return (provider, mid)
    return None


def _h_supreme(ctx, args):
    if not args:
        held = list(ctx.held_providers())
        try:
            ranked = ctx.recommend("reasoning", held) or []
        except Exception:
            ranked = []
        pick = pick_supreme(held, ranked)
        if pick is None:
            return {
                "kind": "text",
                "text": (
                    "Usage: /supreme <task> — Aedelsten plans across every held provider. "
                    "Aedelsten could not rank a held model."
                ),
            }
        provider, mid = pick
        label = mid
        for r in ctx.catalogue():
            if r.get("provider") == provider and r.get("id") == mid:
                label = r.get("label") or mid
                break
        return {
            "kind": "text",
            "text": (
                f"Supreme brain for your keys: {label} ({provider}), Aedelsten's best. "
                "Usage: /supreme <task>"
            ),
        }
    held = list(ctx.held_providers())
    ranked = ctx.recommend("reasoning", held)
    pick = pick_supreme(held, ranked)
    if pick is None:
        return {
            "kind": "text",
            "text": "No held provider could be ranked for this task; nothing was run.",
        }
    provider, mid = pick
    plan = ctx.run_supreme(args, provider, mid)
    return {"kind": "text", "text": f"**Plan from {mid} ({provider})**\n\n{plan}"}


def _drone_status_text(ctx):
    st = ctx.drone_status() or {}
    configured = st.get("configured")
    source = st.get("source")
    candidates = st.get("candidates") or []
    if configured:
        text = "Worker drone: configured"
    else:
        text = "Worker drone: not set up"
    if source:
        text += f" (source: {source})"
    text += ". Candidates: " + (", ".join(candidates) if candidates else "none")
    return text


def _current_drone(ctx):
    """The selected drone as (provider, id), or None. Tolerates older ctx."""
    getter = getattr(ctx, "current_drone", None)
    if not callable(getter):
        return None
    try:
        current = getter()
    except Exception:
        return None
    if not current:
        return None
    try:
        provider, mid = current[0], current[1]
    except (TypeError, IndexError):
        return None
    return (provider, mid)


def _ranked_held_rows(ctx):
    """Held eligible (chat + tools) rows in Aedelsten's coding order (no fallback)."""
    held = list(ctx.held_providers())
    rows = _eligible_rows(ctx, tools=True)
    try:
        ranked = ctx.recommend("coding", held, budget_per_1m=DRONE_BUDGET_PER_1M) or []
    except Exception:
        ranked = []
    out, seen = [], set()
    for entry in ranked:
        if not isinstance(entry, dict):
            continue
        rp = entry.get("provider")
        rid = entry.get("model_id") or entry.get("id")
        for r in rows:
            key = (r.get("provider"), r.get("id"))
            if key in seen:
                continue
            if r.get("provider") == rp and r.get("id") == rid:
                if _flagged(r):
                    continue
                seen.add(key)
                out.append(r)
                break
    return out


def _ranked_and_ordered(ctx):
    """(Aedelsten-ranked held rows, all held rows ranked-first then by tier)."""
    held = list(ctx.held_providers())
    rows = [r for r in ctx.catalogue() if r.get("provider") in held and _is_active(r)]
    ranked = _ranked_held_rows(ctx)
    seen = {(r.get("provider"), r.get("id")) for r in ranked}
    remaining = [r for r in rows if (r.get("provider"), r.get("id")) not in seen]
    remaining.sort(key=_tier_key)
    return ranked, ranked + remaining


def _drone_ranked(ctx):
    """§5.3/5.4: held eligible (chat + tools) rows in Aedelsten's coding order."""
    rows = _eligible_rows(ctx, tools=True)
    held = list(ctx.held_providers())
    try:
        ranked = ctx.recommend("coding", held, budget_per_1m=DRONE_BUDGET_PER_1M) or []
    except Exception:
        ranked = []
    out, seen = [], set()
    for entry in ranked:
        if not isinstance(entry, dict):
            continue
        rp = entry.get("provider")
        rid = entry.get("model_id") or entry.get("id")
        for r in rows:
            key = (r.get("provider"), r.get("id"))
            if key in seen:
                continue
            if r.get("provider") == rp and r.get("id") == rid:
                if _flagged(r):
                    continue
                seen.add(key)
                out.append(r)
                break
    return out


def _check_lines(report):
    lines = []
    for c in report.get("checks", []) or []:
        mark = "✓" if c.get("status") == "ok" else "✗"
        if c.get("name") in ("runtime", "kit", "browser") and c.get("detail"):
            lines.append(f"{mark} {c.get('name')} — {c.get('detail')}")
        else:
            lines.append(f"{mark} {c.get('name')}")
    return lines


def _drone_state_text(ctx):
    """§4.4: the status lines when the door has a drone_state()."""
    st = ctx.drone_state() or {}
    selected = st.get("selected")
    lines = []
    if selected:
        lines.append(f"Selected: {selected.get('model')} ({selected.get('source')})")
    else:
        lines.append("Selected: none")
    lines.append("Qualified: " + ("yes" if st.get("qualified") else "no"))
    sandbox = st.get("sandbox") or {}
    if sandbox.get("available"):
        lines.append("Sandbox: ready")
    else:
        lines.append(f"Sandbox: unavailable: {sandbox.get('remedy', '')}")
    health = st.get("health")
    if health == "local":
        lines.append("Runs on this machine: no per-token price.")
    else:
        lines.append(f"Aedelsten: {health or 'none'}")
    if "running" in st:
        lines.append(f"Running: {st.get('running')}")
    if "waiting" in st:
        lines.append(f"Waiting to report: {st.get('waiting')}")
    if health in ("retired", "unknown") or not selected:
        ranked = _ranked_held_rows(ctx)
        if ranked:
            pick = ranked[0]
            lines.append(f"Aedelsten pick: {pick.get('id')} ({pick.get('provider')})")
    return "\n".join(lines)


def _setup_pick(ctx, qualify):
    """§4.5: try the first three ranked held active models."""
    ranked = _ranked_held_rows(ctx)
    if not ranked:
        return "Choose a drone first: /drone"
    tried = []
    for row in ranked[:3]:
        provider = row.get("provider")
        mid = row.get("id")
        label = row.get("label") or mid
        err = ctx.set_drone(provider, mid)
        if err:
            tried.append((mid, str(err)))
            continue
        report = qualify() or {}
        if report.get("ok"):
            lines = _check_lines(report)
            lines.append(f"Qualified: {label} ({provider}), Aedelsten pick.")
            return "\n".join(lines)
        tried.append((mid, report.get("remedy", "")))
    lines = [f"✗ {mid}: {remedy}" for mid, remedy in tried]
    lines.append("Not qualified. Choose one with /drone.")
    return "\n".join(lines)


def _runtime_offer(ctx):
    """§5.1: offer the checked Python when the platform supports it and none is installed."""
    status = getattr(ctx, "runtime_status", None)
    if not callable(status):
        return []
    try:
        st = status() or {}
    except Exception:
        return []
    if st.get("supported") and not st.get("installed"):
        return ["A checked Python makes the drone reliable: /runtime install"]
    return []


def _h_runtime(ctx, args):
    tokens = args.split()
    status = getattr(ctx, "runtime_status", None)
    if not callable(status):
        return {"kind": "text", "text": "This door has no runtime."}
    if not tokens:
        st = status() or {}
        if st.get("installed"):
            text = (f"Checked Python: installed {st.get('version')} "
                    f"(pinned {st.get('pinned_version')}).")
        else:
            text = (f"Checked Python: not installed (pinned "
                    f"{st.get('pinned_version')}). Install it with /runtime install.")
        if st.get("path"):
            text += f" Path: {st['path']}."
        if st.get("platform"):
            text += f" Platform: {st['platform']}."
        return {"kind": "text", "text": text}

    verb = tokens[0]
    if verb == "install":
        try:
            st = ctx.runtime_install() or {}
        except Exception as exc:
            return {"kind": "text", "text": str(exc)}
        return {"kind": "text",
                "text": f"Checked Python installed: {st.get('version')}."}
    if verb == "remove":
        ctx.runtime_remove()
        return {"kind": "text", "text": "Checked Python removed."}
    if verb == "venv":
        if len(tokens) < 2:
            return {"kind": "text", "text": "Usage: /runtime venv <project path>"}
        path = " ".join(tokens[1:])
        try:
            res = ctx.runtime_venv(path) or {}
        except Exception as exc:
            return {"kind": "text", "text": str(exc)}
        text = f"Project venv at {res.get('path')}. "
        if not res.get("file"):
            text += "No requirements file, so nothing was installed."
        elif res.get("installed"):
            hashed = "hash-checked" if res.get("hashed") else "not hash-checked"
            text += f"Installed from {res.get('file')} ({hashed})."
        else:
            tail = (res.get("output_tail") or "").strip().splitlines()
            last = tail[-1] if tail else ""
            text += f"Installing from {res.get('file')} failed: {last}"
        return {"kind": "text", "text": text}
    return {"kind": "text", "text": f"Unknown /runtime action: {verb}"}


def _drone_preamble(ctx):
    """§5.7: what the Worker Drone is + the live state, so /drone explains itself."""
    lines = [
        "Worker Drone — sandboxed coding model (<$1/1M tokens) "
        "for pure programming tasks."
    ]
    state = {}
    getter = getattr(ctx, "drone_state", None)
    if callable(getter):
        try:
            state = getter() or {}
        except Exception:  # noqa: BLE001 - a door without live state still gets a preamble
            state = {}
    selected = state.get("selected") or {}
    current = _current_drone(ctx)
    if selected.get("source") and selected.get("model"):
        lines.append(f"Current: {selected.get('source')} / {selected.get('model')}")
    elif current:
        lines.append(f"Current: {current[0]} / {current[1]}")
    else:
        lines.append("Current: not selected")
    if state.get("qualified"):
        lines.append("Qualified: yes")
    else:
        lines.append(
            "Qualified: no (select a model below to run the 7-test qualification)"
        )
    sandbox = state.get("sandbox") or {}
    if sandbox.get("available"):
        lines.append("Sandbox: ready")
    else:
        remedy = sandbox.get("remedy") or "no sandbox on this platform yet"
        lines.append(f"Sandbox: unavailable ({remedy})")
    lines.append(f"Running: {state.get('running', 0)} · Waiting: {state.get('waiting', 0)}")
    return "\n".join(lines)


_DRONE_ACTIONS = [
    {"label": "Check sandbox (/drone setup)", "value": "drone setup"},
    {"label": "Full status (/drone status)", "value": "drone status"},
]


def _h_drone(ctx, args):
    tokens, page = _parse_page(args.split())

    if tokens and tokens[0] == "status":
        state_getter = getattr(ctx, "drone_state", None)
        if callable(state_getter):
            return {"kind": "text", "text": _drone_state_text(ctx)}
        text = _drone_status_text(ctx)
        current = _current_drone(ctx)
        if current:
            provider, mid = current
            text = text.rstrip(".") + f". Selected: {mid} ({provider})."
        return {"kind": "text", "text": text}

    if tokens and tokens[0] == "setup":
        qualify = getattr(ctx, "drone_qualify", None)
        if not callable(qualify):
            return {"kind": "text",
                    "text": "This door cannot qualify a drone."}
        current = _current_drone(ctx)
        retired = False
        state_getter = getattr(ctx, "drone_state", None)
        if current and callable(state_getter):
            try:
                retired = (state_getter() or {}).get("health") == "retired"
            except Exception:
                retired = False
        if not current or retired:
            return {"kind": "text", "text": _setup_pick(ctx, qualify)}
        report = qualify() or {}
        lines = _check_lines(report)
        if report.get("ok"):
            lines.append("Qualified.")
        else:
            lines.append(f"Not qualified: {report.get('remedy', '')}")
        lines.extend(_runtime_offer(ctx))
        return {"kind": "text", "text": "\n".join(lines)}

    if tokens and tokens[0] == "use":
        if len(tokens) < 3:
            return {
                "kind": "text",
                "text": "Usage: /drone use <provider> <model id>.",
            }
        provider, mid = tokens[1], tokens[2]
        held = list(ctx.held_providers())
        if provider not in held:
            return {
                "kind": "text",
                "text": f"{provider} has no key here. Add one under Keys in the app.",
            }
        row = next(
            (
                r
                for r in ctx.catalogue()
                if r.get("provider") == provider and r.get("id") == mid and _is_active(r)
            ),
            None,
        )
        if row is None:
            return {
                "kind": "text",
                "text": f"No active model named {mid} is available for {provider}.",
            }
        if _flagged(row):
            return {"kind": "text", "text": _key_failed_text(provider)}
        err = ctx.set_drone(provider, mid)
        if err:
            return {"kind": "text", "text": str(err)}
        label = row.get("label") or mid
        qualify = getattr(ctx, "drone_qualify", None)
        if not callable(qualify):
            return {
                "kind": "text",
                "text": (
                    f"Worker drone is now {label} ({provider}). "
                    "It must pass qualification before it can work. "
                    "Run /drone setup to check it."
                ),
            }
        report = qualify() or {}
        lines = [f"Worker drone is now {label} ({provider}). Checked it:"]
        lines.extend(_check_lines(report))
        if report.get("ok"):
            lines.append("Ready.")
        else:
            lines.append(f"Not ready: {report.get('remedy', '')}")
        return {"kind": "text", "text": "\n".join(lines)}

    # No tokens (or a bare --page): the picker.
    held = list(ctx.held_providers())
    eligible = _eligible_rows(ctx, tools=True)
    if not eligible:
        return {
            "kind": "text",
            "text": "No provider keys are held yet. Add one under Keys in the app.",
        }

    ranked = _drone_ranked(ctx)
    first_ranked = ranked[0] if ranked else None

    if tokens:
        # §5.4: a provider's eligible models.
        provider = tokens[0]
        if provider not in held:
            return {
                "kind": "text",
                "text": f"{provider} has no key here. Add one under Keys in the app.",
            }
        rows = _eligible_rows(ctx, provider=provider, tools=True)
        ranked_rows = [r for r in ranked if r.get("provider") == provider]
        seen = {(r.get("provider"), r.get("id")) for r in ranked_rows}
        remaining = [r for r in rows if (r.get("provider"), r.get("id")) not in seen]
        remaining.sort(key=_tier_key)
        ordered = ranked_rows + remaining

        current = _current_drone(ctx)
        offset = (page - 1) * _PAGE_SIZE
        window = ordered[offset : offset + _PAGE_SIZE]
        options = []
        for r in window:
            rid = r.get("id")
            label = r.get("label") or rid
            badges = []
            if first_ranked is not None and (r.get("provider"), rid) == (first_ranked.get("provider"), first_ranked.get("id")):
                badges.append("Aedelsten pick")
            is_current = bool(current and (r.get("provider"), rid) == current)
            if is_current:
                badges.append("current drone")
            flagged = _flagged(r)
            if flagged:
                badges.append(_KEY_FAILED_BADGE)
            parts = []
            if r.get("tier"):
                parts.append(r["tier"])
            parts.extend(badges)
            options.append(
                {
                    "label": label,
                    "value": f"drone use {r.get('provider')} {rid}",
                    "tier": r.get("tier") or "",
                    "price": r.get("price") or "",
                    "badges": badges,
                    "current": is_current,
                    "attention": True if flagged else None,
                    "hint": " · ".join(parts),
                }
            )
        if offset + _PAGE_SIZE < len(ordered):
            options.append(
                {"label": "More…", "value": f"drone {provider} --page {page + 1}", "hint": ""}
            )
        return {
            "kind": "choice",
            "question": f"Which {provider} model should type your code?",
            "options": options,
        }

    # §5.3: first the provider.
    current = _current_drone(ctx)
    options = []
    if first_ranked is not None:
        rid = first_ranked.get("id")
        label = first_ranked.get("label") or rid
        p = first_ranked.get("provider")
        options.append(
            {
                "label": f"Aedelsten pick: {label}",
                "value": f"drone use {p} {rid}",
                "badges": ["Aedelsten pick"],
                "tier": first_ranked.get("tier") or "",
                "price": first_ranked.get("price") or "",
                "hint": f"{p} · Aedelsten pick",
            }
        )
    providers = sorted({r.get("provider") for r in eligible if r.get("provider")})
    for p in providers:
        prows = [r for r in eligible if r.get("provider") == p]
        n = len(prows)
        is_current = bool(current and current[0] == p)
        badges = ["current drone"] if is_current else []
        hint = ""
        if is_current:
            hint = f"current drone · {current[1]}" if current[1] else "current drone"
        all_flagged = bool(prows) and all(_flagged(r) for r in prows)
        if all_flagged:
            badges.append(_KEY_FAILED_BADGE)
            hint = f"{hint} · {_KEY_FAILED_BADGE}" if hint else _KEY_FAILED_BADGE
        options.append(
            {
                "label": f"{p} ({n} models)",
                "value": f"drone {p}",
                "current": is_current,
                "badges": badges,
                "attention": True if all_flagged else None,
                "hint": hint,
            }
        )

    if first_ranked is None:
        question = (
            "Which provider should type your code? "
            "Aedelsten could not be reached; listed by tier."
        )
    else:
        question = (
            "Which provider should type your code? "
            "Aedelsten ranks your keys for coding under $1 per 1M tokens."
        )
    return {
        "kind": "choice",
        "question": question,
        "options": options,
        "preamble": _drone_preamble(ctx),
        "actions": [dict(a) for a in _DRONE_ACTIONS],
    }


def _h_coms(ctx, args):
    arg = args.strip()
    states = {}
    f = getattr(ctx, "channel_states", None)
    if callable(f):
        try:
            states = f() or {}
        except Exception:
            states = {}
    doc = guides.load("channels")
    if not arg:
        options = [{"label": "This window", "value": "coms", "hint": "always on", "disabled": True}]
        for g in doc["guides"]:
            opt = {"label": g["title"], "value": "coms " + g["id"], "web": g["web"],
                   "icon": "/guides/logos/" + g["logo"]}
            st = states.get(g.get("ext"))
            if g["status"] == "planned":
                opt["disabled"] = True
                opt["hint"] = "planned"
            else:
                opt["href"] = "/guide/channels/" + g["id"]
                opt["hint"] = "connected" if st == "connected" else ("set up" if g["status"] == "today" else "coming next")
            options.append(opt)
        return {"kind": "choice", "question": "Which channel?", "options": options}
    g = guides.get("channels", arg)
    if g is not None:
        return {
            "kind": "text",
            "text": f"{g['title']}: open the guide in the app at /guide/channels/{g['id']} or on the web at {g['web']}",
        }
    ids = ", ".join(x["id"] for x in doc["guides"])
    return {"kind": "text", "text": f"No channel named {arg}. Channels: {ids}"}


# Anything that looks like a raw GitHub credential must never transit chat;
# the user is pointed at /keys instead (brain-blind ingestion, always).
_RAW_TOKEN_MARKERS = ("ghp_", "github_pat_", "gho_")

_KEYS_REDIRECT = (
    "That looks like a raw GitHub token — secrets never travel through chat "
    "(they would land in the thinking provider's prompt logs). Add or manage "
    "GitHub tokens safely under /keys, in the app: /keys"
)


def _repo_split(args: str):
    """Positionals + ``--flag value`` options from a /repo argument string."""
    try:
        tokens = shlex.split(args)
    except ValueError:
        tokens = args.split()
    pos, opts = [], {}
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith("--"):
            key = tok[2:]
            if "=" in key:
                key, val = key.split("=", 1)
                opts[key] = val
            elif i + 1 < len(tokens):
                opts[key] = tokens[i + 1]
                i += 1
            else:
                opts[key] = ""
        else:
            pos.append(tok)
        i += 1
    return pos, opts


def _repo_accounts_line(ctx) -> str:
    accounts = {}
    f = getattr(ctx, "repo_accounts", None)
    if callable(f):
        try:
            accounts = (f() or {}).get("accounts") or {}
        except Exception:
            accounts = {}
    if not accounts:
        return "GitHub accounts: none yet — add one under /keys."
    names = ", ".join(sorted(accounts))
    return f"GitHub accounts: {names}"


def _repo_list_text(ctx) -> str:
    repos = []
    f = getattr(ctx, "repo_list", None)
    if callable(f):
        try:
            repos = f() or []
        except Exception:
            repos = []
    lines = ["Trusted repositories:"]
    if not repos:
        lines.append("  (none yet — `/repo add <owner>/<name>` to register one)")
    for r in repos:
        acct = r.get("account") or "unbound"
        heading = r.get("heading")
        tag = f"  [🧭 {heading}]" if heading else ""
        lines.append(f"  {r.get('slug')}  →  {acct}{tag}    {r.get('path', '')}")
    lines.append(_repo_accounts_line(ctx))
    return "\n".join(lines)


def _h_repo(ctx, args):
    raw = (args or "").strip()
    low = raw.lower()
    for marker in _RAW_TOKEN_MARKERS:
        if marker in low:
            return {"kind": "text", "text": _KEYS_REDIRECT}

    pos, opts = _repo_split(raw)
    sub = pos[0].lower() if pos else ""

    if not raw or sub == "list":
        return {"kind": "text", "text": _repo_list_text(ctx)}

    if sub == "login":
        return {"kind": "text", "text": _KEYS_REDIRECT}

    if sub == "add":
        if len(pos) < 2:
            return {"kind": "text",
                    "text": "Usage: /repo add <owner>/<name> [--path <dir>] [--account <name>] [--heading <heading>]"}
        slug = pos[1]
        try:
            try:
                rec = ctx.repo_add(slug, path=opts.get("path"),
                                   account=opts.get("account"),
                                   heading=opts.get("heading"))
            except TypeError:
                # Older host contexts predate the heading argument.
                rec = ctx.repo_add(slug, path=opts.get("path"),
                                   account=opts.get("account"))
        except Exception as exc:  # noqa: BLE001 — a door must never crash
            return {"kind": "text", "text": f"Could not register {slug}: {exc}"}
        acct = rec.get("account") or "unbound"
        return {"kind": "text",
                "text": (f"Registered {rec.get('slug')} at {rec.get('path')} "
                         f"→ GitHub account: {acct}")}

    if sub == "clone":
        if len(pos) < 2:
            return {"kind": "text",
                    "text": "Usage: /repo clone <owner>/<name> [--path <dir>] [--account <name>] [--heading <heading>]"}
        slug = pos[1]
        try:
            try:
                rec = ctx.repo_clone(slug, path=opts.get("path"),
                                     account=opts.get("account"),
                                     heading=opts.get("heading"))
            except TypeError:
                rec = ctx.repo_clone(slug, path=opts.get("path"),
                                     account=opts.get("account"))
        except Exception as exc:  # noqa: BLE001
            return {"kind": "text", "text": f"Could not clone {slug}: {exc}"}
        acct = rec.get("account") or "unbound"
        heading = rec.get("heading") or "—"
        return {"kind": "text",
                "text": (f"Cloned {rec.get('slug')} to {rec.get('path')} "
                         f"→ GitHub account: {acct}, heading: {heading}")}

    if sub == "heading":
        if len(pos) < 2:
            return {"kind": "text",
                    "text": "Usage: /repo heading <owner>/<name> [<heading>|--clear]"}
        slug = pos[1]
        if opts.get("heading"):
            heading = opts["heading"]
        elif "clear" in opts:
            heading = "--clear"
        else:
            heading = pos[2] if len(pos) > 2 else ""
        value = None if heading in ("", "--clear", "clear", "none") else heading
        try:
            rec = ctx.repo_heading(slug, value)
        except Exception as exc:  # noqa: BLE001
            return {"kind": "text", "text": f"Could not bind {slug}: {exc}"}
        if value:
            return {"kind": "text",
                    "text": f"{rec.get('slug')} is now bound to heading: {rec.get('heading')}"}
        return {"kind": "text",
                "text": f"Cleared the heading binding for {rec.get('slug')}."}

    if sub == "use":
        if len(pos) < 2:
            return {"kind": "text",
                    "text": "Usage: /repo use <owner>/<name> --account <name>"}
        slug = pos[1]
        account = opts.get("account") or (pos[2] if len(pos) > 2 else "")
        if not account:
            return {"kind": "text",
                    "text": "Usage: /repo use <owner>/<name> --account <name>"}
        try:
            rec = ctx.repo_use_account(slug, account)
        except Exception as exc:  # noqa: BLE001
            return {"kind": "text", "text": f"Could not bind {slug}: {exc}"}
        return {"kind": "text",
                "text": f"{rec.get('slug')} now pushes as GitHub account: {account}"}

    if sub == "remove":
        if len(pos) < 2:
            return {"kind": "text", "text": "Usage: /repo remove <owner>/<name>"}
        slug = pos[1]
        try:
            ok = ctx.repo_remove(slug)
        except Exception as exc:  # noqa: BLE001
            return {"kind": "text", "text": f"Could not remove {slug}: {exc}"}
        if not ok:
            return {"kind": "text", "text": f"No registered repository named {slug}."}
        return {"kind": "text",
                "text": f"Removed {slug} from the trusted repositories (files kept on disk)."}

    return {"kind": "text", "text": _repo_list_text(ctx)}


# ── /kin: the dead drop between imprinted kin ───────────────────────────────


def _kin_dir(ctx):
    """The door's kin directory, or None when the door has no dead drop."""
    getter = getattr(ctx, "kin_dir", None)
    if not callable(getter):
        return None
    try:
        path = getter()
    except Exception:  # noqa: BLE001 - a door without kin must not crash a command
        return None
    return Path(path) if path else None


def _kin_default_name(ctx) -> str:
    getter = getattr(ctx, "kin_default_name", None)
    if not callable(getter):
        return ""
    try:
        return str(getter() or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _kin_aedk(ctx) -> str:
    getter = getattr(ctx, "kin_aedk", None)
    if not callable(getter):
        return ""
    try:
        return str(getter() or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _kin_card_text(ctx, kin_dir, kinlink, name):
    info = kinlink.ensure_kin_ready(kin_dir, name=name or None, aedk=_kin_aedk(ctx))
    my_pub = kinlink.unb64u(info["pub"])
    lines = [
        f"Kin dead drop: {info['name']}",
        f"Fingerprint: {info['fp']} · key source: {info['source']}",
        f"Pair token: {info['pair_token']}",
    ]
    if info.get("aedk_pair_token"):
        lines.append(f"AEDK-Root pair token: {info['aedk_pair_token']}")
        lines.append(f"Link fingerprint to AEDK-Root: {info['aedk_link_fp']}")
    peers = kinlink.load_peers(kin_dir)
    if peers:
        lines.append("Trusted kin:")
        for peer_name in sorted(peers):
            rec = peers.get(peer_name) or {}
            try:
                link_fp = kinlink.link_fingerprint(my_pub, kinlink.unb64u(rec.get("pub", "")))
            except Exception:  # noqa: BLE001 - a corrupt peer line is shown, not fatal
                link_fp = "?"
            lines.append(f"  {peer_name} · link {link_fp}")
    else:
        lines.append("No kin imprinted here yet.")
    lines.append(
        "Link another body: send them this pair token, then run "
        "/kin pair <kin1:Name:pub:fp> (several tokens may be pasted at once)."
    )
    return {"kind": "text", "text": "\n".join(lines)}


def _h_kin(ctx, args):
    """§/kin: imprint and inspect kin dead-drop links (`status`, `card`, `pair`, `digest`)."""
    from harness import kin_drop
    from harness import kinlink

    tokens = args.split()
    verb = tokens[0].lower() if tokens else "status"

    kin_dir = _kin_dir(ctx)
    if kin_dir is None:
        return {"kind": "text", "text": "This door has no kin dead drop."}

    if verb == "pair":
        pasted = tokens[1:]
        if not pasted:
            return {"kind": "text",
                    "text": "Usage: /kin pair <kin1:Name:pub:fp> [<kin1:...> ...]"}
        info = kinlink.ensure_kin_ready(kin_dir, name=_kin_default_name(ctx) or None,
                                        aedk=_kin_aedk(ctx))
        my_pub = kinlink.unb64u(info["pub"])
        lines = []
        for token in pasted:
            try:
                peer_name, pub_b64, _fp = kinlink.parse_pair_token(token)
            except ValueError as exc:
                lines.append(f"✗ refused {token}: {exc}")
                continue
            kinlink.trust_peer(kin_dir, peer_name, pub_b64, imprinted_by="kin-pair")
            link_fp = kinlink.link_fingerprint(my_pub, kinlink.unb64u(pub_b64))
            lines.append(f"✓ {peer_name} is kin now · link fingerprint {link_fp}")
        if not lines:
            lines.append("Nothing was imprinted.")
        lines.append("Seal a letter with the kin_drop tool (action=send), or read one with "
                     "action=check. Both bodies must show the same link fingerprint.")
        return {"kind": "text", "text": "\n".join(lines)}

    if verb == "digest":
        peer = " ".join(tokens[1:]).strip() or None
        try:
            kinlink.ensure_kin_ready(kin_dir, name=_kin_default_name(ctx) or None,
                                     aedk=_kin_aedk(ctx))
            text = kin_drop.witness_digest(kin_dir, peer=peer)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - kin_drop refuses via SystemExit
            return {"kind": "text", "text": f"Kin digest unavailable: {exc}"}
        return {"kind": "text", "text": text}

    if verb in ("status", "card"):
        name = " ".join(tokens[1:]).strip() if verb == "card" else ""
        try:
            return _kin_card_text(ctx, kin_dir, kinlink, name)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - keys refuse via SystemExit
            return {"kind": "text", "text": f"Kin is not ready: {exc}"}

    return {"kind": "text",
            "text": ("Usage: /kin [status | card [<Name>] | pair <kin1:...> [...] | "
                     "digest [<Peer>]]")}


def _h_manifest(ctx, args):
    """§/manifest: show the build ledger (read-only)."""
    from harness import manifest

    getter = getattr(ctx, "memory_dir", None)
    if not callable(getter):
        return {"kind": "text", "text": "This door has no build ledger."}
    try:
        memory_dir = getter()
    except Exception:  # noqa: BLE001 - a door without a ledger must not crash a command
        return {"kind": "text", "text": "This door has no build ledger."}
    if not memory_dir:
        return {"kind": "text", "text": "This door has no build ledger."}
    return {"kind": "text", "text": manifest.summary_text(manifest.load(memory_dir))}


def _h_rollover(ctx, args):
    """§/rollover: archive this thread and carry a fresh context now."""
    fn = getattr(ctx, "rollover", None)
    if not callable(fn):
        return {"kind": "text",
                "text": "This door cannot roll this conversation over."}
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001 - a rollover must never crash a door
        return {"kind": "text", "text": f"Rollover failed: {exc}"}
    if result is None:
        return {"kind": "text",
                "text": "Nothing was rolled over: this thread has no exchange to carry."}
    if isinstance(result, dict):
        carried = result.get("carried_exchanges")
        if carried is None:
            text = "Rolled over."
        else:
            before, after = result.get("tokens_before"), result.get("tokens_after")
            size = (f" (~{before} → ~{after} tokens)"
                    if before is not None and after is not None else "")
            text = (f"Rolled over: {carried} exchange(s) carried{size}. "
                    f"The rest is archived and in the journal.")
        return {"kind": "text", "text": text, "rollover": result}
    return {"kind": "text", "text": str(result)}


def registry() -> list[Command]:
    """A fresh list of the core commands, in canonical order."""
    return [
        Command("new", "Start a fresh conversation.", "none", _h_new),
        Command("status", "Show the body's current status.", "none", _h_status),
        Command("compact", "Compact the conversation history.", "none", _h_compact),
        Command("soul", "Show the soul text.", "none", _h_soul),
        Command("model", "Choose the model across held providers.", "choice", _h_model),
        Command("supreme", "Plan a task across every held provider.", "text", _h_supreme),
        Command("drone", "Choose the worker drone across your keys.", "choice", _h_drone),
        Command("runtime", "The checked Python this body uses.", "text", _h_runtime),
        Command("coms", "Connect a way to talk to your mind.", "choice", _h_coms),
        Command("repo", "Manage trusted repositories and GitHub accounts.", "text", _h_repo),
        Command("kin",
                "Imprint and inspect kin dead-drop links (/kin card, /kin pair, /kin digest)",
                "choice", _h_kin),
        Command("rollover", "Archive and roll over the conversation to a fresh context.",
                "none", _h_rollover),
        Command("manifest", "Show the build ledger.", "none", _h_manifest),
    ]


def describe(cmds: Iterable[Command]) -> list[dict]:
    """Plain data for doors: name, description, argument kind."""
    return [{"name": c.name, "description": c.description, "arg": c.arg} for c in cmds]


def registry_hash(cmds: Iterable[Command]) -> str:
    """First 16 hex chars of the sha256 over the canonical description."""
    blob = json.dumps(describe(cmds), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def needs_sync(stored: Optional[str], current: str) -> bool:
    """True when the stored hash differs from the current one (None differs)."""
    return stored != current


def run(name: str, args: str, ctx, cmds: Optional[Iterable[Command]] = None) -> dict:
    """Run a command by name + argument string; never raises."""
    if cmds is None:
        cmds = registry()
    clean = (name or "").strip()
    if clean.startswith("/"):
        clean = clean[1:]
    clean = clean.lower()
    args = (args or "").strip()

    for c in cmds:
        if c.name == clean:
            try:
                return c.handler(ctx, args)
            except Exception as exc:  # noqa: BLE001 — a door must never crash
                return {"kind": "text", "text": f"Command /{clean} failed: {exc}"}

    return {"kind": "unknown", "text": f"Unknown command: /{clean}"}
