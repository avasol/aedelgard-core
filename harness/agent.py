"""Core agent — wraps the Anthropic API with tools, memory, and safety.

Prompt caching strategy (3 explicit breakpoints, see harness/memory.py for details):

  1. cache_control on the LAST tool definition
       → caches the `tools` prefix on its own.
       → survives changes to system[0] (unlikely but cheap insurance).

  2. cache_control on system[0] (the stable block built by MemoryManager)
       → caches tools + stable system as one prefix.
       → this is the big win: all of SOUL/IDENTITY/USER/MEMORY and any
         project .md files in config/ ride free reads after the first call.

  3. cache_control on the LAST block of the LAST message (injected per-call)
       → caches the growing message history, advancing as conversation grows.
       → captures the tool_use ↔ tool_result cascade within a turn.
       → implemented via _attach_trailing_cache_control() to avoid mutating
         stored conversation state.

Usage tokens are logged after every API call so you can verify caching is
actually engaging. You want cache_read to climb on the second API call within
a turn and stay high afterward.
"""

import asyncio
import inspect
import os
import hashlib
import json
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path
from . import aedelsten
from .response_status import with_status, with_stream_status, record as record_response_status
from .redact import redact_secrets  # THE VEIL
from .providers import make_provider
from .thinking_preservation import (
    replaying_thinking as _replaying_thinking,
    is_prefix_mismatch_error as _is_prefix_mismatch_error,
    strip_thinking_blocks as _strip_thinking_blocks,
    recovery_mode as _tp_recovery_mode,
)  # THE PRESERVED-THINKING GUARD (Anthropic 2026-10-01)
from .memory import MemoryManager
from . import volatile_tail  # THE VOLATILE TAIL (docs/SPEC_volatile_tail.md)
from . import cache_ttl  # THE LONG TIDE (docs/SPEC_cache_ttl.md)
from . import context_ceiling as _context_ceiling  # THE MEASURED CEILING
from . import prompt_anatomy  # canonical caching mode (cache_mode_for)
from .journal import ConversationJournal
from .cascade import CascadeLedger
from .recall_trace import RecallLedger
from . import convo_capture as _convo_capture
from .background_turns import is_background_channel, background_refusal_message
# Trim continuity bridge. Imported DEFENSIVELY: the bridge is a continuity
# nicety, and its absence must never stop the body from booting. This matters
# because the frozen fallback bundle (used only on an offline first run, before
# any Mind is present) does not necessarily carry bridge.py — and a top-level
# import would turn that into a hard ImportError. Degrade to None instead; the
# call sites below are guarded. On any body with a Mind, harness/ comes from the
# unsigned auto-updating Mind bundle and the bridge is present.
try:
    from .bridge import build_bridge as _build_trim_bridge, inject_bridge as _inject_trim_bridge
except Exception:  # noqa: BLE001 — never let a continuity feature block boot
    _build_trim_bridge = None
    _inject_trim_bridge = None
# THE MESSAGE HEALERS (harness/message_healers.py): the pure, in-place repairs
# of the live message list — re-exported by name so the hot path below and the
# tests keep reaching for them through the agent.
from .message_healers import (  # noqa: F401  (re-exported surface)
    _sanitize_tool_pairs,
    _strip_orphan_tool_results,
    _strip_empty_text_blocks,
    _contains_tool_use,
    _contains_tool_result,
    _EMPTY_TOOL_RESULT,
)
from .tools import TOOL_DEFINITIONS, execute_tool
from .safety import classify_command, format_safety_notice
from harness import ext_runtime
from harness import adjudicator, progress_pipe, tier_routing, tool_signals

log = logging.getLogger("aedelgard")


# Context-window warnings: track 90%/95% crossings per model, nudge via Discord, reset below 90%.
CONTEXT_WINDOW_DEFAULT = 200_000  # tokens — applies to Sonnet/Opus/Haiku 4.x

# Only list explicit overrides here. Anything unknown falls back to the default.
CONTEXT_WINDOW_OVERRIDES = {
    # 1M-context models
    "claude-opus-4-5-1m": 1_000_000,
    "claude-sonnet-4-5-1m": 1_000_000,
    "claude-opus-4-7": 1_000_000,
    "claude-opus-4-8": 1_000_000,
    "claude-opus-4-6": 1_000_000,
    "claude-fable-5": 1_000_000,
    "claude-fable-5-1": 1_000_000,
    "claude-sonnet-5": 1_000_000,
    "claude-opus-5": 1_000_000,
    "claude-sonnet-4-6": 1_000_000,
    # Gemini (2026-09-06): a Gemini brain fell through to the 200k default
    # -> a false "128% of context" alarm and a premature history trim on a
    # model that actually carries 1,048,576 input tokens (inputTokenLimit,
    # verified live). Static floor only; discovery below overrides it.
    "gemini-3.1-pro-preview": 1_048_576,
    "gemini-3.8-flash": 1_048_576,
    "gemini-3.5-flash-lite": 1_048_576,
    "gemini-2.5-pro": 1_048_576,
    "gemini-2.5-flash": 1_048_576,
    "gemini-flash-latest": 1_048_576,
    "gemini-pro-latest": 1_048_576,
}

# THE MISSING GLOBAL (found 2026-08-29, writing test_embedded_first.py):
# _DISCOVERED_CONTEXT_WINDOWS: populated by _run_model_discovery() to avoid NameError in outage fallback.
_DISCOVERED_CONTEXT_WINDOWS: dict = {}
# Aedelsten's `caching` per model id ("automatic" / "explicit_unwired" / "none").
_DISCOVERED_CACHING: dict = {}

WARN_TIER_ATTENTION = "attention"  # 90%
WARN_TIER_URGENT = "urgent"        # 95%
_TIER_RANK = {WARN_TIER_ATTENTION: 1, WARN_TIER_URGENT: 2}


_PROVIDER_CONTEXT_WINDOWS: dict[tuple[str, str], int] = {}


def _normalize_provider(name: str) -> str:
    """Map a provider label to the body's canonical provider name. Aedelsten
    says "google"; the body says "gemini" (and "aedelgard" rides the anthropic
    relay). Without this the provider-keyed maps miss exactly where they are
    most needed."""
    return _AEDELSTEN_PROVIDER_ALIASES.get((name or "").lower(),
                                          (name or "").lower())


def _resolve_context_window(model: str, provider: str | None = None) -> int:
    """The context window for a model, provider-aware.

    THE DEAD MAP, MADE LIVE (2026-09-30): _PROVIDER_CONTEXT_WINDOWS was
    populated at two discovery sites and read NOWHERE -- a half-built seam that
    could not disambiguate provider-specific models. It is now consulted, keyed
    on the NORMALIZED (provider, model), between the bare-id discovery and the
    static table: a strictly additive source, so values are unchanged for every
    model already discovered (the provider-keyed entries come from the same
    calls). Pre-wires the Aedelsten (provider, model) plan.
    """
    env = os.environ.get("AGENT_CONTEXT_WINDOW")
    if env and env.isdigit():
        return int(env)
    key = (model or "").lower()
    v = _DISCOVERED_CONTEXT_WINDOWS.get(key)
    if v:
        return v
    if provider:
        v = _PROVIDER_CONTEXT_WINDOWS.get((_normalize_provider(provider), key))
        if isinstance(v, int) and v > 0:
            return v
    return CONTEXT_WINDOW_OVERRIDES.get(key) or CONTEXT_WINDOW_DEFAULT


_DISCOVERY_DONE = False


def _run_model_discovery(api_key: str = "") -> None:
    """Discover context windows per model id, once per process.

    Provider-aware: the seam made the brain swappable, but a context window
    known only for Claude means any other brain silently inherits the 200k
    default. Sources, each optional and swallowed on failure:
      1. Anthropic  models.list() -> max_input_tokens   (if a Claude key is set)
      2. Gemini     /v1beta/models -> inputTokenLimit   (if a Gemini key is set)
      3. Aedelsten   GET /v1/models -> context_window    (cross-provider catalogue;
                                                          never overrides 1 or 2)
    Whatever is left falls to CONTEXT_WINDOW_OVERRIDES / the default."""
    global _DISCOVERED_CONTEXT_WINDOWS, _DISCOVERY_DONE
    if _DISCOVERY_DONE:
        return
    try:
        if api_key:
            import anthropic as _ant
            client = _ant.Anthropic(api_key=api_key)
            for m in client.models.list().data:
                ctx = getattr(m, "max_input_tokens", None)
                if ctx and isinstance(ctx, int):
                    _DISCOVERED_CONTEXT_WINDOWS[m.id.lower()] = ctx
                    _PROVIDER_CONTEXT_WINDOWS[("anthropic", m.id.lower())] = ctx
    except Exception as exc:
        log.warning(f"Model discovery (anthropic) failed: {exc}")
    try:
        gkey = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if gkey:
            import urllib.request as _ur
            url = f"https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key={gkey}"
            with _ur.urlopen(url, timeout=5) as r:
                for m in json.loads(r.read().decode()).get("models", []):
                    ctx = m.get("inputTokenLimit")
                    name = (m.get("name") or "").split("/")[-1].lower()
                    if name and isinstance(ctx, int) and ctx > 0:
                        _DISCOVERED_CONTEXT_WINDOWS[name] = ctx
                        _PROVIDER_CONTEXT_WINDOWS[("gemini", name)] = ctx
    except Exception as exc:
        log.warning(f"Model discovery (gemini) failed: {exc}")
    try:
        import urllib.request as _ur
        with _ur.urlopen(f"{aedelsten.base_url()}/models", timeout=3) as r:
            data = json.loads(r.read().decode())
            models = data.get("models", data) if isinstance(data, dict) else data
            for m in models or []:
                mid = (m.get("id") or "").lower()
                ctx = _context_ceiling.real_window(m)
                _context_ceiling.remember(mid, m)
                if mid and ctx:
                    _DISCOVERED_CONTEXT_WINDOWS.setdefault(mid, ctx)
                if mid and isinstance(m.get("caching"), str):
                    _DISCOVERED_CACHING[mid] = m["caching"]
                elif mid:
                    # Aedelsten omitted caching: derive the canonical mode so
                    # implicit-caching brains still get the cached spill budget.
                    try:
                        _mode = prompt_anatomy.cache_mode_for(
                            provider=m.get("provider", "") or "", model=mid
                        ).get("mode", "")
                        _DISCOVERED_CACHING[mid] = {
                            "implicit": "automatic",
                            "explicit": "explicit",
                        }.get(_mode, "none")
                    except Exception:
                        log.debug("caching derive failed for %s", mid, exc_info=True)
    except Exception as exc:
        log.warning(f"Model discovery (aedelsten) failed: {exc}")
    log.info(f"Model discovery: {len(_DISCOVERED_CONTEXT_WINDOWS)} models loaded.")
    _DISCOVERY_DONE = True




# Aedelsten endpoint — model intelligence service (aedelgard.com/v1)
# Falls back to the name-heuristic if the service is unavailable.
_aedelsten_cache: dict | None = None
_aedelsten_cache_at: float = 0.0
_AEDELSTEN_TTL = 3600.0  # 1 hour — matches service ttl_seconds

# THE EMBEDDED-FIRST DOCTRINE (2026-08-29): "If we have an
# Aedelgard key, we first attempt to summon the 'embedded' in the key
# provider — if there is one. Otherwise we fall back on the models and
# /keys added to the Aedelgard keyring." AGENT_PROVIDER at this point in
# the boot sequence is already the FINAL resolved choice — post THE
# AEDELGARD SAFETY NET (boot_healing.py) and keyring.active_brain()'s
# decline-by-default doctrine (sealed 2026-08-03: broker is the default at
# ALL times unless the user explicitly chose a direct vendor). Reading it
# here never re-litigates that choice — it only scopes the Aedelsten query
# (and, for /supreme, the execution path too) to match it. "aedelgard"
# maps to "anthropic" because hq/relay.py is a transparent ANTHROPIC
# completion relay — that is the one vendor the broker actually executes.
_AEDELSTEN_PROVIDER_ALIASES = {
    "aedelgard": "anthropic",
    "google": "gemini",
    "custom": "openai",   # OpenAI-compatible custom endpoints
}


def _aedelsten_provider_scope() -> str:
    """Which vendor Aedelsten should rank within, right now, for this body."""
    provider = (os.environ.get("AGENT_PROVIDER") or "anthropic").lower()
    return _AEDELSTEN_PROVIDER_ALIASES.get(provider, provider)


def _query_aedelsten(
    task: str = "reasoning",
    budget_per_1m: float | None = None,
    providers: str = "anthropic",
    features: str = "tool_use",
    timeout: float = 5.0,
) -> list[dict]:
    """Query /v1/recommend and return the ranked list.

    Results are cached for ttl_seconds so the agent does not call Aedelsten
    on every /supreme invocation. Returns [] on any error — an Aedelsten
    outage must never raise past this function; every caller already treats
    an empty list as "use the local heuristic instead."
    """
    global _aedelsten_cache, _aedelsten_cache_at
    import time as _time, urllib.request as _req, urllib.error as _ue

    cache_key = f"{task}|{budget_per_1m}|{providers}|{features}"
    now = _time.monotonic()
    if _aedelsten_cache and _aedelsten_cache.get("_key") == cache_key:
        if now - _aedelsten_cache_at < _AEDELSTEN_TTL:
            return _aedelsten_cache.get("ranked", [])

    params = f"task={task}&providers={providers}&features={features}"
    if budget_per_1m is not None:
        params += f"&budget_per_1m={budget_per_1m}"
    url = f"{aedelsten.base_url()}/recommend?{params}"
    try:
        with _req.urlopen(url, timeout=timeout) as r:
            data = json.loads(r.read())
        ranked = data.get("ranked", [])
        _aedelsten_cache = {"_key": cache_key, "ranked": ranked}
        _aedelsten_cache_at = now
        return ranked
    except Exception as e:
        log.debug("Aedelsten query failed (%s) — using fallback heuristic", e)
        return []
_query_palantir, _palantir_provider_scope = _query_aedelsten, _aedelsten_provider_scope  # old names, one release cycle (SPEC_aedelsten §4)


def _ranked_model_id(row: dict) -> str | None:
    """Tolerant reader for an Aedelsten /recommend row's model id.

    The service has emitted this field under BOTH names historically — the
    original "model_id", then "id" from 2026-09-18 (commit that added
    /v1/faculties), restored to emit both on 2026-09-23 after a customer's
    body died at boot with KeyError: 'model_id'. The server now sends both,
    but this reader means a future rename on either side can never again
    raise past a boot path: we accept either key, and return None on neither
    (callers already fall back to a safe literal).

    Cross-boundary discipline (SCARS S001): verify shape at the destination,
    and never trust that a remote contract is stable.
    """
    if not isinstance(row, dict):
        return None
    mid = row.get("model_id") or row.get("id")
    return mid if isinstance(mid, str) and mid else None


def _resolve_default_anthropic_model() -> str:
    """The body's default Anthropic-shaped model id when AGENT_MODEL is
    unset. Asks Aedelsten for the live-recommended workhorse (general-purpose,
    tool_use-capable) instead of a literal that silently goes stale as
    Anthropic ships new flagships. A short 3s timeout — this runs once,
    synchronously, at Agent construction (boot), so a slow/unreachable
    Aedelsten must not meaningfully delay every restart. Falls back to the
    last-known Anthropic literal on any failure — never blocks boot."""
    ranked = _query_aedelsten(
        task="general", providers="anthropic", features="tool_use", timeout=3.0,
    )
    if ranked:
        mid = _ranked_model_id(ranked[0])
        if mid:
            return mid
    return "claude-sonnet-5"


def _initial_model(explicit, env_value, provider) -> str:
    """The boot model belongs to the brain. AGENT_MODEL is optional; a Claude id is never sent to a non-Claude brain that has its own default."""
    if explicit:
        return explicit
    env = (env_value or '').strip()
    name, pdef = getattr(provider, 'name', ''), getattr(provider, 'default_model', None)
    if name == 'fallback' and isinstance(rungs := getattr(provider, '_rungs', None), (list, tuple)) and rungs:
        r0 = rungs[0]
        if isinstance(rm := getattr(r0, 'model', None), str) and rm and (not env or env.lower().startswith('claude-')):
            return rm
        _p0 = r0.get() if callable(getattr(r0, 'get', None)) else None
        name, pdef = getattr(_p0, 'name', name), getattr(_p0, 'default_model', pdef)
    if name not in ('anthropic', 'aedelgard', 'fallback') and isinstance(pdef, str) and pdef and (not env or env.lower().startswith('claude-')):
        return pdef
    if env:
        return env
    return _resolve_default_anthropic_model() if _aedelsten_provider_scope() == 'anthropic' else 'claude-sonnet-5'


def _get_supreme_model() -> str:
    """Return the best model for planning tasks.

    A vendor-compatible AGENT_SUPREME_MODEL / AGENT_REFLECTION_MODEL pin wins
    first (three-tier routing); otherwise Aedelsten's ranking, then the
    Anthropic name-heuristic as the last resort.
    """
    scope = _aedelsten_provider_scope()
    override = tier_routing.supreme_model_override(scope)
    if override:
        return override
    ranked = _query_aedelsten(
        task="reasoning",
        providers=scope,
        features="tool_use",
    )
    if ranked:
        best = _ranked_model_id(ranked[0])
        if best:
            log.debug("Aedelsten supreme (%s): %s (score=%s)", scope, best, ranked[0].get("score"))
            return best

    # Fallback: name-heuristic over discovered + static tables
    import re as _re

    def _rank(mid: str) -> tuple:
        m = mid.lower()
        tier = 3 if "opus" in m else (2 if "sonnet" in m else 1)
        nums = tuple(int(x) for x in _re.findall(r"\d+", m))
        return (tier, nums)

    candidates = dict(CONTEXT_WINDOW_OVERRIDES)
    candidates.update(_DISCOVERED_CONTEXT_WINDOWS)
    if not candidates:
        return "claude-opus-4-6"
    best = max(candidates.keys(), key=_rank)
    log.debug("Aedelsten unavailable — heuristic supreme: %s", best)
    return best


async def call_planner(
    task: str,
    api_key: str,
    *,
    stable_context: str = "",
    history: list | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> tuple[str, str]:
    """Fire a single focused call to the supreme (highest-ranked) model.

    Receives the agent's stable context (soul, constitution, config) and the
    current conversation history so the oracle plans with full situational
    awareness. Returns (plan_text, supreme_model_id).

    ``provider``/``model`` let a caller (THE COMMON TONGUE's /supreme) name the
    ranked provider and model explicitly; when omitted the historical
    scope/heuristic resolution is used unchanged.
    """
    scope = provider if provider is not None else _aedelsten_provider_scope()
    supreme = model if model is not None else _get_supreme_model()
    log.info(f"/supreme: summoning {supreme} for planning task "
             f"({len(task)} chars), scope={scope}")

    context_section = (
        "\n\n---\n\n## WHO YOU ARE PLANNING FOR\n\n"
        "The executor that will carry out this plan is the current body agent. "
        "Its identity, soul, constitution, config, and coding principles follow.\n\n"
        + stable_context
    ) if stable_context else ""

    system = "\n".join([
        "You are a strategic planning intelligence. You receive a task — along with",
        "the identity, soul, constitution, and config of the AI agent that will execute",
        "your plan — and produce a detailed, actionable plan that executor can follow.",
        "Your entire output is the plan — no preamble, no sign-off.",
        "",
        "Structure your plan as follows:",
        "",
        "## GOAL",
        "One sentence. Unambiguous success state.",
        "",
        "## PHASES",
        "Numbered phases. Each phase contains:",
        "- Objective (one sentence)",
        "- Steps (numbered, concrete, executor-runnable)",
        "- Success criterion (how to verify this phase is done — by artifact, not by exit code)",
        "",
        "## RISKS & MITIGATIONS",
        "What can go wrong, how to detect it, what to do.",
        "",
        "## OPEN QUESTIONS",
        "What must be resolved before or during execution.",
        "",
        "## DEFINITION OF DONE",
        "How we know the whole task is finished. Specific. Checkable.",
        "",
        "Be specific. Be terse. Eliminate filler. Every step must be executor-runnable.",
    ]) + context_section

    # Build messages: history (stripped of cache_control) + task
    msgs: list = []
    for m in (history or []):
        role = m.get("role", "")
        cnt = m.get("content", "")
        if role not in ("user", "assistant"):
            continue
        # Flatten content blocks to plain text for the planner
        if isinstance(cnt, list):
            text = " ".join(
                b.get("text", "") for b in cnt
                if isinstance(b, dict) and b.get("type") == "text"
            ).strip()
            if not text:
                continue
            cnt = text
        if cnt:
            msgs.append({"role": role, "content": cnt})
    msgs.append({"role": "user", "content": task})

    try:
        if scope == "anthropic":
            # Unchanged path — byte-identical to the original, direct-SDK call.
            import anthropic as _ant
            client = _ant.Anthropic(api_key=api_key)
            response = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: client.messages.create(
                    model=supreme,
                    max_tokens=4096,
                    system=system,
                    messages=msgs,
                ),
            )
            plan_text = (
                response.content[0].text
                if response.content
                else "(planner returned empty response)"
            )
            usage_line = (f"input={response.usage.input_tokens} "
                          f"output={response.usage.output_tokens}")
        else:
            # THE DOCTRINE, WIDENED (2026-08-29): no Anthropic access at all
            # for this body (no aedk, no direct ANTHROPIC_API_KEY) — fall
            # back to whichever vendor the keyring actually has attached,
            # executed via the SAME provider seam the rest of the harness
            # uses (never a second hand-rolled client per vendor).
            from .providers import make_provider
            provider = make_provider(scope)
            resp = await provider.complete(
                model=supreme, max_tokens=4096,
                system=[{"type": "text", "text": system}],
                tools=[], messages=msgs,
            )
            plan_text = "".join(
                getattr(b, "text", "") for b in resp.content
                if getattr(b, "type", "") == "text"
            ).strip() or "(planner returned empty response)"
            u = resp.usage
            usage_line = (f"input={getattr(u, 'input_tokens', 0)} "
                          f"output={getattr(u, 'output_tokens', 0)}")
        log.info(f"/supreme: plan received from {supreme} ({usage_line})")
        return plan_text, supreme
    except Exception as exc:
        log.error(f"/supreme: planner call failed: {exc}")
        return f"(planner failed: {exc})", supreme


def _estimate_msg_tokens(msg) -> int:
    """Rough token estimate for one API-format message.

    Text: JSON length / 4 (4 chars ≈ 1 token).
    Images: each base64 image_url / image block is counted as a FLAT
    800 tokens regardless of actual size — the real cost is billed by
    pixel-area by the API, but for RETENTION decisions (should this
    message be kept?) a fixed cost avoids the pathological case where
    a single screenshot drives the JSON-char estimate into the millions
    and triggers an immediate trim of the entire history.

    Deliberately cheap — retention decisions need the right order of
    magnitude, not tokenizer precision. Never raises."""
    try:
        import json as _json, re as _re
        # Serialize to JSON but replace base64 image data with a fixed
        # sentinel so the char-count isn't dominated by raw image bytes.
        raw = _json.dumps(msg, default=str)
        # Strip base64 data URLs: "data:image/...;base64,<payload>"
        stripped = _re.sub(r'data:image/[^;]+;base64,[A-Za-z0-9+/=]+',
                           'IMAGE_PLACEHOLDER', raw)
        # Also strip bare base64 blocks (Anthropic vision API format):
        # ""data":"<long-base64>"" inside image source blocks
        stripped = _re.sub(r'"data":\s*"[A-Za-z0-9+/=]{100,}"',
                           '"data": "IMAGE_PLACEHOLDER"', stripped)
        text_tokens = max(1, len(stripped) // 4)
        # Each IMAGE_PLACEHOLDER in stripped = one image removed.
        # Flat cost: 800 tokens ≈ medium-resolution screenshot (vision pricing).
        image_tokens = stripped.count('IMAGE_PLACEHOLDER') * 800
        return text_tokens + image_tokens
    except Exception:
        return max(1, len(str(msg)) // 4)


def _build_trim_receipt(tag: str, batch_dir, count: int) -> dict:
    """THE UNBROKEN THREAD (v0.21.0): a trim receipt — everything a future
    turn needs to recover dropped content by TARGETED READ, not expedition."""
    from pathlib import Path as _P
    from datetime import datetime as _dt, timezone as _tz
    now = _dt.now(_tz.utc)
    return {
        "tag": tag,
        "count": count,
        "archive_file": str(_P(batch_dir) / f"{_P(batch_dir).name}.md"),
        "journal_day": now.strftime("%Y-%m-%d"),
        "at": now.strftime("%H:%M UTC"),
    }


def _render_recovery_advisory(receipt) -> str:
    """Render the post-trim advisory. Rich dict receipts (routine trims) name
    exact readable paths — closing the race between trim and mine. Legacy
    string tags (max_tokens recovery path) keep the original wording."""
    if isinstance(receipt, dict):
        return (
            f"[SYSTEM:TRIM-RECEIPT] At {receipt['at']} a routine token-budget "
            f"trim dropped {receipt['count']} earlier message(s) from this "
            f"conversation. Their verbatim text is readable RIGHT NOW — no "
            f"search required: (1) archive file `{receipt['archive_file']}` "
            f"(read_file works even if mining hasn't finished); (2) journal "
            f"day-file `memory/journal/{receipt['journal_day']}.jsonl`. Mined "
            f"drawers (may lag by seconds) are under palace tag "
            f"`{receipt['tag']}`. If the user references content you cannot "
            f"see, PREFER these receipt paths over exploratory searching."
        )
    return (
        f"[SYSTEM:POST-RECOVERY-ADVISORY] An earlier max_tokens "
        f"cascade in this channel trimmed/reset the conversation. "
        f"The pre-incident exchange was archived to the palace. "
        f"If the user references earlier content you cannot see, "
        f"recall it with `palace_search` — the archive is filed "
        f"under channel tag `{receipt}`."
    )


def _render_max_tokens_advisory(max_tokens: int, tool_name: str = "") -> str:
    """The smaller-steps nudge injected after a max_tokens truncation.

    A max_tokens stop means the ANSWER ran long — not that the context is
    full. The recovery is therefore behavioural, not destructive: keep the
    history, tell the model to emit smaller steps, retry. This string is
    delivered as a same-channel USER turn (never a system block), so the
    frozen prefix stays byte-stable for thinking preservation + cache.
    """
    where = f" while emitting `{tool_name}`" if tool_name else ""
    return (
        f"[SYSTEM:OUTPUT-LIMIT] Your previous response was cut off at the "
        f"output ceiling ({max_tokens} tokens){where}. The conversation is "
        f"INTACT — nothing was lost. Continue, but emit SMALLER STEPS: patch "
        f"instead of rewriting whole files, split large writes into several "
        f"calls, and finish this response more compactly."
    )


def _truncated_tool_name(content) -> str:
    """Best-effort name of the tool that was mid-emission when the output
    ceiling hit — for the advisory only. '' when the truncation was text."""
    try:
        for b in content or []:
            if getattr(b, "type", None) == "tool_use":
                return getattr(b, "name", "") or ""
    except Exception:
        pass
    return ""


def _render_honest_stop(reason: str, tool_name: str = "", partial: str = "") -> str:
    """THE HONEST STOP (2026-09-30): the reply for a stop_reason the loop cannot
    continue from -- a provider `refusal`, or any reason it does not know.

    Before this, such a stop fell through `while True` and called the API again
    at once: the half-emitted tool_use was patched by _sanitize_tool_pairs as
    "interrupted", the mind was never told a refusal happened (it guessed
    max_tokens and promoted a scar on that false premise), and nothing bounded
    the loop if the refusal repeated. Now: nothing from the stopped reply is
    executed, nothing is retried automatically, the history is kept, and the
    real reason is named -- to the human and, via history, to the mind.
    """
    where = f" while writing `{tool_name}`" if tool_name else ""
    if reason == "refusal":
        what = f"The provider stopped my reply with a refusal{where}."
    else:
        what = f"My reply ended with a stop reason I cannot continue from ({reason!r}){where}."
    note = (
        f"\u26a0\ufe0f *({what} Nothing from that step was executed or written, "
        "and I did not retry it automatically. The conversation is intact. I can "
        "rephrase or split the step, or you can tell me how to proceed.)*"
    )
    return f"{partial}\n\n{note}" if partial else note


def _strip_output_limit_nudges(messages: list) -> int:
    """Remove any injected [SYSTEM:OUTPUT-LIMIT] user turns from history.

    These nudges are transient scaffolding, not conversation: left in place
    they (a) accumulate one per retry and (b) put user turns back-to-back,
    which Anthropic merges but stricter seams (Gemini role alternation) may
    reject. Called before re-injecting a fresh nudge so at most ONE is ever
    present, and on the success path once the retry has landed. Returns the
    number removed."""
    n = 0
    keep = []
    for m in messages:
        c = m.get("content")
        if (m.get("role") == "user" and isinstance(c, str)
                and "[SYSTEM:OUTPUT-LIMIT]" in c):
            n += 1
            continue
        keep.append(m)
    if n:
        messages[:] = keep
    return n


def _resolve_max_tokens_ceiling(model: str) -> int:
    """The output ceiling a max_tokens recovery may escalate TO (once).

    An escalation cap, not a default: the goal is that a too-tight
    AGENT_MAX_TOKENS stops recurring without unbounded growth. Override via
    AGENT_MAX_TOKENS_CEILING. Cross-provider safe — all our providers accept
    well above this, and the Bedrock path clamps to its own limit anyway.
    """
    env = os.environ.get("AGENT_MAX_TOKENS_CEILING")
    if env and env.isdigit():
        return int(env)
    return 32_000


def _resolve_history_token_budget(context_window: int, model: str | None = None) -> int:
    """How many estimated tokens of conversation history to KEEP.

    THE MEASURED KEEP (v0.20.0): retention used to be count-based
    (max_messages=100 every turn) — token-blind. One tool-heavy coding
    cascade is 20-40 messages, so the working window covered ~3 turns while
    98% of a 1M-token context sat unused, and same-day content silently left
    the window. Retention now trims on a TOKEN budget instead.

    Default 150k, override via AGENT_HISTORY_TOKEN_BUDGET. Clamped to 70% of
    the model's context window (headroom for system prompt + tools + output)
    and to a floor of 8192 so pathological configs cannot starve the mind.
    THE MEASURED CEILING (harness/context_ceiling.py): with `model` and an
    Aedelsten row, the ceiling sits under the model's price step, or at a
    share of its real window.
    """
    return _context_ceiling.budget(context_window, model)[0]


def _format_context_warning(pct: int, tier: str, tokens_used: int, window: int) -> str:
    if tier == WARN_TIER_ATTENTION:
        return (
            f"📚 *Context window is at **{pct}%** "
            f"({tokens_used:,} / {window:,} tokens). "
            f"Still plenty sharp — but a quick `/compact` or `/new` would keep "
            f"future turns fast and cheap.*"
        )
    return (
        f"🔥 *Context window is at **{pct}%** "
        f"({tokens_used:,} / {window:,} tokens) — nearing the cliff where "
        f"responses risk truncation. Consider `/compact` or `/new` before the "
        f"next exchange.*"
    )


def _serialize_content(content):
    """Convert SDK ContentBlock objects to plain dicts for reliable serialization."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        serialized = []
        for block in content:
            if hasattr(block, "model_dump"):
                d = block.model_dump(exclude_none=True)
                # Belt to the emitter's braces: an empty reply must never be
                # PERSISTED as an empty text block either (see
                # _strip_empty_text_blocks).
                if isinstance(d, dict) and d.get("type") == "text" \
                        and not str(d.get("text") or "").strip():
                    continue
                serialized.append(d)
            elif isinstance(block, dict):
                if block.get("type") == "text" \
                        and not str(block.get("text") or "").strip():
                    continue
                serialized.append(block)
            else:
                text = str(block)
                if text.strip():
                    serialized.append({"type": "text", "text": text})
        return serialized
    if hasattr(content, "model_dump"):
        return content.model_dump(exclude_none=True)
    return str(content)


def _build_cached_tools() -> list[dict]:
    """Attach cache_control to the last tool so the tools prefix gets cached.

    Cache breakpoints themselves are free — they only affect what gets
    hashed into a cache entry. Placing one on the last tool means the
    entire `tools` array forms its own cache prefix, which survives
    unchanged across every call (tools never change at runtime).
    """
    # Stateless / no-palace mode: filter palace tools out entirely so the agent
    # isn't offered memory it's been told to forget.
    from .tools import visible_tool_definitions
    defs = visible_tool_definitions()
    if not defs:
        return []
    cached = [dict(t) for t in defs]
    cached[-1] = {**cached[-1], "cache_control": {"type": "ephemeral"}}
    return cached


# THE FADING SIGHT: an image block living in the live thread is re-sent to the
# API on EVERY call for the life of the conversation — a looked-at screenshot
# costs its bytes (or its flat 800-token estimate) on every turn, long after it
# is relevant. Beyond a small recent window, replace the payload with a short
# text placeholder naming the attachment. The journal keeps the full record;
# only the live thread is disciplined. Complements compaction (which strips only
# top-level images and misses the tool-result-nested shape these tools produce).
_IMAGE_LIVE_WINDOW = 4  # messages whose images stay live (~the last turn or two)
_IMAGE_BLOCK_TYPES = ("image", "image_url", "input_image")


def _image_age_placeholder(block: dict) -> dict:
    """The honest text that replaces an aged-out image payload."""
    src = block.get("source") or block.get("image_url") or {}
    if isinstance(src, str):
        media = "image"
    else:
        media = src.get("media_type") or src.get("type") or "image"
    return {
        "type": "text",
        "text": (
            f"[{media} seen earlier in this conversation — no longer re-sent to "
            f"save context; the full record is retained in the journal]"
        ),
    }


def _is_human_message(msg) -> bool:
    """A user message that is not purely tool_result blocks (i.e. a real turn)."""
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return True
    if not isinstance(content, list):
        return False
    return any(not (isinstance(b, dict) and b.get("type") == "tool_result") for b in content)


def _current_turn_start(messages: list) -> int:
    """Index of the human message that opened the current turn (0 if none)."""
    for idx in range(len(messages) - 1, -1, -1):
        if _is_human_message(messages[idx]):
            return idx
    return 0


def _age_out_stale_images(messages: list, keep_recent: int = _IMAGE_LIVE_WINDOW) -> int:
    """Age out image payloads older than the last ``keep_recent`` messages.

    Walks the message list and, for every message beyond the recent window,
    replaces each image block — at the top level of a content list AND nested
    inside a ``tool_result`` (where the look/generate tools put them) — with a
    short text placeholder. Images in the most recent ``keep_recent`` messages
    are left intact, so the mind can still see what it just looked at.

    Idempotent (a replaced block is text and is skipped next time), cheap, and
    never raises. Mutates ``messages`` in place. Returns the number of image
    payloads aged out.
    """
    if not messages:
        return 0
    aged = 0
    # The window is counted in MESSAGES, but one agentic turn adds two per
    # tool round (tool_use + tool_result). Counted alone, an image the human
    # attached THIS turn aged out after two tool calls -- mid-turn, while the
    # mind was still working on it (2026-10-01: a field report's two Edge
    # screenshots vanished on the 4th API call of the turn that was about them). So the
    # cutoff never reaches past the start of the CURRENT human turn.
    cutoff = min(max(0, len(messages) - keep_recent), _current_turn_start(messages))
    for idx in range(cutoff):
        msg = messages[idx]
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for j, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            if block.get("type") in _IMAGE_BLOCK_TYPES:
                content[j] = _image_age_placeholder(block)
                aged += 1
            elif block.get("type") == "tool_result":
                inner = block.get("content")
                if isinstance(inner, list):
                    for k, ib in enumerate(inner):
                        if isinstance(ib, dict) and ib.get("type") in _IMAGE_BLOCK_TYPES:
                            inner[k] = _image_age_placeholder(ib)
                            aged += 1
    return aged


def _attach_trailing_cache_control(messages: list) -> list:
    """Return a shallow copy of `messages` with cache_control on the last block.

    The stored `messages` list is left untouched — we only attach cache_control
    to the version sent to the API. This way the persistent conversation
    history in self.conversations never contains cache_control markers
    (which would complicate serialization / history display).

    If the last message's content is:
      - a list of blocks: add cache_control to the last block (most common).
      - a plain string: wrap it in a text block with cache_control.
      - empty/malformed: return messages unchanged.
    """
    if not messages:
        return messages

    out = list(messages)
    last = out[-1]
    content = last.get("content")

    if isinstance(content, list) and content:
        new_content = list(content[:-1]) + [
            {**content[-1], "cache_control": {"type": "ephemeral"}}
        ]
        out[-1] = {**last, "content": new_content}
    elif isinstance(content, str):
        out[-1] = {
            **last,
            "content": [
                {
                    "type": "text",
                    "text": content,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
        }
    return out


def _dump_prompt_to_file(memory: "MemoryManager", tools: list, debug_dir: str = "debug"):
    """Serialize the system prompt (blocks) and tools to JSON for inspection.

    Stored in {debug_dir}/prompts/ with ISO timestamp. Useful for:
      - Verifying the exact system prompt sent to the API
      - Debugging cache behavior (confirm stable block size)
      - Tracking changes over time
    """
    try:
        # Honour an explicit debug dir (the native body points this at its
        # writable data dir; otherwise place it beside memory_dir when not "memory",
        # so tests with a temp memory_dir never pollute the repo CWD).
        _env_dbg = os.environ.get("AEDELGARD_DEBUG_DIR")
        if _env_dbg:
            debug_path = Path(_env_dbg)
        elif debug_dir == "debug" and getattr(memory, "memory_dir", None) and str(memory.memory_dir) != "memory":
            debug_path = Path(memory.memory_dir).parent / "debug"
        else:
            debug_path = Path(debug_dir)
        prompts_path = debug_path / "prompts"
        prompts_path.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.utcnow().isoformat()
        filename = f"prompt_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"

        system_blocks = memory.build_system_blocks()
        dump = {
            "timestamp": timestamp,
            "system_blocks": system_blocks,
            "tools_count": len(tools),
            "tools": tools,
        }

        filepath = prompts_path / filename
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(dump, f, indent=2)

        log.info(f"Prompt snapshot saved to {filepath}")
    except Exception as e:
        log.warning(f"Could not dump prompt to file: {e}")


# A progress pipe can be one of two very different things, and only one of
# them can reach a human:
#   * a SURFACE pipe — the Tower's SSE stream, the Edge relay, a chat bridge —
#     whose events are DRAWN where a person can see them, including approval
#     cards;
#   * a WATCHDOG pipe — the scheduler's silent turns pass `_beat`, whose whole
#     body is `clock["t"] = time.monotonic()`. It exists so `_agent_deadline`
#     can tell "still working" from "stalled". It draws nothing and reaches
#     nobody.
# `ask_human` treated `progress is not None` as "a surface exists", so a silent
# turn was routed to a card gate no one could see and waited out its whole
# timeout — the turn's budget then died mid-wait and the mind never learned the
# outcome (I-015, the 14:00 ambient tick of 2026-11-03, killed at start+1800s
# with no resolution line, 595s before the card's own deadline). A watchdog pipe
# now declares itself, so the gate can see the truth.
PROGRESS_SURFACE_ATTR = "aedelgard_human_surface"
# A watchdog-pipe approval must never outlive the turn budget: cap its wait.
_WATCHDOG_APPROVAL_TIMEOUT_SECONDS = 600.0


def progress_is_surface(progress) -> bool:
    """True only when a progress pipe can actually show a card to a person.

    A callable with no marker is assumed to be a surface — that is the
    pre-existing behaviour for every interactive caller (the Tower builds a
    fresh closure per turn), so nothing that works today changes. The scheduler
    marks its watchdog pipes explicitly via :func:`watchdog_progress`.
    """
    if progress is None:
        return False
    return bool(getattr(progress, PROGRESS_SURFACE_ATTR, True))


def watchdog_progress(cb):
    """Mark `cb` as an ACTIVITY WATCHDOG — a pipe that reaches no human.

    Used by the scheduler's silent turns, whose `_beat` exists only to feed
    `_agent_deadline`. A watchdog pipe still receives every progress event
    (so the watchdog keeps working); it just can no longer be mistaken for a
    surface that a person might answer an approval card from.
    """
    try:
        setattr(cb, PROGRESS_SURFACE_ATTR, False)
    except Exception:
        pass  # not attribute-settable (builtin/partial): treat as a surface
    return cb


def _tool_input_preview(tool_input, max_field: int = 240) -> str:
    try:
        if isinstance(tool_input, dict):
            slim = {k: (v[:max_field] + "…" if isinstance(v, str) and len(v) > max_field else (json.dumps(v)[:max_field] + "…" if isinstance(v, (list, dict)) and len(json.dumps(v)) > max_field else v)) for k, v in tool_input.items()}
            return json.dumps(slim)
        return json.dumps(tool_input)[:300]
    except Exception:
        return str(tool_input)[:300]


async def _emit_progress(progress, **event):
    """Push a live cascade event to an optional progress callback (v0.8.0 THE
    OPEN MIND). Events are born BETWEEN provider calls — tool_start, tool_done,
    interim text — so this works identically on every brain (Anthropic direct,
    the Aedelgard relay, Gemini). The pipe may take the dict positionally or its
    fields as keywords (progress_pipe.deliver). Never raises."""
    if progress is None:
        return
    try:
        res = progress_pipe.deliver(progress, event)
        if inspect.isawaitable(res):
            await res
    except Exception:
        log.debug("progress emit failed", exc_info=True)



async def ask_without_pipe(agent, text, tier) -> bool:
    """Ask for approval when there is no progress pipe: the hub FIRST when a
    connected channel can ask, else the console approval callback, else denied.
    Fail-closed: only an explicit allow returns True."""
    hub = getattr(agent, "channels", None)
    from .channels import ChannelHub
    if isinstance(hub, ChannelHub) and hub.can_ask():
        try:
            return bool(await hub.request_approval(text, tier))
        except Exception as e:
            log.warning(f"Channel approval failed: {e}")
            return False
    if getattr(agent, "approval_callback", None):
        return bool(await agent.approval_callback(text, tier))
    return False


async def ask_human(agent, command, tier, progress, *, reason: str | None = None, source: str | None = None) -> str:
    """ONE ASKING (SPEC_convoy5 A1.7): the mind asks one way, everywhere.

    Returns ``"allowed" | "denied" | "timed_out" | "failed" | "no_surface" |
    "background_refused"``; ``source`` names the turn/routine. A SILENT
    background rhythm (the Steward, the Dreamer) is non-interactive: it is
    refused at once with no card on any surface (harness.background_turns).

    When a progress pipe that can reach a PERSON (or the agent's hub) can ask,
    the single gate is ``ui_approval.ask_everywhere`` — the same gate the Tower,
    the Edge widget and every chat channel read, whatever started the turn.
    ``emit`` forwards the card events to ``progress`` via :func:`_emit_progress`.

    A WATCHDOG pipe (see :func:`watchdog_progress`) is not a surface: it feeds
    ``_agent_deadline`` and reaches nobody. With no hub that can ask, nothing
    could show the card, so the gate fail-closes IMMEDIATELY with 'no_surface'
    rather than leaving the mind to read a timeout as a refusal (I-015).
    Otherwise the console path: :func:`ask_without_pipe` → 'allowed' /
    'denied', and 'no_surface' with neither a capable hub nor a callback.
    Fail-closed: only an explicit allow is 'allowed'.
    """
    from .channels import ChannelHub
    from . import ui_approval
    if is_background_channel(source):
        log.info(f"⛔ Background turn ({source}) is non-interactive — no approval card for this {tier}-tier command: {command[:120]}")
        return "background_refused"
    hub = getattr(agent, "channels", None)
    capable_hub = hub if isinstance(hub, ChannelHub) else None
    can_ask = False
    if capable_hub is not None:
        try:
            can_ask = bool(capable_hub.can_ask())
        except Exception as e:
            log.warning(f"Channel approval lookup failed: {e}")
    # A surface is a pipe a PERSON can see a card on, or a hub that can ask.
    has_surface = progress_is_surface(progress)
    if has_surface or can_ask:
        emit = None
        _ask_kwargs = {}
        if has_surface:
            emit = lambda **ev: _emit_progress(progress, **ev)
        elif can_ask:
            # A watchdog pipe reaches no person: forward ONLY the gate's
            # keepalive ticks so `_agent_deadline` keeps seeing life, never
            # a card event. Cap the wait below the turn budget.
            async def emit(**ev):
                if ev.get("type") == "approval_tick" and progress is not None:
                    await _emit_progress(progress, **ev)
            _ask_kwargs["timeout_seconds"] = min(
                ui_approval.timeout_minutes() * 60.0,
                _WATCHDOG_APPROVAL_TIMEOUT_SECONDS)
        # ask_everywhere is request_approval_outcome plus the hub's channels.
        _card = {k: v for k, v in (("reason", reason), ("source", ui_approval.format_origin(source))) if v}
        return await ui_approval.ask_everywhere(
            command, tier, emit, capable_hub, card=_card or None, **_ask_kwargs)
    if not can_ask and progress is not None:
        # A watchdog pipe with no asking hub: nothing can show this card.
        log.info(
            f"🔴 Approval not asked — no surface can show the card "
            f"(watchdog pipe only, no asking hub); failing closed: "
            f"{command[:120]}")
        return "no_surface"
    if getattr(agent, "approval_callback", None):
        return "allowed" if await ask_without_pipe(agent, command, tier) else "denied"
    return "no_surface"


def _is_request_too_large_error(exc: Exception) -> bool:
    """Detect HTTP 413 / request_too_large errors from Anthropic or relays, and
    the context-window refusals of OpenAI (context_length_exceeded, a 400) and
    Gemini ("input token count ... exceeds the maximum number of tokens")."""
    s = str(exc).lower()
    return ("request_too_large" in s or "413" in s or "request exceeds the maximum size" in s
            or "context_length_exceeded" in s or "maximum context length" in s
            or "prompt is too long" in s
            or ("input token count" in s and "exceeds the maximum" in s))


def halt_grace_s() -> float:
    """How long a halted turn may take to reach a seam before it is forced."""
    try:
        return max(0.0, float(os.environ.get("AEDELGARD_HALT_GRACE_S", "15")))
    except ValueError:
        return 15.0


def _rollback_uncommitted_turn(fn):
    """Run one turn transactionally.

    Snapshot the channel's in-memory history before the user message is
    appended; if the turn exits through ANY unhandled exception (including
    ``asyncio.CancelledError``) before a reply is committed, restore that
    snapshot. The disk journal is append-only and keeps the inbound user
    message; a ``[turn rolled back]`` event (meta.turn) tells the journal
    replay to drop it too, so the next boot remembers what this one does.
    """
    async def wrapper(self, user_message, channel_id="default", progress=None,
                      turn_id=None, origin="user"):
        messages = self._get_messages(channel_id)
        _pre_turn_messages = list(messages)
        turn_id = turn_id or uuid.uuid4().hex
        try:
            return await fn(self, user_message, channel_id, progress, turn_id,
                            origin=origin)
        except BaseException:
            messages[:] = _pre_turn_messages
            try:
                self.journal.append("event", "[turn rolled back]",
                                    channel=channel_id, meta={"turn": turn_id})
            except Exception:
                log.debug("journal append (rollback) failed", exc_info=True)
            raise
    wrapper.__wrapped__ = fn
    return wrapper

class MindAgent:
    """Stateful conversational agent backed by a swappable LLM brain with tool use."""

    # ONE list of per-channel dicts that belong to a single conversation thread
    # and must die whenever a fresh thread starts. Kept as one list because
    # separate pop-lists drifted: /new kept a stale frozen system prompt (old
    # clock, old daily log) and _last_warn_tier survived every reset. Add new
    # per-thread state here. Deliberately NOT here: _turn_plans (keyed by turn
    # id, not by thread), _thinking_modes and _summarized_display (keyed by
    # user/model, not by thread).
    _THREAD_SCOPED_STATE = (
        "_frozen_system",
        "_post_recovery_archive_tag",
        "_fallback_archive_stage",
        "_fallback_archived",
        "_output_ceiling_streak",
        "_last_warn_tier",
    )

    def _reset_channel_state(self, channel_id: str) -> None:
        """Drop this channel's per-thread state; other channels untouched."""
        for name in self._THREAD_SCOPED_STATE:
            d = getattr(self, name, None)
            if isinstance(d, dict):
                d.pop(channel_id, None)

    def __init__(
        self,
        api_key: str = None,
        model: str = None,
        max_tokens: int = None,
        config_dir: str = "config",
        memory_dir: str = "memory",
        working_dir: str = None,
        approval_callback=None,
        debug_dir: str = "debug",
    ):
        # The provider seam: separate the mind from the brain power.
        # Defaults to Anthropic (AGENT_PROVIDER=anthropic) — byte-identical
        # to the original direct client, so caching/cost are unchanged. Any
        # other AGENT_PROVIDER selects a different brain; the Anthropic key is
        # only consulted for the Anthropic path (other providers self-read
        # their own credentials from env in their __init__).
        self.provider = make_provider(
            anthropic_client=None,
            api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"),
        )
        # THE EMBEDDED-FIRST DOCTRINE, at boot (2026-08-29): an explicit
        # `model=` or AGENT_MODEL always wins (unchanged precedence). Absent
        # both, ask Aedelsten for the live default when this body's scope is
        # Anthropic (the embedded/broker path, or a direct Anthropic key —
        # the common case); non-Anthropic providers keep their own dedicated
        # model resolution (OPENAI_MODEL, GEMINI_MODEL, MELIOUS_MODEL, ...)
        # in their own __init__, so this literal never actually reaches the
        # wire for them — it only seeds the initial context-window guess
        # until the first model switch corrects it from the live catalogue.
        # 2026-10-08: a non-Claude brain with its own default uses it (setup writes BERGET_MODEL etc., not AGENT_MODEL).
        self.model = _initial_model(model, os.environ.get("AGENT_MODEL"), self.provider)
        try:
            _env_max_tokens = int(os.environ.get("AGENT_MAX_TOKENS", "8192"))
        except ValueError:
            _env_max_tokens = 8192
        self.max_tokens = max_tokens or _env_max_tokens
        # THE MIRROR: extended thinking, streamed to the glass as an
        # undercurrent. 0 disables. Budget is clamped to the provider floor
        # (1024) and to max_tokens-1024 so the answer always has room.
        try:
            _mb = int(os.environ.get("AGENT_THINKING_BUDGET", "2048"))
        except ValueError:
            _mb = 2048
        self.thinking_budget = 0 if _mb <= 0 else max(
            1024, min(_mb, self.max_tokens - 1024))
        # THE ADAPTIVE MIRROR: thinking dialect learned per model. Newer
        # brains (Opus 4.8+) reject {"type":"enabled"} and demand
        # {"type":"adaptive"}; some reject thinking entirely. We never
        # hardcode model tables — the API corrects us once, we remember.
        # Pre-seeded with models confirmed to reject thinking entirely, so the
        # body skips the one wasted API call per restart for known brains.
        # Sonnet 4.x and 5 series do not expose extended thinking — only Opus
        # 4.x+ does. The adaptive mirror handles anything not listed here.
        _NO_THINKING = {
            "claude-sonnet-5", "claude-sonnet-4-5", "claude-sonnet-4",
            "claude-haiku-4-5", "claude-haiku-4", "claude-haiku-3-5",
        }
        self._thinking_modes: dict = {m: None for m in _NO_THINKING}
        # THE SUMMARIZED DISPLAY: ask the API to RETURN the reasoning text.
        # Without it, thinking blocks arrive with EMPTY text on the current
        # Claude family, so the thinking-bubble UI has nothing to show.
        # Per-model, learned OFF on a 400 in case an older model rejects it.
        self._summarized_display: dict = {}
        self.memory = MemoryManager(config_dir=config_dir, memory_dir=memory_dir)
        # THE WARDEN'S FLOOR (2026-10-13): a dedicated scratch folder whose
        # contents delete at green tier — never the folder itself.
        try:
            from harness import pathguard, safety as _safety
            if not pathguard.is_mockish_dir(self.memory.memory_dir):
                _scratch = Path(str(self.memory.memory_dir)).parent / "scratch"
                _scratch.mkdir(parents=True, exist_ok=True)
                _safety.register_scratch_root(_scratch)
        except Exception:
            pass
        self.journal = ConversationJournal(self.memory.memory_dir)
        self.cascade = CascadeLedger(self.memory.memory_dir)
        self.recall = RecallLedger(self.memory.memory_dir)
        # THE UNBROKEN THREAD: recall federates over the verbatim journal.
        try:
            from . import palace as _palace
            _palace.register_journal(self.journal)
        except Exception:
            pass
        self.working_dir = working_dir or os.getcwd()
        # THE REINS: turns that may be halted, and turns asked to halt.
        # Mutated from the Tower's Flask thread, read on the event loop —
        # plain-set add/discard is atomic under the GIL.
        self._running_turns: set[str] = set()
        # docs/SPEC_turn_exclusion.md: turn_id -> channel_id for the life of the
        # turn, so the drone bell can wait for ANY live turn to end.
        self._running_channels: dict[str, str] = {}
        self._halted_turns: set[str] = set()
        # THE WAYMARKS (v0.21.20): per-turn visible checklists, keyed by
        # turn_id. Ephemeral by design — popped in respond()'s finally.
        self._turn_plans: dict[str, list] = {}
        self.conversations: dict[str, list] = {}
        # THE ROLLOVER: channel -> wall-clock end of the last turn. Used to
        # measure how long the prompt cache has been cold before a new message.
        self._last_turn_end: dict = {}
        # THE UNBROKEN THREAD: replay the journal into conversations so
        # history survives a restart (see _replay_journal).
        self._replay_journal()
        self.approval_callback = approval_callback
        self.last_usage: dict = {}  # Populated after each API call; used by /status
        self.last_media: dict = {}  # channel_id -> [media records] for this turn
        # THE TRUE LEDGER (v0.21.12): running totals of EVERY API call this
        # waking — mid-cascade calls and self-initiated turns included. The
        # Helm's cache panel reads these instead of sampling; the browser no
        # longer guesses at what the agent already knows precisely.
        self.usage_totals: dict = {"input": 0, "cache_read": 0, "cache_write": 0,
                                   "output": 0, "calls": 0, "hit_calls": 0}

        # Context-window tracking (discovery runs once per process; every
        # source is optional, a body with no cloud key still boots instantly).
        _run_model_discovery(os.environ.get("ANTHROPIC_API_KEY", ""))
        # THE VALUE REGISTRY (2026-09-30): seed the Veil with the exact secret
        # VALUES this process holds, so a secret echoed with no shape and no
        # NAME= context — a bare token inside code, a default argument — is
        # still veiled. Source is the process environment itself (which already
        # carries .env) plus the unsealed keyring. Process memory only; never
        # written, never emitted. Fail-safe: any error leaves it empty, which is
        # byte-identical to the pattern-only behaviour.
        try:
            from .redact import set_registry, collect_environ_secrets
            _ring_vals = []
            try:
                _rk = Path(self.memory.config_dir).parent
                _dotenv = self.memory.config_dir / ".env"
                if _dotenv.exists():
                    from harness import keyring as _kr
                    _aedk = os.environ.get("AEDELGARD_AEDK", "")
                    if _aedk:
                        for _slot, _rec in (_kr.load(_dotenv, _aedk) or {}).items():
                            _v = (_rec or {}).get("key") if isinstance(_rec, dict) else _rec
                            if isinstance(_v, str):
                                _ring_vals.append(_v)
            except Exception:
                pass
            _n = set_registry(collect_environ_secrets(os.environ) + _ring_vals)
            log.info("veil: value registry seeded with %d secret value(s)", _n)
        except Exception as _rg_err:
            log.debug("veil: registry seed skipped: %s", _rg_err)

        self.context_window = _resolve_context_window(self.model, self.provider.name)
        # THE MEASURED KEEP: token-budget retention (see _trim_history).
        self.history_token_budget = _resolve_history_token_budget(self.context_window, self.model)
        try:
            self.history_max_messages = int(
                os.environ.get("AGENT_HISTORY_MAX_MESSAGES", "1000"))
        except ValueError:
            self.history_max_messages = 1000

        # THE FROZEN PREFIX (2026-09-29). The system prompt is the FIRST part
        # of the checked prefix: rebuilding it every turn (a live clock + a
        # growing daily log) invalidates EVERY thinking block in the
        # conversation (Anthropic preserved-thinking, 2026-10-01) AND re-writes
        # the prompt cache every turn. When enabled, the system is built ONCE
        # per session and reused byte-identically, so the prefix is append-only.
        # A TTL bounds staleness (the volatile tail — clock, daily log, wake-up —
        # is refreshed when it expires). Default OFF: the live path is unchanged.
        self.frozen_prefix = os.environ.get("AEDELGARD_FROZEN_PREFIX", "1") == "1"
        try:
            self._frozen_prefix_ttl = float(
                os.environ.get("AEDELGARD_FROZEN_PREFIX_TTL_S", "21600"))
        except ValueError:
            self._frozen_prefix_ttl = 21600.0
        self._frozen_system: dict = {}  # channel -> (built_at_monotonic, blocks)
        self.context_warning_callback = None  # async (channel_id, message) -> None
        self._last_warn_tier: dict[str, str] = {}  # channel_id -> "attention"|"urgent"

        # Output-ceiling streak tracking. Two consecutive responses within
        # 100 tokens of max_tokens usually precede a max_tokens cascade —
        # catch that before the cascade starts.
        self._output_ceiling_streak: dict[str, int] = {}  # channel_id -> count

        # Post-recovery advisory. When _trim_history / _hard_reset drop
        # content during max_tokens recovery, set an advisory per channel
        # so the model knows to use palace_search if the user references
        # earlier exchange. Cleared when the channel is fully reset.
        self._post_recovery_archive_tag: dict[str, str] = {}  # channel_id -> archive tag

        # THE ONCE-ARCHIVE STAGE (I-017). The fallback prepare step runs per
        # rung attempt of EVERY API call, so it must be PURE: it stages the
        # slice it would drop and the archive is committed only when a call
        # actually lands (`_flush_fallback_archive`). Before this, a
        # conversation at its ceiling re-queued the SAME prefix on every call
        # — 44 byte-identical directories in one afternoon, 13,328 excess
        # duplicate drawers. `_fallback_archived` remembers which prefix
        # identities this channel has already committed, so a re-staged
        # prefix is not archived twice.
        self._fallback_archive_stage: dict[str, tuple] = {}  # channel_id -> (identity, slice)
        self._fallback_archived: dict[str, set] = {}  # channel_id -> {identity}

        # Precompute tools-with-cache once. The list is rebuilt when an
        # extension reloads or the drone's state changes, so this object can
        # be reused across API calls until then.
        self.tools = _build_cached_tools()

        # Log stable block metadata on startup
        stable_text = self.memory.build_stable_text()
        stable_chars = len(stable_text)
        stable_tokens_est = stable_chars // 4  # rough estimate: 4 chars per token
        log.info(
            f"Stable block loaded: {stable_chars} chars (~{stable_tokens_est} tokens). "
            f"Model {self.model} cache minimum: "
            f"{'4096' if 'opus' in self.model or 'haiku' in self.model else '2048'} tokens."
        )

        # Dump the complete prompt (system blocks + tools) to JSON for inspection
        _dump_prompt_to_file(self.memory, self.tools, debug_dir=debug_dir)

    def _adjudicate_step(self, step, tier):
        """Recipe-step hook for the SecurityAdjudicator (never raises)."""
        try:
            return adjudicator.preflight(
                step, tier, data_root=Path(self.memory.memory_dir).parent)
        except Exception:
            return None

    def _current_tools(self):
        try:
            from . import drone_service
            drone_gen = drone_service.generation()
        except Exception:
            drone_gen = None
        gen = (ext_runtime.generation(), drone_gen)
        if getattr(self, '_tools_gen', None) != gen:
            self.tools = _build_cached_tools()
            self._tools_gen = gen
        return self.tools

    def _get_messages(self, channel_id: str) -> list:
        if channel_id not in self.conversations:
            self.conversations[channel_id] = []
        return self.conversations[channel_id]

    def _stamp_turn_end(self, channel_id: str) -> None:
        """Record the wall-clock end of a turn for this channel. Tolerates an
        agent built without __init__ (tests construct one via __new__)."""
        try:
            if not hasattr(self, "_last_turn_end") or not isinstance(
                    getattr(self, "_last_turn_end", None), dict):
                self._last_turn_end = {}
            self._last_turn_end[channel_id] = time.time()
        except Exception:
            pass

    def _maybe_rollover(self, channel_id: str) -> dict | None:
        """THE ROLLOVER: when a message arrives after the prompt cache has gone
        cold AND the live thread is large, archive the thread and replace it IN
        PLACE with a small carry. Never raises — a rollover must never break a
        turn."""
        try:
            from . import rollover
            if not rollover.enabled():
                return None
            msgs = self.conversations.get(channel_id)
            if not msgs:
                return None
            stamps = getattr(self, "_last_turn_end", None)
            # Unknown idle (no stamp yet, e.g. post-restart replay) is None, not
            # a reason to skip: an oversized thread must still hit MAX_TOKENS.
            idle_s = (time.time() - stamps[channel_id]) if (
                isinstance(stamps, dict) and channel_id in stamps) else None
            tokens_before = sum(_estimate_msg_tokens(m) for m in msgs)
            # THE MEASURED CEILING: "cold" follows the provider's cache TTL, and
            # the per-model ceiling trim (deep cut) bounds a warm thread unless
            # AEDELGARD_ROLLOVER_MAX_TOKENS asks for the old hard cap.
            _p = getattr(getattr(self, "provider", None), "active_provider_name", None)
            _p = _p if isinstance(_p, str) else getattr(getattr(self, "provider", None), "name", None)
            if not rollover.should_roll(
                    tokens_before, idle_s,
                    idle_threshold=_context_ceiling.cache_idle_s(_p, rollover.IDLE_S),
                    max_tokens=rollover.MAX_TOKENS if os.environ.get(
                        "AEDELGARD_ROLLOVER_MAX_TOKENS") else 0):
                return None
            carry = rollover.build_carry(msgs)
            if not carry:
                return None
            # THE REFERENCE: carried history goes through dehydrate so inline
            # media becomes references. Failure keeps the original content.
            try:
                from . import media as _media
                _carry = []
                for _m in carry:
                    if isinstance(_m, dict):
                        _c, _ = _media.dehydrate(
                            self.memory.memory_dir, _m.get("content"), "rollover")
                        _m = {**_m, "content": _c}
                    _carry.append(_m)
                carry = _carry
            except Exception:
                pass
            old = list(msgs)
            messages_before = len(msgs)
            msgs[:] = carry
            tokens_after = sum(_estimate_msg_tokens(m) for m in carry)
            self._reset_channel_state(channel_id)
            info = {
                "channel": channel_id,
                "idle_s": idle_s,
                "tokens_before": tokens_before,
                "tokens_after": tokens_after,
                "messages_before": messages_before,
                "carried_exchanges": len(carry) // 2,
            }
            try:
                self.journal.append(
                    "event", "[rollover] " + json.dumps(info),
                    channel=channel_id, meta={"carry": carry, **info})
            except Exception:
                log.debug("journal append (rollover) failed", exc_info=True)
            rollover.archive_async(channel_id, old)
            rollover.daily_note(
                self.memory.memory_dir,
                f"rollover on {channel_id}: {info['carried_exchanges']} exchange(s) "
                f"carried, ~{tokens_before} → ~{tokens_after} tokens")
            return info
        except Exception:
            log.warning("rollover failed (non-fatal)", exc_info=True)
            return None

    def _replay_journal(self):
        """THE UNBROKEN THREAD: replay the journal into conversations so
        history survives a restart. Roles/channels round-trip verbatim;
        system rows are skipped (not API-sendable). Event rows are honoured
        per channel: '[conversation cleared]' empties that channel's list and
        a '[rollover]' event reseeds it from meta['carry']. Best-effort — a
        corrupt day file must never block startup.

        Cross-day fix (v0.21.29): journal filenames are UTC-dated
        (datetime.now(timezone.utc)), but the previous code read only
        date.today() — local date. On cold boot in CET the morning,
        yesterday's late-evening conversations live in a UTC file from
        yesterday. We now read: yesterday UTC + today UTC (both), so
        history is never lost on an overnight restart.
        """
        try:
            import datetime as _dt_mod, json as _json_mod
            _now_utc = _dt_mod.datetime.now(_dt_mod.timezone.utc).date()
            _yesterday_utc = (_now_utc - _dt_mod.timedelta(days=1)).isoformat()
            _today_utc = _now_utc.isoformat()
            _by_turn = {}  # (channel, turn) -> the rows replayed for that turn
            for _day in (_yesterday_utc, _today_utc):
                for _item in self.journal.read_day(_day):
                    _role = _item.get("role")
                    _ch   = _item.get("channel", "default")
                    if _role == "event":
                        _content = _item.get("content", "")
                        if _content == "[turn rolled back]":
                            # The live turn dropped its rows; so does replay.
                            _rows = _by_turn.pop((_ch, (_item.get("meta") or {}).get("turn")), [])
                            _msgs = self._get_messages(_ch)
                            _msgs[:] = [m for m in _msgs if not any(m is r for r in _rows)]
                        elif _content == "[conversation cleared]":
                            self.conversations[_ch] = []
                        elif isinstance(_content, str) and _content.startswith("[rollover]"):
                            _carry = (_item.get("meta") or {}).get("carry")
                            if isinstance(_carry, list):
                                self.conversations[_ch] = list(_carry)
                        continue
                    if _role not in ("user", "assistant"):
                        continue
                    _content = _item.get("content", "")
                    # Content stored as JSON string for multimodal — try to
                    # restore the list so the API receives the right shape.
                    if isinstance(_content, str) and _content.startswith("["):
                        try:
                            _content = _json_mod.loads(_content)
                        except Exception:
                            pass
                    # THE REFERENCE: old inline media becomes references so a
                    # replay never re-sends base64. Failure keeps the original.
                    try:
                        from . import media as _media
                        _content, _ = _media.dehydrate(
                            self.memory.memory_dir, _content, "replay")
                    except Exception:
                        pass
                    _msg = {"role": _role, "content": _content}
                    self._get_messages(_ch).append(_msg)
                    _turn = (_item.get("meta") or {}).get("turn")
                    if _turn:
                        _by_turn.setdefault((_ch, _turn), []).append(_msg)
            _counts = {k: len(v) for k, v in self.conversations.items()}
            if _counts:
                log.info("Journal replay: restored %s",
                         ", ".join(f"{ch}:{n}" for ch, n in _counts.items()))
        except Exception as _e:
            log.warning("Journal replay failed (non-fatal): %s", _e)

    def _trim_history(
        self,
        messages: list,
        max_messages: int | None = None,
        channel_id: str | None = None,
        archive_before_trim: bool = False,
    ):
        """Trim conversation history, preserving tool_use/tool_result pairs.

        THE MEASURED KEEP (v0.20.0): the routine per-turn call is now
        TOKEN-budget-driven, not count-driven. The old count cap
        (max_messages=100) was token-blind: one tool-heavy coding cascade is
        20-40 messages, so the working window covered ~3 turns while 98% of a
        1M-token context sat unused — same-day content silently left the
        window. Now we keep messages until their estimated tokens exceed
        `self.history_token_budget` (default 150k, AGENT_HISTORY_TOKEN_BUDGET,
        clamped to 70% of the context window), with
        `self.history_max_messages` (default 1000) as a memory-bound ceiling.

        `max_messages` (explicit) preserves legacy COUNT mode — used by the
        max_tokens recovery cascade (50, then 20), which needs a decisive
        shrink regardless of token math.

        The Anthropic API requires every assistant tool_use block to have a
        matching user tool_result block. Naive slicing can orphan one half.
        We trim from the front, but if the new start lands inside a
        tool_use→tool_result pair, we walk forward to a safe boundary.

        archive_before_trim: when True (the routine per-turn call), the slice
        about to be dropped is first archived to the palace fire-and-forget,
        and a post-recovery advisory is set so a future turn knows to recall
        it via palace_search. This brings the routine path to parity with the
        /new and max_tokens recovery paths, which already archive before they
        drop. The max_tokens cascade passes False because it has *already*
        archived the whole conversation upstream (one archive per cascade).

        SAFETY: Never trims to fewer than 1 message.
        """
        if max_messages is not None:
            # Legacy count mode (recovery cascade): keep at most max_messages.
            if len(messages) <= max_messages:
                return
            cut = len(messages) - max_messages
        else:
            budget, hard_cap = getattr(self, "history_token_budget", 150_000), getattr(self, "history_max_messages", 1000)
            sizes = [_estimate_msg_tokens(m) for m in messages]
            from . import compaction as _compaction
            sizes, total = _compaction.maybe_auto_compact_for_trim(messages, sizes, sum(sizes), budget, _estimate_msg_tokens)
            if total <= budget and len(messages) <= hard_cap:
                return
            # THE MEASURED CEILING: cut DEEP, to the low-water mark, so the next
            # turns append to a stable cached prefix instead of trimming again.
            target = _context_ceiling.low_water(budget)
            cut, remaining = 0, total
            while cut < len(messages) - 1 and remaining > target:
                remaining -= sizes[cut]
                cut += 1
            # Enforce the hard message ceiling too.
            if len(messages) - cut > hard_cap:
                cut = len(messages) - hard_cap
            if cut <= 0:
                return
            log.info(
                f"Token-budget trim: history ~{total} est. tokens > ceiling "
                f"{budget}; cutting {cut} of {len(messages)} messages from the front "
                f"toward low-water {target}"
            )

        # Walk forward from the cut point to find a safe boundary.
        # A safe boundary is where we start with a plain user message
        # (not a tool_result).
        safe_cut = None
        scan = cut
        while scan < len(messages):
            msg = messages[scan]

            # Skip tool_result user messages — their tool_use was cut.
            if msg.get("role") == "user" and _contains_tool_result(msg):
                scan += 1
                continue

            # Skip assistant messages — API requires starting with user.
            if msg.get("role") == "assistant":
                scan += 1
                continue

            # Plain user message — safe to start here.
            safe_cut = scan
            break

        if safe_cut is not None and safe_cut < len(messages):
            if safe_cut > 0:
                dropped_slice = messages[:safe_cut]
                if archive_before_trim:
                    self._archive_trim_slice(dropped_slice, channel_id)
                del messages[:safe_cut]
                # Continuity bridge: a local (zero-API) summary of the dropped
                # slice, injected at the head so the mind carries context across
                # the cut. Only the ROUTINE token-mode trim bridges — the
                # max_tokens recovery cascade (count mode) must shrink
                # decisively and is deliberately left alone.
                if max_messages is None and _build_trim_bridge is not None:
                    bridge = _build_trim_bridge(dropped_slice)
                    if bridge:
                        messages[:] = _inject_trim_bridge(messages, bridge)
                log.info(f"Trimmed conversation to {len(messages)} messages (cut {safe_cut} from front), "
                         f"~{sum(_estimate_msg_tokens(m) for m in messages)} est. tokens after")
            return

        # --- FALLBACK: No safe cut found via scanning ---
        # This means the entire tail is tool_use/tool_result pairs with no
        # plain user messages in the trimmable range. Find the LAST plain
        # user message in the entire list and cut everything before it.
        # If there are none, keep only the last message.
        log.warning(
            f"_trim_history: no safe cut found via scan (len={len(messages)}), "
            "using fallback — searching for last plain user message"
        )

        for i in range(len(messages) - 1, -1, -1):
            msg = messages[i]
            if msg.get("role") == "user" and not _contains_tool_result(msg):
                dropped_slice = messages[:i]
                if archive_before_trim and i > 0:
                    self._archive_trim_slice(dropped_slice, channel_id)
                del messages[:i]
                if max_messages is None and _build_trim_bridge is not None:
                    bridge = _build_trim_bridge(dropped_slice)
                    if bridge:
                        messages[:] = _inject_trim_bridge(messages, bridge)
                log.info(f"Fallback trim: kept from last plain user msg, now {len(messages)} messages")
                return

        # Absolute last resort: no plain user messages at all.
        # Keep only the very last message.
        last = messages[-1]
        messages.clear()
        messages.append(last)
        log.warning(f"Fallback trim: no plain user messages found, kept only last message")

    def _prepare_fallback_history(self, provider, model, history, *, system, tools,
                                  max_tokens, channel_id):
        """Estimated pre-dispatch guard; never split a tool exchange to fit."""
        resolver = getattr(self, "capacity_resolver", None)
        capacity = (resolver(model, provider.name) if resolver else
                    _resolve_context_window(model, provider.name))
        fixed = _estimate_msg_tokens(system) + _estimate_msg_tokens(tools) + max_tokens
        hard_available = capacity - fixed - 1024
        available = min(_resolve_history_token_budget(capacity, model), hard_available)
        if available <= 0:
            raise ValueError("Destination context cannot accommodate fixed prompt and output allowance")
        from harness import inflight as _inflight
        sizes = [_estimate_msg_tokens(m) for m in history]
        # FIT ONCE PER RUNG (THE MEASURED CEILING): while the history up to the
        # last cut is unchanged, reuse it, so every call of the turn reads the same
        # cached prefix instead of a front that moves on each call.
        memo = self.__dict__.setdefault("_ladder_cuts", {})
        key = (channel_id, getattr(provider, "name", None), model)
        held = memo.get(key)
        if (held and held[0] < len(history) and sum(sizes[held[0]:]) <= hard_available
                and _context_ceiling.fingerprint(history[:held[0] + 1]) == held[1]):
            return history[held[0]:]
        total = sum(sizes)
        soft = available if total <= available else _context_ceiling.low_water(available)
        cut, prepared = _inflight.fit_fallback_history(
            history, sizes, soft, hard_available, _contains_tool_result
        )
        memo.pop(key, None)
        if cut:
            self._stage_fallback_archive(history[:cut], channel_id)
            if len(prepared) == len(history) - cut:
                memo[key] = (cut, _context_ceiling.fingerprint(history[:cut + 1]))
            log.info("Ladder fit (%s %s): ~%d -> ~%d est. tokens (ceiling %d, low-water %d), "
                     "cut %d message(s)", getattr(provider, "name", "?"), model, total,
                     sum(_estimate_msg_tokens(m) for m in prepared), available, soft, cut)
        return prepared

    def _record_fallback_capacity(self, provider, model):
        """Publish capacity only for the provider that actually answered."""
        resolver = getattr(self, "capacity_resolver", None)
        capacity = resolver(model, provider.name) if resolver else _resolve_context_window(model, provider.name)
        self.context_window = capacity
        self.history_token_budget = _resolve_history_token_budget(capacity, model)

    def _stage_fallback_archive(self, dropped: list, channel_id: str | None) -> None:
        """PURE: remember a slice to archive IF the forthcoming call lands.

        Called from `_prepare_fallback_history`, which runs per rung attempt of
        every API call — writing durable memory here is the I-017 wound. The
        write happens in `_flush_fallback_archive`, on success only.
        """
        if not dropped or channel_id is None:
            return
        try:
            identity = hashlib.sha256(
                json.dumps(dropped, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
        except Exception:
            identity = None
        self._fallback_archive_stage[channel_id] = (identity, list(dropped))

    def _flush_fallback_archive(self, channel_id: str | None) -> None:
        """Commit a staged slice once a call has LANDED. At most once per prefix.

        Idempotent on (channel, prefix identity): the same dropped prefix is
        never archived twice, however many API calls re-derive it.
        """
        if channel_id is None:
            return
        staged = self._fallback_archive_stage.pop(channel_id, None)
        if not staged:
            return
        identity, dropped = staged
        if identity is not None:
            seen = self._fallback_archived.setdefault(channel_id, set())
            if identity in seen:
                return
            # Bounded: a long-lived channel must not accumulate identities
            # forever. Prefixes at the ceiling are few and stable, so a cap
            # this high never loses a live one in practice.
            if len(seen) >= 256:
                seen.clear()
            seen.add(identity)
        self._archive_trim_slice(dropped, channel_id)

    def _on_fallback_success(self, provider, model, channel_id: str | None = None) -> None:
        """A rung answered: publish its capacity, then commit the staged archive."""
        self._record_fallback_capacity(provider, model)
        self._flush_fallback_archive(channel_id)

    def _archive_trim_slice(self, dropped: list, channel_id: str | None) -> None:
        """Archive the slice of messages about to be dropped by routine trim.

        The trim-path name for :meth:`_archive_dropped_slice`, which owns the
        automated-channel guard so every dropped-slice caller shares it.
        """
        self._archive_dropped_slice(channel_id, dropped)

    def _archive_dropped_slice(self, channel_id: str | None, dropped: list) -> None:
        """Archive a dropped message slice, unless the channel is automated.

        Mirrors the max_tokens recovery path: fire-and-forget palace archive
        of the dropped slice, plus a post-recovery advisory so a later turn
        knows the lost exchange is recallable via palace_search. Automated
        channels (drone/heartbeat/reflection/steward and their trim_/413/
        max_tokens_ wrappers) are skipped — no archive task, no receipt tag,
        since archive_conversation would refuse them anyway and a receipt
        pointing at a directory that is never written is a dangling promise.
        Never raises — archiving must not break trimming.
        """
        if not dropped:
            return
        tag = f"trim_{channel_id or 'default'}"
        try:
            from . import palace
            excluded = palace.is_excluded_archive_channel(tag)
        except Exception as e:
            log.warning(f"Routine trim: palace archive queue failed: {e}")
            palace, excluded = None, True
        if not excluded:
            try:
                snapshot = list(dropped)  # defensive copy before del
                batch_dir = palace.plan_archive_dir(tag)
                asyncio.create_task(palace.archive_conversation(
                    tag, snapshot, batch_dir=batch_dir, keep_readable=True))
                if channel_id is not None:
                    # Rich receipt: recovery by targeted read, not expedition.
                    self._post_recovery_archive_tag[channel_id] = \
                        _build_trim_receipt(tag=tag, batch_dir=batch_dir,
                                            count=len(snapshot))
                log.info(
                    f"Routine trim: queued palace archive of {len(snapshot)} "
                    f"dropped message(s) (channel={channel_id}, tag={tag})"
                )
            except Exception as e:
                log.warning(f"Routine trim: palace archive queue failed: {e}")
        # TRIM MARKER: write a visible event into the journal so the chat UI
        # can render a divider at the exact point context left the window.
        try:
            self.journal.append("event", "[context trimmed]",
                                channel=channel_id,
                                meta={"trim_count": len(dropped)})
        except Exception as e:
            log.warning(f"Routine trim: journal event failed: {e}")

    def _hard_reset(self, messages: list, user_message: str | list):
        """Nuclear option: clear conversation and start fresh with the user message.

        Used when max_tokens keeps hitting and normal trimming can't help.
        """
        messages.clear()
        messages.append({"role": "user", "content": user_message})
        log.warning("Hard reset: cleared entire conversation, re-seeded with original user message")

    async def _maybe_warn_context(self, response, channel_id: str):
        """Nudge the user toward /compact or /new when input context crosses
        90% or 95% of the model's context window. One nudge per tier crossing
        per channel; dropping below 90% clears the tracker so future crossings
        re-fire. Silent no-op if no callback is wired up.
        """
        if not self.context_warning_callback or self.context_window <= 0:
            return

        usage = getattr(response, "usage", None)
        if usage is None:
            return

        tokens = (
            getattr(usage, "input_tokens", 0) or 0
        ) + (
            getattr(usage, "cache_read_input_tokens", 0) or 0
        ) + (
            getattr(usage, "cache_creation_input_tokens", 0) or 0
        )
        if tokens <= 0:
            return

        pct = int(100 * tokens / self.context_window)

        if pct >= 95:
            new_tier = WARN_TIER_URGENT
        elif pct >= 90:
            new_tier = WARN_TIER_ATTENTION
        else:
            # Below threshold — reset so future crossings re-warn
            self._last_warn_tier.pop(channel_id, None)
            return

        last = self._last_warn_tier.get(channel_id)
        if last is not None and _TIER_RANK[new_tier] <= _TIER_RANK[last]:
            # Already warned at this tier (or a higher one) — stay quiet
            return

        self._last_warn_tier[channel_id] = new_tier
        msg = _format_context_warning(pct, new_tier, tokens, self.context_window)
        try:
            await self.context_warning_callback(channel_id, msg)
            log.info(f"Context warning fired ({new_tier}, {pct}%) for channel {channel_id}")
        except Exception as e:
            log.warning(f"Context warning callback failed: {e}")

    async def _maybe_warn_output_ceiling(self, response, channel_id: str):
        """Warn when output_tokens repeatedly comes within 100 of max_tokens.

        Two consecutive near-ceiling outputs is the usual precursor to the
        max_tokens recovery cascade (trim → trim → hard_reset). Firing the
        warning gives the user a chance to /compact or steer toward brevity
        BEFORE the cascade starts eating conversation history. Silent no-op
        if no callback is wired up.
        """
        if not self.context_warning_callback or self.max_tokens <= 0:
            return
        usage = getattr(response, "usage", None)
        if usage is None:
            return
        out = getattr(usage, "output_tokens", 0) or 0
        if out == 0:
            return

        near_ceiling = out >= (self.max_tokens - 100)
        streak = self._output_ceiling_streak.get(channel_id, 0)

        if not near_ceiling:
            # Any response comfortably below the ceiling resets the streak
            self._output_ceiling_streak.pop(channel_id, None)
            return

        streak += 1
        self._output_ceiling_streak[channel_id] = streak

        # Fire the nudge exactly once per streak, at 2.
        if streak == 2:
            msg = (
                f"⚠️ **Output-ceiling streak.** Two responses in a row hit near "
                f"the `max_tokens` ceiling ({out}/{self.max_tokens}). "
                f"A third near-ceiling response will start the recovery cascade "
                f"(trim → trim → hard reset), which archives to the palace but "
                f"breaks conversational flow. Consider `/compact` now, or steer "
                f"the agent toward more concise responses."
            )
            try:
                await self.context_warning_callback(channel_id, msg)
                log.info(f"Output-ceiling warning fired for channel {channel_id} (streak={streak}, out={out})")
            except Exception as e:
                log.warning(f"Output-ceiling warning callback failed: {e}")

    def _log_usage(self, response, channel_id=None, prefix_fp=None):
        """Log token usage fields so caching behavior is observable.

        Healthy output on a warm cache:
            cache_read >> input_tokens,  cache_write small or 0.
        Cold/miss:
            cache_read = 0, cache_write ≈ prefix size.

        ``prefix_fp`` (THE COLD-START FINGERPRINT, lever 6) is the 12-char hash
        of the cacheable prefix, letting a ledger row name *what* a cold write
        built. The caller computes it (it holds the system blocks); when not
        passed explicitly it falls back to the value stashed on ``self``.
        """
        record_response_status(self, response)
        usage = response.usage
        try:
            inp = usage.input_tokens
            cr = getattr(usage, 'cache_read_input_tokens', 0)
            cw = getattr(usage, 'cache_creation_input_tokens', 0)
            out = usage.output_tokens
            log.info(
                f"Tokens | input={inp} cache_read={cr} cache_write={cw} output={out}"
            )
            # THE LONG TIDE: expose which cache TTL the writes landed on.
            _creation = getattr(usage, "cache_creation", None)
            _h1 = getattr(_creation, "ephemeral_1h_input_tokens", None)
            if _h1 is not None:
                log.info(
                    f"Cache TTL | write_1h={_h1} "
                    f"write_5m={getattr(_creation, 'ephemeral_5m_input_tokens', 0)}"
                )
            self.last_usage = {"input": inp, "cache_read": cr, "cache_write": cw, "output": out}
            t = getattr(self, "usage_totals", None)
            if t is None:
                t = self.usage_totals = {"input": 0, "cache_read": 0, "cache_write": 0,
                                         "output": 0, "calls": 0, "hit_calls": 0}
            t["input"] += inp; t["cache_read"] += cr
            t["cache_write"] += cw; t["output"] += out
            t["calls"] += 1
            if cr > 0:
                t["hit_calls"] += 1
        except Exception:
            log.debug("Could not log usage fields", exc_info=True)
        # THE LIFETIME LEDGER: keep the same counts on disk so usage survives
        # across wakings. A ledger failure must never affect the turn.
        try:
            from . import cost_ledger
            # THE COLD-START FINGERPRINT (lever 6): the caller stashes the hash
            # of the cacheable prefix on self; fall back to it when the caller
            # did not hand one in explicitly.
            if prefix_fp is None:
                prefix_fp = getattr(self, "_prefix_fp", None)
            # THE TURN ORIGIN: say whose spend this was — the channel it served
            # and the compass corridor open at the time (None while drifting).
            corridor = None
            try:
                from harness import compass
                c = compass.current()
                if c:
                    corridor = c.get("name")
            except Exception:
                corridor = None
            cost_ledger.record(
                self.memory.memory_dir,
                self.__dict__.pop("_turn_model", None)
                or tier_routing.rhythm_model(self, channel_id) or self.model,
                self._serving_vendor()[0],
                self.last_usage,
                channel=channel_id,
                corridor=corridor,
                prefix_fp=prefix_fp,
                cold=cost_ledger.is_cold(
                    self.last_usage.get("cache_write"),
                    self.last_usage.get("cache_read"),
                ),
                fallback=self._serving_vendor()[1],
            )
        except Exception:
            log.debug("Could not append to the lifetime ledger", exc_info=True)

    def _serving_vendor(self):
        """(vendor, on_fallback) for the brain that ACTUALLY answered this turn.

        The internal FallbackProvider wrapper is named 'fallback'; that name is
        dispatch only and must never reach the ledger, media or the UI
        (SPEC_fallback_provider_display)."""
        prov = getattr(self, "provider", None)
        name = getattr(prov, "serving_provider_name", None) or ""
        if not name or name == "fallback":
            name = getattr(prov, "active_provider_name", None) or ""
        if not name or name == "fallback":
            label = getattr(prov, "active_label", None) or ""
            name = label.split(":", 1)[0] if label else ""
        if not name or name == "fallback":
            name = getattr(prov, "name", "") or ""
        demoted = getattr(prov, "using_fallback", None)
        if not isinstance(demoted, bool):
            demoted = getattr(prov, "_active", 0) != 0
        return ("" if name == "fallback" else name), demoted

    def _collect_turn_media(self, channel_id, messages, start_idx):
        """Ids of media made this turn (from tool_result blocks), storing the
        resolved records in ``self.last_media[channel_id]``. Never raises."""
        try:
            from harness import media
            ids = media.collect_from_messages(messages[start_idx:])
            memory_dir = self.memory.memory_dir
            records = []
            for mid in ids:
                rec = media.get(memory_dir, mid)
                if rec is not None and rec.get("origin") != "received":
                    records.append(rec)
            self.last_media[channel_id] = records
            return ids
        except Exception:
            log.debug("media collection failed", exc_info=True)
            return []

    @with_status
    async def respond(self, user_message: str | list, channel_id: str = "default",
                      progress=None, turn_id: str | None = None,
                      origin: str = "user") -> str:
        """THE REINS: public entry registers the turn as haltable, and always
        releases the flags — a halt request can never leak into a later turn
        (turn_ids are uuids; the finally is belt-and-braces)."""
        turn_id = turn_id or uuid.uuid4().hex
        # docs/SPEC_whose_move_settled.md: a real user turn is the answer to any
        # assignment left waiting on the user — settle it before the turn runs.
        # A failure here never blocks the turn.
        if origin == "user":
            try:
                from harness import assignments as _assignments
                _assignments.answer_waiting()
            except Exception:
                log.debug("answer_waiting failed", exc_info=True)
        try:
            self.last_media[channel_id] = []
        except Exception:
            pass
        # THE VEIL (inbound): redact the user's own text ONCE at entry, so the
        # message list (every append site) and the journal both inherit clean
        # text from a single point. The docstring claimed this and nothing
        # called it — the other half of the veil was designed, never wired.
        user_message, _veil_in = redact_secrets(user_message)
        if _veil_in:
            log.warning("veil(inbound): redacted %d secret(s)"
                        % len(_veil_in))
        # THE ROLLOVER: if the prompt cache has gone cold on a large thread,
        # replace the live thread IN PLACE with a small carry BEFORE the new
        # user message is appended.
        self._maybe_rollover(channel_id)
        from harness.model_selection import SELECTION_LOCK
        with SELECTION_LOCK:
            self._running_turns.add(turn_id)
            self.__dict__.setdefault("_running_channels", {})[turn_id] = channel_id
        try:
            reply = await self._run_haltable(turn_id, self._respond_inner(
                user_message, channel_id, progress, turn_id, origin=origin))
            if _convo_capture.due(self.__dict__.setdefault("_capture_counts", {}), channel_id):
                _convo_capture.capture(channel_id, getattr(self, "conversations", {}).get(channel_id) or [])
            return reply
        finally:
            self._running_turns.discard(turn_id)
            try:
                self.__dict__.setdefault("_running_channels", {}).pop(turn_id, None)
            except Exception:
                pass
            self._halted_turns.discard(turn_id)
            self._turn_plans.pop(turn_id, None)
            self._stamp_turn_end(channel_id)
            try:
                from harness import ext_runtime
                from harness.knock_policy import is_knock_channel
                if not is_knock_channel(channel_id):
                    if isinstance(user_message, list):
                        _user_text = " ".join(
                            b.get("text", "") for b in user_message
                            if isinstance(b, dict) and b.get("type") == "text")
                    else:
                        _user_text = str(user_message)
                    _reply_text = reply if isinstance(reply, str) else ""
                    asyncio.ensure_future(ext_runtime.current().fire(
                        "on_turn_end",
                        {"channel_id": channel_id,
                         "user": _user_text[:500],
                         "reply": _reply_text[:500]}))
            except Exception:
                log.debug("on_turn_end hook dispatch failed", exc_info=True)

    def live_channels(self) -> set[str]:
        """docs/SPEC_turn_exclusion.md: channels with a live turn right now.

        Safe on a bare agent built with object.__new__ (never ran __init__).
        """
        return set(getattr(self, "_running_channels", {}).values())

    def _live_turn_notice(self, channel_id) -> str | None:
        """docs/SPEC_live_turn_notice.md: tell this turn what OTHER turns are
        doing, from machine truth — so it does not duplicate a live review.

        Safe on a bare agent (object.__new__); never raises. Opt-out through
        ``AEDELGARD_LIVE_TURN_NOTICE=0``.
        """
        try:
            import os
            if os.environ.get("AEDELGARD_LIVE_TURN_NOTICE") == "0":
                return None
            # Imported at call time so the projection seam stays patchable.
            from harness import assignments
            from harness import live_turn_notice as _ltn
            live = set(getattr(self, "_running_channels", {}).values())
            try:
                proj = assignments.projection()
            except Exception:
                proj = None  # a failed projection means no job line, not a fault
            return _ltn.build(channel_id, live, _ltn.reviewing_ids(proj))
        except Exception:
            return None

    def _interrupted_notice(self, channel_id) -> str | None:
        """docs/SPEC_turn_origin.md: tell THIS turn that a turn in another
        channel was cut off (e.g. by a restart) so it takes the work on.

        Marks each surfaced record reported, so exactly one turn takes it on —
        the same no-double-work rule as the live turn notice. Safe on a bare
        agent (object.__new__); never raises. Opt-out through
        ``AEDELGARD_INTERRUPTED_NOTICE=0``.
        """
        try:
            import os
            if os.environ.get("AEDELGARD_INTERRUPTED_NOTICE") == "0":
                return None
            memory_dir = self.memory.memory_dir
            from harness import inflight as _inflight
            from harness import live_turn_notice as _ltn
            live = set(getattr(self, "_running_channels", {}).values())
            records = _inflight.interrupted_elsewhere(memory_dir, channel_id, live)
            text = _ltn.build_interrupted(records)
            if text:
                for rec in records:
                    try:
                        _inflight.mark_reported(rec.get("_path"))
                    except Exception:
                        pass
            return text
        except Exception:
            return None

    def _compose_tail_text(self, channel_id) -> str:
        """The turn's volatile tail: dynamic text, plus the live-turn notice
        and the interrupted-turn notice.

        Built once at turn open (like the rest of the tail) so the cascade's
        cache prefix never shifts.
        """
        text = self.memory.build_dynamic_text()
        notice = self._live_turn_notice(channel_id)
        if notice:
            text = text + "\n\n" + notice
        interrupted = self._interrupted_notice(channel_id)
        if interrupted:
            text = text + "\n\n" + interrupted
        return text

    def turn_liveness(self, turn_id: str, quiet_s=None,
                      tool_in_progress=False) -> dict:
        """Machine truth about a turn, for a stream watchdog that must not lie.

        `running` is read from the agent's own running set — never inferred from
        how long a stream has been quiet. Returns the stream_watch verdict and
        its inputs so a caller can act on ONE source of truth. Never raises."""
        try:
            running = turn_id in self._running_turns
        except Exception:
            running = False
        try:
            from harness import stream_watch
            v = stream_watch.verdict(running=running, quiet_s=quiet_s,
                                     tool_in_progress=tool_in_progress)
        except Exception:
            v = "live" if running else "ended"
        return {"running": running, "verdict": v,
                "tool_in_progress": bool(tool_in_progress)}

    def request_halt(self, turn_id: str) -> bool:
        """Pull the reins on a live turn. Callable from any thread. Returns
        True if the turn is currently running (the halt will be honored at
        the next seam: before each tool, or mid-tool by abandonment)."""
        if turn_id in self._running_turns:
            self._halted_turns.add(turn_id)
            return True
        return False

    def _halted(self, turn_id: str) -> bool:
        return turn_id in self._halted_turns

    async def _run_haltable(self, turn_id: str, coro):
        """THE REINS, FORCED: a halt is honored at the next seam if one comes
        within AEDELGARD_HALT_GRACE_S (default 15s). If not (a model call or
        any other await that never reaches a seam), the turn is cancelled
        outright; the rollback wrapper restores the history, and respond's
        finally takes the turn out of the running set."""
        grace = halt_grace_s()
        task = asyncio.ensure_future(coro)
        halted_at = None
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=0.25)
                if task in done:
                    return task.result()
                if not self._halted(turn_id):
                    continue
                now = time.monotonic()
                halted_at = halted_at or now
                if now - halted_at < grace:
                    continue
                log.warning(f"Turn {turn_id} ignored the halt for {grace:.0f}s: forcing it")
                task.cancel()
                # A cancelled turn that still will not finish is left behind;
                # the operator is not.
                await asyncio.wait({task}, timeout=5)
                return ("⏹ Forced to stop: the turn did not reach a safe "
                        "point within %.0fs, so it was cancelled. What was "
                        "already done stands; your last message was set aside, "
                        "so send it again if you still want it." % grace)
        except asyncio.CancelledError:
            task.cancel()
            raise

    def _recall_recorder(self, turn_id, channel_id, tool_input):
        """The tool loop's listener: file what a palace search recalled under
        this turn and channel. A failing ledger never reaches the loop."""
        def _file(hits):
            try:
                ledger = getattr(self, "recall", None)
                if ledger is not None:
                    ledger.record(turn=turn_id, channel=channel_id,
                                  query=(tool_input or {}).get("query"),
                                  hits=hits)
            except Exception:
                log.debug("recall record failed", exc_info=True)
        return _file

    async def _execute_tool_haltable(self, turn_id: str, tool_name: str,
                                     tool_input: dict) -> str:
        """Run one tool, but let a halt abandon the WAIT (not the work already
        done). The abandoned task is cancelled; a shell child it may have
        spawned is reaped by run_shell's own tree-kill timeout — the turn is
        never the hostage."""
        extra = {}
        if tool_name == "palace_search":
            extra["on_recall"] = self._recall_recorder(
                turn_id,
                getattr(self, "_running_channels", {}).get(turn_id),
                tool_input)
        task = asyncio.ensure_future(execute_tool(
            tool_name, tool_input,
            memory_manager=self.memory,
            working_dir=self.working_dir,
            conversation=getattr(self, "_running_channels", {}).get(turn_id),
            **extra,
        ))
        while True:
            done, _ = await asyncio.wait({task}, timeout=0.5)
            if task in done:
                return task.result()  # exceptions propagate as before
            if self._halted(turn_id):
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
                return ("[HALTED] Abandoned mid-execution at the user's hand. "
                        "Side effects up to this moment may stand.")

    def _system_blocks_cached(self, channel_id: str, query_signals) -> list:
        """THE FROZEN PREFIX.

        Returns the system blocks for this turn. When AEDELGARD_FROZEN_PREFIX
        is OFF (default) this is exactly build_system_blocks() —
        byte-for-byte the live path. When ON, the system is built once per
        session and reused (a shallow copy, so the caller may append a rare
        advisory without mutating the frozen base), refreshing only after the
        TTL so the volatile tail cannot go stale for long sessions.
        """
        if not self.frozen_prefix:
            return self.memory.build_system_blocks()
        import time as _time
        key = channel_id
        now = _time.monotonic()
        rec = self._frozen_system.get(key)
        if rec is None or (now - rec[0]) >= self._frozen_prefix_ttl:
            blocks = self.memory.build_system_blocks()
            self._frozen_system[key] = (now, blocks)
        else:
            blocks = rec[1]
        # Shallow copy so appending advisories never mutates the frozen base.
        return [dict(b) for b in blocks]

    @_rollback_uncommitted_turn
    async def _respond_inner(self, user_message: str | list, channel_id: str = "default",
                      progress=None, turn_id: str | None = None,
                      origin: str = "user") -> str:
        # THE REMEMBERED HANDS: every turn has an identity. The Tower passes
        # its streaming turn_id so the live view and the ledger agree; other
        # faces (Discord, scheduler) mint their own.
        turn_id = turn_id or uuid.uuid4().hex
        messages = self._get_messages(channel_id)
        # THE REFERENCE: received media blocks become references in the journal
        # while the brain still sees the original blocks this turn. Any failure
        # keeps the original content untouched.
        _live_content = user_message
        _journal_content = user_message
        _media_ids = []
        if isinstance(user_message, list):
            try:
                from . import media as _media
                _live_content, _journal_content, _media_ids = _media.ingest_content(
                    self.memory.memory_dir, user_message, f"received:{channel_id}")
            except Exception:
                _live_content, _journal_content, _media_ids = user_message, user_message, []
        messages.append({"role": "user", "content": _live_content})
        # THE VOLATILE TAIL (docs/SPEC_volatile_tail.md): when on, the dynamic
        # text rides THIS message — the turn's opener — in the API copy only,
        # fixed for the whole cascade. Remembered by identity (never by index:
        # trimming can move it, and it is never mutated or stored with a tail).
        _volatile_on = volatile_tail.enabled()
        _opener_msg = messages[-1] if _volatile_on else None
        # THE JOURNAL: the item is an artifact of history the instant it is
        # pushed — before any provider call, so a crash mid-turn loses nothing.
        _user_meta = {"turn": turn_id, "origin": origin}
        if _media_ids:
            _user_meta["media"] = _media_ids
        try:
            self.journal.append("user", _journal_content, channel=channel_id,
                                meta=_user_meta)
        except Exception:
            log.debug("journal append (user) failed", exc_info=True)
        # HEADING MODEL: read active compass profile and apply model override.
        # Harness-driven, before the API call — the model the user talks to
        # is determined by the heading, not by the model's own cognition.
        try:
            from .compass_profile import active_profile as _active_profile
            _hdg_slug, _hdg_prof = _active_profile(self.memory.config_dir)
            _prof_model = (_hdg_prof.get("model") or "").strip() or None
            if _prof_model and _prof_model != self.model:
                log.info(
                    "compass_profile: model → %r for heading %r",
                    _prof_model, _hdg_slug,
                )
                self.model = _prof_model
                from harness.agent import _resolve_context_window
                resolver = getattr(self, "capacity_resolver", None)
                provider_name = getattr(self.provider, "name", None)
                self.context_window = (resolver(_prof_model, provider_name) if resolver
                                       else _resolve_context_window(_prof_model, provider_name))
                self.history_token_budget = _resolve_history_token_budget(self.context_window, _prof_model)
        except Exception as _pm_err:
            log.debug("compass_profile model resolution: %s", _pm_err)

        self._trim_history(messages, channel_id=channel_id, archive_before_trim=True)

        # UPDATE CHECK: non-blocking manifest check — notify once per new version.
        # Runs in a background thread; result cached 30 min. Never adds latency.
        try:
            from .update_check import should_notify as _update_check
            _data_dir = (
                self.memory.config_dir.parent
                if hasattr(self.memory, 'config_dir') else None
            )
            _new_ver = _update_check(_data_dir)
            if _new_ver and progress:
                import asyncio as _asyncio
                _asyncio.ensure_future(
                    progress(type='update_available', version=_new_ver)
                )
        except Exception as _uc_err:
            log.debug('update_check: %s', _uc_err)

        # System is a list of blocks with cache_control on [0]. See memory.py.
        # THE VOLATILE TAIL: when on, `system` is the stable block only; the
        # dynamic text is built ONCE here (at turn open) and reused verbatim by
        # every provider call of this turn's cascade, so the cache prefix — and
        # every preserved thinking block behind it — never shifts.
        if _volatile_on:
            system_blocks = self.memory.build_system_blocks(volatile_tail=True)
            _tail_text = self._compose_tail_text(channel_id)
            _openers = self.__dict__.setdefault("_turn_openers", {})
            _prev_opener = _openers.get(channel_id)
            _openers[channel_id] = _opener_msg
        else:
            system_blocks = self.memory.build_system_blocks()

        # THE FRESH NARRATIVE (Phase 0, 2026-07-30): shadow observation +
        # cascade archive marker. Zero prompt expense, zero behavior change.
        from .fresh_narrative import shadow_observe, archive_cascade
        from . import inflight as _inflight
        _signal_text = user_message if isinstance(user_message, str) else \
            " ".join(b.get("text", "") for b in user_message
                     if isinstance(b, dict) and b.get("type") == "text")
        shadow_observe(str(self.memory.memory_dir), channel_id, _signal_text, messages)
        _turn_start_idx = max(0, len(messages) - 1)  # this turn's user msg
        _trace_seq = 0  # THE GLASS PROMPT: per-turn provider-call counter

        # Post-recovery advisory. If an earlier turn in this channel triggered
        # the max_tokens recovery cascade, inject a non-cached note telling
        # the model that the prior conversation was archived to the palace
        # under a known tag — so if the user references missing history, it
        # can recall via palace_search. Cleared on clear_history().
        recovery_tag = self._post_recovery_archive_tag.get(channel_id)
        if recovery_tag:
            system_blocks.append({
                "type": "text",
                "text": _render_recovery_advisory(recovery_tag),
            })

        # THE UNLOST TURN (2026-09-28): if a PRIOR turn in this channel died
        # mid-work, say so plainly — with the trail and its on-disk path — so
        # the mind can never again answer "I had barely started" when it ran
        # for two hours. Fires once per dead turn, then self-silences.
        try:
            _stale = _inflight.stale_turn(str(self.memory.memory_dir), channel_id)
            if _stale:
                system_blocks.append({
                    "type": "text",
                    "text": _inflight.render_advisory(_stale),
                })
                _inflight.mark_reported(_stale["_path"])
        except Exception as _e:
            log.debug("inflight advisory failed (non-fatal): %s", _e)

        max_tokens_retries = 0  # Track consecutive max_tokens hits
        max_tokens_escalated = False  # Escalate the output ceiling at most once
        request_too_large_retries = 0  # Track consecutive 413 payload hits
        thinking_mismatch_retries = 0  # Track preserved-thinking 400s (max 1)

        # THE UNLOST TURN: open a live checkpoint on disk BEFORE the first
        # provider call. If this turn dies (max_tokens cascade, crash, an
        # aborted request), the file survives and next turn's advisory names
        # it — the trace a dead turn never used to leave.
        _user_head = user_message if isinstance(user_message, str) else "[multimodal message]"
        _flight = _inflight.InflightTurn(
            str(self.memory.memory_dir), channel_id, turn_id,
            _user_head, model=self.model).begin()
        _tool_actions = 0  # actions performed this turn (drives the hollow-end note)

        while True:
            # Guard against empty message list
            if not messages:
                log.error("Message list is empty — cannot call API. Seeding with user message.")
                messages.append({"role": "user", "content": user_message})

            # Self-heal: guarantee every tool_use has a following tool_result
            # before we ever call the API. Repairs channels poisoned by a turn
            # that crashed mid-cascade (the recurring "tool_use ids ... without
            # tool_result" 400). Idempotent and cheap; runs on every call.
            # Self-heal EMPTY TEXT first: an empty text block is a 400 on
            # Anthropic ("text content blocks must be non-empty") and a
            # non-Anthropic brain mints one whenever a reply carries no text and
            # no tool_calls. Ordered BEFORE the pair healers so a message that
            # empties out entirely is dropped before pairing is evaluated.
            emptied = _strip_empty_text_blocks(messages)
            if emptied:
                log.warning(
                    f"_strip_empty_text_blocks: removed/repaired {emptied} empty "
                    f"text block(s) before API call (channel={channel_id})"
                )

            repaired = _sanitize_tool_pairs(messages)
            if repaired:
                log.warning(
                    f"_sanitize_tool_pairs: repaired {repaired} orphaned tool_use "
                    f"block(s) before API call (channel={channel_id})"
                )

            # Self-heal the REVERSE orphan: a tool_result whose parent tool_use
            # was dropped (history trim / rebuilt cascade). This is the
            # "unexpected tool_use_id found in tool_result blocks" 400.
            stripped = _strip_orphan_tool_results(messages)
            if stripped:
                log.warning(
                    f"_strip_orphan_tool_results: removed {stripped} orphan "
                    f"tool_result block(s) before API call (channel={channel_id})"
                )

            # THE FADING SIGHT: age out image payloads beyond the recent window.
            # An image in live history is re-sent on every call for the life of
            # the conversation; recent images stay live, older ones become a
            # short placeholder. The journal keeps the full record.
            _aged = _age_out_stale_images(messages)
            if _aged:
                log.info(
                    f"_age_out_stale_images: aged out {_aged} image payload(s) "
                    f"beyond the recent window before API call "
                    f"(channel={channel_id})"
                )

            log.info(f"API call with {len(messages)} messages, last role: {messages[-1]['role']}")
            if _volatile_on:
                # THE VOLATILE TAIL: the tail rides the opener's dict, found by
                # IDENTITY each call (a trim may have moved or dropped it). The
                # previous turn's opener, when still in history, anchors the
                # cache entry that turn's pre-tail breakpoint wrote — so a long
                # previous cascade still reads the old history from cache.
                opener_idx = next(
                    (i for i, m in enumerate(messages) if m is _opener_msg), None)
                anchor_idx = next(
                    (i for i, m in enumerate(messages) if m is _prev_opener), None) \
                    if _prev_opener is not None else None
                messages_for_api = volatile_tail.prepare_messages(
                    messages, opener_idx, _tail_text, anchor_idx)
                # system[0] covers tools + system in the cache prefix, so no
                # tool definition carries its own breakpoint while the tail is on.
                tools_for_api = volatile_tail.strip_tool_breakpoints(
                    self._current_tools())
            else:
                # Attach cache_control to the last block of the last message.
                # This advances the messages-cache breakpoint as the conversation
                # grows, giving hits within tool_use cascades.
                messages_for_api = _attach_trailing_cache_control(messages)
                tools_for_api = self._current_tools()
            # THE LONG TIDE (docs/SPEC_cache_ttl.md): on the Anthropic brain,
            # every cache breakpoint we send carries a 1-hour TTL so a turn that
            # opens after a 5-60 minute gap still reads its prefix from cache.
            # apply() deep-copies, so the stored blocks and conversation are
            # never mutated. Other providers keep 5-minute; FallbackProvider unwraps.
            _p_active = getattr(self.provider, "active_provider_name", None)
            if (_p_active if isinstance(_p_active, str) else getattr(self.provider, "name", None)) == "anthropic":
                _ttl = cache_ttl.ttl()
                if _ttl is not None:
                    system_blocks, tools_for_api, messages_for_api = cache_ttl.apply(
                        system_blocks, tools_for_api, messages_for_api, _ttl)
            # THE THREE TIERS: the turn's model/thinking come from its tier.
            turn_model, turn_thinking = tier_routing.resolve_turn_route(
                self, origin, channel_id, user_message)
            call_kwargs = dict(
                model=turn_model,
                max_tokens=self.max_tokens,
                system=system_blocks,
                tools=tools_for_api,
                messages=messages_for_api,
            )
            if getattr(self.provider, "name", None) == "fallback":
                call_kwargs["on_success"] = (
                    lambda p, m: self._on_fallback_success(p, m, channel_id))
                call_kwargs["prepare_request"] = lambda p, m, h: self._prepare_fallback_history(
                    p, m, h, system=system_blocks, tools=tools_for_api,
                    max_tokens=self.max_tokens, channel_id=channel_id)
            try:
                try:
                    response = await self.provider.complete(
                        **call_kwargs, thinking=turn_thinking)
                except Exception as e:
                    # THE ADAPTIVE MIRROR: if the brain rejected our thinking
                    # dialect, obey the API's own correction and retry once —
                    # a turn must never die for the mirror's sake.
                    if not self._adapt_thinking_dialect(e):
                        raise
                    # Re-resolve: the learned dialect changes the thinking half.
                    turn_thinking = tier_routing.resolve_turn_route(
                        self, origin, channel_id, user_message)[1]
                    response = await self.provider.complete(
                        **call_kwargs, thinking=turn_thinking)
            except Exception as e:
                # THE PRESERVED-THINKING GUARD (Anthropic 2026-10-01): a
                # client-side edit to an earlier turn invalidates every
                # later thinking block; the API answers 400 (or drops) per
                # thinking.block_binding.prefix_mismatch_behavior. Claim the
                # cause ONLY when the error NAMES it, and act ONLY when a
                # human opted into drop_block — else the honest 400 surfaces.
                if (thinking_mismatch_retries < 1
                        and _is_prefix_mismatch_error(e)
                        and _replaying_thinking(messages)
                        and _tp_recovery_mode() == "drop_block"):
                    thinking_mismatch_retries += 1
                    _new_msgs, _removed = _strip_thinking_blocks(messages)
                    messages[:] = _new_msgs
                    log.warning(
                        "preserved-thinking prefix mismatch — dropped %d "
                        "thinking block(s) from replayed history and retrying "
                        "(AGENT_PRESERVED_THINKING_RECOVERY=drop_block)", _removed)
                    continue
                if _is_request_too_large_error(e) and request_too_large_retries < 3:
                    request_too_large_retries += 1
                    log.warning(
                        f"HTTP 413 / request_too_large encountered (attempt {request_too_large_retries}/3). "
                        f"Executing emergency history trim for channel {channel_id} ({len(messages)} msgs)..."
                    )
                    # Snapshot to palace before dropping
                    archive_tag = f"request_too_large_{channel_id}"
                    try:
                        _flight.incident("HTTP 413 / request_too_large")
                    except Exception:
                        pass
                    try:
                        from . import palace
                        asyncio.create_task(palace.archive_conversation(archive_tag, list(messages)))
                        self._post_recovery_archive_tag[channel_id] = archive_tag
                    except Exception as _arch_err:
                        log.warning(f"413 recovery archive failed: {_arch_err}")

                    # Emergency cut: step 1: trim to 40 msgs; step 2: trim to 15 msgs; step 3: hard reset
                    if request_too_large_retries == 1:
                        self._trim_history(messages, max_messages=40, channel_id=channel_id)
                    elif request_too_large_retries == 2:
                        self._trim_history(messages, max_messages=15, channel_id=channel_id)
                    else:
                        self._hard_reset(messages, user_message)
                    continue
                raise

            thinking_mismatch_retries = 0  # Reset per successful provider call (I-047)
            try:
                from . import prefix_fingerprint
                self._prefix_fp = prefix_fingerprint.fingerprint(system_blocks)
            except Exception:
                self._prefix_fp = None
            # The ledger prices the model that ran, which a tier may have changed.
            self._turn_model = turn_model
            self._log_usage(response, channel_id=channel_id)
            from .response_status import current_status, strip as status_strip
            await _emit_progress(progress, type="response_status", status=current_status(self),
                                 display=status_strip(current_status(self)))
            # THE GLASS PROMPT: trace this provider call — system shape,
            # message shape, ground-truth usage. Zero prompt expense.
            _trace_seq += 1
            try:
                from .prompt_trace import trace_call
                trace_call(str(self.memory.memory_dir), channel=channel_id,
                           turn_id=turn_id, seq=_trace_seq, model=turn_model,
                           system_blocks=system_blocks,
                           messages=messages_for_api, response=response, tools=tools_for_api)
            except Exception as _e:
                log.warning(f"prompt trace failed: {_e}")
            await self._maybe_warn_context(response, channel_id)
            await self._maybe_warn_output_ceiling(response, channel_id)

            # Extract tool IDs from response BEFORE serialization
            tool_ids_from_response = set()
            if response.stop_reason == "tool_use":
                for block in response.content:
                    if hasattr(block, "type") and block.type == "tool_use":
                        tool_ids_from_response.add(block.id)

            # Now serialize for storage
            assistant_content = _serialize_content(response.content)
            messages.append({"role": "assistant", "content": assistant_content})
            if isinstance(assistant_content, list):
                for _blk in assistant_content:
                    if isinstance(_blk, dict) and _blk.get("type") == "thinking" \
                            and _blk.get("thinking"):
                        await _emit_progress(progress, type="thinking",
                                             text=_blk["thinking"])
            if response.stop_reason == "tool_use" and isinstance(assistant_content, list):
                for _blk in assistant_content:
                    if isinstance(_blk, dict) and _blk.get("type") == "text" and _blk.get("text"):
                        await _emit_progress(progress, type="text", text=_blk["text"])
            log.info(f"Response stop_reason: {response.stop_reason}")

            if response.stop_reason == "end_turn":
                if max_tokens_retries:
                    _strip_output_limit_nudges(messages)
                max_tokens_retries = 0  # Reset counter on success
                text_parts = [
                    block["text"]
                    for block in (assistant_content if isinstance(assistant_content, list) else [])
                    if isinstance(block, dict) and block.get("type") == "text"
                ]
                # Empty text is a legitimate state — Claude may end_turn with
                # nothing to add after a tool-use cascade. Return empty string
                # and let callers decide how to surface it. Previously returned
                # the literal "(no response)" which got piped verbatim to
                # Discord and confused the user.
                final_text = "\n".join(text_parts).strip() if text_parts else ""
                # THE HOLLOW END (2026-09-28): end_turn with NO text after real
                # work is not "nothing to add" — it is a dead turn. Say so.
                _hollow = (not final_text) and _tool_actions > 0
                if _hollow:
                    try:
                        _flight.incident(
                            f"hollow end_turn: {_tool_actions} action(s), no text")
                        _flight.finish(completed=False, note="hollow end_turn")
                    except Exception:
                        pass
                    final_text = ("\u26a0\ufe0f *(my turn closed without a word — I ran "
                                  f"{_tool_actions} action(s) but produced no reply text. "
                                  "That is a fault, not a deliberate silence. Ask me to "
                                  "summarise what I did and I will reconstruct it from the work log.)*")
                else:
                    try:
                        _flight.finish(completed=True)
                    except Exception:
                        pass
                user_summary = user_message[:100] if isinstance(user_message, str) else "[multimodal message]"
                self.memory.append_daily_log(
                    f"[chat:{channel_id}] User: {user_summary}..."
                )
                # I-059: the model that ACTUALLY spoke — routed tier or failover.
                _spoken = getattr(response, "model", None) or turn_model or self.model
                self._record_spoken_model(channel_id, _spoken)
                try:
                    if final_text:
                        # WHICH BRAIN ANSWERED (spec §9): the model that wrote
                        # this reply rides the journal with it. Nothing is
                        # backfilled for replies journaled before this change.
                        _meta = {"turn": turn_id, "model": _spoken}
                        _ids = self._collect_turn_media(channel_id, messages, _turn_start_idx)
                        try:
                            from harness import media as _media
                            _media.annotate_turn(self.memory.memory_dir, _ids, channel_id,
                                                 turn_id, f"{self._serving_vendor()[0]}:{self.model}")
                            _media.settle_turn(self.memory.memory_dir, messages, _turn_start_idx)
                        except Exception:
                            log.debug("media annotate/settle failed", exc_info=True)
                        if _ids:
                            _meta["media"] = _ids
                        self.journal.append("assistant", final_text,
                                            channel=channel_id,
                                            meta=_meta)
                except Exception:
                    log.debug("journal append (assistant) failed", exc_info=True)
                # THE FRESH NARRATIVE: save this turn's full cascade locally
                # (tool_use/tool_result included) — summonable, never resent.
                # I-058: compact large edit_file inputs only AFTER archiving.
                try:
                    archive_cascade(str(self.memory.memory_dir), channel_id,
                                    messages[_turn_start_idx:])
                    from .notarize import compact_turn_edit_file_tool_uses as _ctef
                    _ctef(messages, _turn_start_idx)
                    from .thinking_preservation import strip_completed_turn_thinking as _sctt
                    _sctt(messages, _turn_start_idx)
                except Exception as _e:
                    log.warning(f"cascade archive/post-turn compaction failed: {_e}")
                # COMPASS AUTO-NAVIGATOR: score recent turns, shift heading if clear
                try:
                    from .compass_navigator import auto_shift_compass as _auto_nav
                    _new_heading = _auto_nav(messages, config_dir=str(self.memory.config_dir),
                                             channel_id=channel_id)
                    if _new_heading:
                        log.info(f"compass_navigator: heading shifted to {_new_heading!r}")
                except Exception as _cn_err:
                    log.debug(f"compass auto-shift: {_cn_err}")
                return final_text

            if response.stop_reason == "max_tokens":
                max_tokens_retries += 1

                # Remove the incomplete assistant message
                del messages[-1]
                truncated_tool = _truncated_tool_name(response.content)

                # NOTHING is dropped on this branch any more, so the old
                # archive-on-first-hit + post-recovery advisory are gone: they
                # would falsely tell later turns the conversation was archived
                # (it was not) and mine duplicate snapshots into the palace on
                # every harmless truncation. Archive/advisory remain reserved
                # for the REAL-overflow (413) branch, where history IS dropped.

                # Extract any text from the truncated response to return
                # if we're about to give up.
                truncated_text_parts = [
                    block.text
                    for block in response.content
                    if hasattr(block, "type") and block.type == "text" and hasattr(block, "text")
                ]
                truncated_text = "\n".join(truncated_text_parts).strip() if truncated_text_parts else ""

                log.warning(
                    f"Hit max_tokens mid-response (attempt {max_tokens_retries}/3), "
                    f"conversation has {len(messages)} messages"
                )

                if max_tokens_retries >= 3:
                    # Give up gracefully — but do NOT destroy the history.
                    # The truncated replies were already deleted and the
                    # conversation is valid; hard-reset was the same
                    # misdiagnosis (output ceiling as context overflow). Strip
                    # the transient nudges, KEEP the history, return honestly.
                    try:
                        _flight.finish(completed=False,
                                       note="max_tokens cascade (gave up after 3)")
                    except Exception:
                        pass
                    _strip_output_limit_nudges(messages)
                    suffix = (
                        "\n\n*(My response kept hitting the output ceiling. I have "
                        "kept our conversation intact — nothing was lost. Ask me to "
                        "continue in smaller pieces.)*"
                    )
                    if truncated_text:
                        return truncated_text + suffix
                    return (
                        "(My response kept exceeding the output limit. The conversation "
                        "is intact — ask me to continue in smaller pieces.)"
                    )

                # THE WHOLE CUT (2026-09-30). stop_reason=max_tokens is an
                # OUTPUT ceiling: the ANSWER ran long, NOT a context overflow.
                # The old recovery trimmed history to 50 then 20 messages and
                # hard-reset — amputating the conversation for a too-long
                # REPLY (observed: an Opus-5 write_file cascade losing the
                # whole thread in a single turn, five times over). The correct
                # recovery: drop the truncated reply (done above), KEEP the
                # history, hand the model a smaller-steps instruction, retry.
                # Escalate the output ceiling ONCE so a genuinely-too-tight
                # AGENT_MAX_TOKENS stops recurring. Trim/reset stays reserved
                # for REAL overflow (413 / prompt-too-long) in its own branch.
                if not max_tokens_escalated:
                    _ceiling = _resolve_max_tokens_ceiling(self.model)
                    if self.max_tokens < _ceiling:
                        self.max_tokens = min(_ceiling, max(self.max_tokens * 2,
                                                            self.max_tokens + 4096))
                        max_tokens_escalated = True
                        log.warning(
                            f"max_tokens recovery: escalating output ceiling to "
                            f"{self.max_tokens} (attempt {max_tokens_retries})"
                        )

                # Same-channel USER-turn nudge — NOT a system block, so the
                # frozen prefix stays byte-stable (thinking preservation +
                # cache) and no history is mutated. Strip any PRIOR nudge
                # first so at most one is ever present (no user+user pile-up).
                _strip_output_limit_nudges(messages)
                messages.append({
                    "role": "user",
                    "content": _render_max_tokens_advisory(self.max_tokens, truncated_tool),
                })

                continue

            # THE HONEST STOP (2026-09-30): only tool_use (run the cascade) and
            # pause_turn may loop; anything else must never silently re-call the
            # API. See _render_honest_stop.
            if response.stop_reason not in ("tool_use", "pause_turn"):
                _reason = str(response.stop_reason or "unknown")
                _cut_tool = _truncated_tool_name(response.content)
                _partial = "\n".join(
                    b.text for b in (response.content or [])
                    if getattr(b, "type", None) == "text" and getattr(b, "text", None)
                ).strip()
                if max_tokens_retries:
                    _strip_output_limit_nudges(messages)
                final_text = _render_honest_stop(_reason, _cut_tool, _partial)
                # Replace the stopped reply (it may hold a half-emitted tool_use
                # that must never run) with the honest note: role alternation
                # stays valid and the next turn knows what really happened.
                messages[-1] = {"role": "assistant",
                                "content": [{"type": "text", "text": final_text}]}
                log.warning(f"THE HONEST STOP: stop_reason={_reason!r} tool={_cut_tool!r}; nothing executed, no retry, history kept")
                try:
                    _flight.incident(f"stop_reason={_reason}")
                    _flight.finish(completed=False, note=f"stop_reason={_reason}")
                except Exception:
                    pass
                user_summary = user_message[:100] if isinstance(user_message, str) else "[multimodal message]"
                self.memory.append_daily_log(f"[chat:{channel_id}] User: {user_summary}...")
                _spoken = getattr(response, "model", None) or turn_model or self.model  # I-059
                self._record_spoken_model(channel_id, _spoken)
                try:
                    _meta = {"turn": turn_id, "stop_reason": _reason, "model": _spoken}
                    _ids = self._collect_turn_media(channel_id, messages, _turn_start_idx)
                    try:
                        from harness import media as _media
                        _media.annotate_turn(self.memory.memory_dir, _ids, channel_id,
                                             turn_id, f"{self._serving_vendor()[0]}:{self.model}")
                        _media.settle_turn(self.memory.memory_dir, messages, _turn_start_idx)
                    except Exception:
                        log.debug("media annotate/settle failed", exc_info=True)
                    if _ids:
                        _meta["media"] = _ids
                    self.journal.append("assistant", final_text, channel=channel_id,
                                        meta=_meta)
                except Exception:
                    log.debug("journal append (honest stop) failed", exc_info=True)
                return final_text

            if response.stop_reason == "tool_use":
                if max_tokens_retries:
                    _strip_output_limit_nudges(messages)
                max_tokens_retries = 0  # Reset counter on successful tool use
                tool_results = []
                # Use the original response.content blocks to extract tool IDs
                for block in response.content:
                    if not hasattr(block, "type") or block.type != "tool_use":
                        continue

                    tool_name = block.name
                    tool_input = block.input
                    tool_id = block.id
                    try:
                        _in_preview = _tool_input_preview(tool_input)
                    except Exception:
                        _in_preview = str(tool_input)[:300]
                    await _emit_progress(progress, type="tool_start", name=tool_name, input=_in_preview,
                                         **tool_signals.started(tool_id, tool_name, tool_input))
                    _t0 = time.monotonic()

                    # THE REINS: a halted turn executes nothing further.
                    if self._halted(turn_id):
                        result = ("[HALTED] The user pulled the reins — this "
                                  "action was not executed.")
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": result,
                        })
                        await _emit_progress(progress, type="tool_done",
                                             name=tool_name, result=result)
                        self._ledger(turn_id, channel_id, tool_name,
                                     _in_preview, result, _t0, ok=False)
                        continue

                    # THE LEAST PRIVILEGE (KIN stage 3, harness/knock_policy.py) — checked before red gate.
                    from harness.knock_policy import withheld as _knock_withheld
                    from harness.tool_exec_guard import run_hooked_tool_safe
                    _held = _knock_withheld(channel_id, tool_name, tool_input)
                    if _held:
                        log.warning("knock policy: withheld %s on %s", tool_name, channel_id)

                    # THE ASKING, factored (SPEC_convoy5 A1.7): one routing for every red gate.
                    async def _ask(text, tier):
                        return (await ask_human(self, text, tier, progress, source=channel_id)) == "allowed"

                    _own_verdict = {"decision": "allow", "tier": "green", "reason": None}
                    _ask_approval_cb = None
                    _exec_tool_cb = None

                    if _held:
                        _own_verdict = {"decision": "blocked", "tier": "deny", "reason": _held}
                    elif tool_name == "run_shell":
                        command = tool_input.get("command", "")
                        tier = classify_command(
                            command, working_dir=tool_input.get("working_dir"))
                        log.info(format_safety_notice(command, tier))
                        # SecurityAdjudicator: shadow observes; enforce/delegate may raise, hard-deny, or delegate-allow.
                        _adj_reason = None
                        try:
                            _dec = adjudicator.preflight(command, tier, data_root=Path(self.memory.memory_dir).parent, working_dir=tool_input.get("working_dir"))
                            tier, _adj_reason = adjudicator.apply_preflight_decision(
                                tier, _dec, str(getattr(self, "session_id", None) or "default"), command=command)
                        except Exception:
                            pass

                        _sess_key = str(getattr(self, "session_id", None) or "default")
                        if tier == "deny":
                            _dcount = adjudicator.record_denial(_sess_key)
                            denial = f"{_adj_reason} Command: {command}{adjudicator.format_denial_breaker_suffix(_dcount)}"
                            _own_verdict = {"decision": "blocked", "tier": "deny", "reason": denial}
                        elif tier in ("red", "defcon"):
                            _own_verdict = {"decision": "require_approval", "tier": tier, "reason": _adj_reason}

                        async def _shell_approval(hook_reason=None):
                            _eff_tier = tier if tier in ("red", "defcon") else "red"
                            _eff_reason = _adj_reason or hook_reason
                            _ask_kw = {"reason": _eff_reason} if _eff_reason else {}
                            outcome = await ask_human(self, command, _eff_tier, progress, source=channel_id, **_ask_kw)
                            if outcome == "background_refused":
                                return False, background_refusal_message(channel_id, _eff_tier, command)
                            try:
                                adjudicator.record_answer(command, _eff_tier, outcome, data_root=Path(self.memory.memory_dir).parent)
                            except Exception:
                                pass
                            if outcome == "allowed":
                                adjudicator.reset_denials(_sess_key)
                                return True, ""
                            if outcome == "denied":
                                _dcount = adjudicator.record_denial(_sess_key)
                                return False, f"[BLOCKED] Denied — the user declined this {_eff_tier}-tier command: {command}{adjudicator.format_denial_breaker_suffix(_dcount)}"
                            if outcome == "timed_out":
                                return False, f"[BLOCKED] Not run — the approval request timed out with no answer. This is NOT a refusal: the user may not have seen the card. Ask them in your reply whether to run it: {command}"
                            if outcome == "failed":
                                return False, f"[BLOCKED] Not run — the approval card could not be shown (this is NOT a refusal): {command}"
                            return False, f"[BLOCKED] Not run — denied, or no approval surface answered: {command}"

                        _ask_approval_cb = _shell_approval
                        _exec_tool_cb = lambda: self._execute_tool_haltable(
                            turn_id, tool_name, tool_input)

                    elif tool_name == "run_command":
                        async def _exec_run_command():
                            from harness import reflex_arc
                            from harness import extensions
                            from harness.tools import _run_shell
                            _ldir = self.memory.memory_dir / "command_ledger"
                            _name = tool_input.get("name", "")
                            _parts = extensions.split_qualified(_name)
                            if _parts is not None:
                                _ext, _local = _parts
                                _data_root = self.memory.memory_dir.parent
                                _cdir = extensions.extension_command_dir(
                                    _data_root, _ext)
                                if _cdir is None:
                                    return (f"[refused] no enabled extension "
                                            f"'{_ext}' with commands on this body")
                                return await reflex_arc.run_recipe(
                                    _cdir, _ldir, _local,
                                    tool_input.get("args") or {},
                                    run_step=_run_shell,
                                    ask=_ask,
                                    os_key=reflex_arc.os_key(),
                                    ledger_name=f"{_ext}.{_local}",
                                    stale=extensions.recipe_is_stale(
                                        _data_root, _ext, _local),
                                    mark_stale=lambda: extensions.mark_recipe_stale(
                                        _data_root, _ext, _local),
                                    adjudicate=self._adjudicate_step,
                                )
                            _cdir = reflex_arc.commands_dir(self.memory.memory_dir)
                            return await reflex_arc.run_recipe(
                                _cdir, _ldir,
                                _name,
                                tool_input.get("args") or {},
                                run_step=_run_shell,
                                ask=_ask,
                                os_key=reflex_arc.os_key(),
                                adjudicate=self._adjudicate_step,
                            )
                        _exec_tool_cb = _exec_run_command

                    elif tool_name in ("write_file", "edit_file"):
                        from harness import file_edit, reflex_arc
                        _cdir = reflex_arc.commands_dir(self.memory.memory_dir)
                        _path = tool_input.get("path", "")
                        if reflex_arc.is_command_path(_path, _cdir):
                            _text = file_edit.format_command_approval_text(tool_name, tool_input)
                            _own_verdict = {"decision": "require_approval", "tier": "red", "reason": _text}

                            async def _write_cmd_approval(hook_reason=None):
                                if await _ask(_text, "red"):
                                    return True, ""
                                return False, (f"[BLOCKED] Denied — the user did not "
                                               f"approve this red-tier write: {_path}")
                            _ask_approval_cb = _write_cmd_approval
                        _exec_tool_cb = lambda: self._execute_tool_haltable(
                            turn_id, tool_name, tool_input)

                    elif tool_name == "plan":
                        async def _exec_plan():
                            from harness.tools import apply_plan_op
                            _items, _res = apply_plan_op(
                                self._turn_plans.get(turn_id, []), tool_input)
                            self._turn_plans[turn_id] = _items
                            await _emit_progress(
                                progress, type="plan",
                                items=[dict(it) for it in _items])
                            return _res
                        _exec_tool_cb = _exec_plan

                    elif ext_runtime.current().has_tool(tool_name) and ext_runtime.current().tier(tool_name) == "red":
                        owner = ext_runtime.current().owner(tool_name)
                        _text = (f"Extension `{owner}` wants to run its red-tier tool "
                                 f"`{tool_name}` with: {json.dumps(tool_input)[:600]}")
                        _own_verdict = {"decision": "require_approval", "tier": "red", "reason": _text}

                        async def _ext_approval(hook_reason=None):
                            if await _ask(_text, "red"):
                                return True, ""
                            return False, (f"[BLOCKED] Denied — the user did not approve "
                                           f"extension tool {tool_name}")
                        _ask_approval_cb = _ext_approval
                        _exec_tool_cb = lambda: self._execute_tool_haltable(
                            turn_id, tool_name, tool_input)
                    else:
                        _exec_tool_cb = lambda: self._execute_tool_haltable(
                            turn_id, tool_name, tool_input)

                    if _ask_approval_cb is None:
                        async def _default_approval(hook_reason=None):
                            _prompt = (f"Tool `{tool_name}` requires approval"
                                       f"{f' ({hook_reason})' if hook_reason else ''}: "
                                       f"{json.dumps(tool_input)[:400]}")
                            if await _ask(_prompt, "red"):
                                return True, ""
                            return False, f"[BLOCKED] Denied — the user did not approve {tool_name}"
                        _ask_approval_cb = _default_approval

                    if not _held and tool_name not in ("run_shell", "run_command"):
                        _own_verdict = adjudicator.adjudicate_tool_call(tool_name, tool_input, _own_verdict, data_root=Path(self.memory.memory_dir).parent, session_id=str(getattr(self, "session_id", None) or "default"))
                    _hook_ok, result = await run_hooked_tool_safe(
                        tool=tool_name,
                        args=tool_input if isinstance(tool_input, dict) else {},
                        turn_id=turn_id,
                        origin=origin,
                        channel_id=channel_id,
                        own_verdict=_own_verdict,
                        ask_approval=_ask_approval_cb,
                        execute_fn=_exec_tool_cb,
                        data_root=Path(self.memory.memory_dir).parent,
                    )
                    if not _hook_ok:
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": result,
                        })
                        await _emit_progress(progress, type="tool_done",
                                             name=tool_name,
                                             result=str(result)[:400])
                        self._ledger(turn_id, channel_id, tool_name,
                                     _in_preview, result, _t0, ok=False)
                        if not _held:
                            _flight.step(tool_name, str(result)[:160], ok=False)
                        continue

                    # THE VEIL: secrets never enter history. Redact BEFORE
                    # the model sees the result, so nothing downstream
                    # (journal, cascades, debug dumps, the memory index)
                    # ever holds them.
                    result, _veil = redact_secrets(result)
                    if _veil:
                        log.warning(f"veil: redacted {len(_veil)} secret(s) from {tool_name}: "
                                    + ", ".join(f"{k}:{fp}" for k, fp in _veil))

                    _signal = tool_signals.finished(tool_id, tool_name, result)   # read before the result is shaped
                    result = self._shape_tool_result(
                        tool_name, result, turn_id, channel_id)

                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": tool_id,
                        "content": result,
                    })
                    _result_preview = result[:400] if isinstance(result, str) else "[image block]"
                    await _emit_progress(progress, type="tool_done",
                                         name=tool_name, result=_result_preview, **_signal)
                    _ok = (not result.startswith(("Error", "[error]", "[BLOCKED]"))) if isinstance(result, str) else True
                    from .notarize import compact_notarized_tool_use; compact_notarized_tool_use(assistant_content, tool_id, tool_name, result, _ok, defer_edit_file=True)  # I-058: defer mid-cascade
                    self._ledger(turn_id, channel_id, tool_name, _in_preview,
                                 result, _t0, ok=_ok)
                    _flight.step(tool_name,
                                 _result_preview if isinstance(_result_preview, str) else "",
                                 ok=_ok)
                    _tool_actions += 1

                messages.append({"role": "user", "content": tool_results})

                # THE REINS: a halted turn ends HERE, cleanly. The synthesized
                # tool_results keep every tool_use paired (no orphan 400s);
                # the local assistant close keeps the history alternating.
                # No further provider call is made.
                if self._halted(turn_id):
                    halt_text = ("⏹ Halted at your word. What was already done "
                                 "stands; nothing further was executed. Speak, "
                                 "and I continue from here.")
                    messages.append({"role": "assistant",
                                     "content": [{"type": "text",
                                                  "text": halt_text}]})
                    try:
                        self.journal.append("assistant", halt_text,
                                            channel=channel_id,
                                            meta={"turn": turn_id,
                                                  "halted": True})
                    except Exception:
                        log.debug("journal append (halt) failed", exc_info=True)
                    log.info(f"Turn {turn_id} halted by the user "
                             f"(channel={channel_id})")
                    try:
                        _flight.finish(completed=False,
                                       note="halted by the user")
                    except Exception:
                        pass
                    return halt_text

                # Loop back to send tool results to the API
                continue

    def _record_spoken_model(self, channel_id, model):
        """I-059: remember the model that actually spoke on this channel."""
        if model:
            self.__dict__.setdefault("_spoken_models", {})[channel_id] = model

    def spoken_model(self, channel_id=None):
        """I-059: the model that last spoke on `channel_id`, else the primary."""
        return (self.__dict__.get("_spoken_models") or {}).get(channel_id) or getattr(self, "model", None)

    def _thinking_param(self):
        """The thinking dialect this model is known to speak. None = silent."""
        if not self.thinking_budget:
            return None
        mode = self._thinking_modes.get(self.model, "enabled")
        if mode is None:
            return None
        if mode == "adaptive":
            p = {"type": "adaptive"}
        else:
            p = {"type": "enabled", "budget_tokens": self.thinking_budget}
        # THE SUMMARIZED DISPLAY (2026-09-29): without it the provider returns
        # the thinking block's text EMPTY; with it, the reasoning is readable.
        if self._summarized_display.get(self.model, True):
            p["display"] = "summarized"
        return p

    def _adapt_thinking_dialect(self, err) -> bool:
        """Learn from a thinking-dialect rejection. Returns True if the
        dialect changed (caller should retry once), False otherwise.
        Ladder: enabled -> adaptive (when the API says so) -> None."""
        if not self.thinking_budget:
            return False
        msg = str(err)
        current = self._thinking_modes.get(self.model, "enabled")
        if ("thinking.type.enabled" in msg and "adaptive" in msg
                and current == "enabled"):
            self._thinking_modes[self.model] = "adaptive"
            log.info(f"thinking dialect: {self.model} speaks adaptive — retrying")
            return True
        if ("display" in msg and "summarized" in msg
                and self._summarized_display.get(self.model, True)):
            self._summarized_display[self.model] = False
            log.info(f"thinking display: {self.model} rejects summarized — dropping display")
            return True
        if "thinking" in msg and "not supported" in msg and current is not None:
            self._thinking_modes[self.model] = None
            log.info(f"thinking dialect: {self.model} declines thinking — dropped")
            return True
        return False

    def _shape_tool_result(self, tool_name, result, turn_id, channel_id):
        """THE SPILL (docs/SPEC_spill.md): keep an oversized tool result
        locally and hand the conversation its head, tail and a handle. Runs
        after THE VEIL so secrets never reach the store. `spill_read` output
        is never re-spilled. Then the old hard cut still applies. Never
        raises: any failure leaves the result as it was."""
        try:
            if tool_name != "spill_read" and isinstance(result, str):
                from . import spill
                data_root = Path(self.memory.memory_dir).parent
                model_lower = (getattr(self, "model", "") or "").lower()
                caching = _DISCOVERED_CACHING.get(model_lower)
                if caching is None and model_lower:
                    # Not in _DISCOVERED_CACHING (e.g. offline boot, discovery
                    # not run, or new model absent from Aedelsten): derive the
                    # canonical mode via prompt_anatomy so implicit-caching
                    # brains keep the 15,000-char cached spill threshold.
                    try:
                        _mode = prompt_anatomy.cache_mode_for(
                            provider=(getattr(self, "provider", "")
                                      or getattr(self, "_provider_name", "") or ""),
                            model=model_lower,
                        ).get("mode", "")
                        caching = {
                            "implicit": "automatic",
                            "explicit": "explicit",
                        }.get(_mode, "none")
                    except Exception:
                        log.debug("caching derive failed", exc_info=True)
                result = spill.maybe_spill(
                    data_root, result, tool=tool_name, turn=turn_id,
                    channel=channel_id,
                    threshold=spill.threshold_for(caching))
        except Exception:
            log.debug("spill failed", exc_info=True)
        if isinstance(result, str) and len(result) > 15000:
            result = result[:15000] + "\n...[truncated]"
        return result

    def _ledger(self, turn_id, channel_id, tool_name, tool_input, result,
                t0, ok=True):
        """File one cascade record; never let the ledger break the tool loop."""
        tool_signals.clear()
        try:
            self.cascade.record(turn=turn_id, channel=channel_id,
                                tool=tool_name, tool_input=tool_input,
                                result=result,
                                ms=(time.monotonic() - t0) * 1000, ok=ok)
        except Exception:
            log.debug("cascade record failed", exc_info=True)

    def clear_history(self, channel_id: str = "default"):
        self.conversations.pop(channel_id, None)
        # THE REMEMBERED HANDS: a clear is an auditable event, not an erasure.
        # The journal keeps everything; the history view cuts at this marker.
        try:
            self.journal.append("event", "[conversation cleared]",
                                channel=channel_id)
        except Exception:
            log.debug("journal append (clear event) failed", exc_info=True)
        # A fresh channel starts with no recovery advisory — clear stale state.
        self._reset_channel_state(channel_id)

    _COMPRESS_SYSTEM = (
        "You are the conversation's own scribe. Distill the transcript into a "
        "faithful continuity summary the same mind will carry forward as its "
        "working memory: decisions made, facts established, open threads, the "
        "user's intent and tone, and any exact names/paths/numbers that matter. "
        "Write it as dense prose or tight bullets. Do not invent, do not "
        "editorialize, do not address the user \u2014 this is memory, not a reply."
    )

    def _transcript_for_compress(self, messages: list) -> str:
        """Plain-text render of a conversation for the distillation call.
        Tool traffic is named but not carried in full \u2014 the summary needs
        the story, not the payloads. Tail-capped to stay well inside context."""
        lines = []
        for m in messages:
            c = m.get("content")
            if isinstance(c, str):
                txt = c
            else:
                parts = []
                for b in c or []:
                    if not isinstance(b, dict):
                        continue
                    t = b.get("type")
                    if t == "text":
                        parts.append(b.get("text", ""))
                    elif t == "tool_use":
                        parts.append(f"[used tool: {b.get('name', '?')}]")
                    elif t == "tool_result":
                        rc = b.get("content")
                        head = rc[:200] if isinstance(rc, str) else "[data]"
                        parts.append(f"[tool result: {head}]")
                    elif t == "image":
                        parts.append("[image]")
                txt = " ".join(x for x in parts if x)
            txt = (txt or "").strip()
            if txt:
                lines.append(f"{m.get('role', '?').upper()}: {txt[:2000]}")
        return "\n".join(lines)[-60000:]

    async def compress_history(self, channel_id: str = "default") -> dict:
        """/compress \u2014 the companion to /new (THE STILL, v0.21.8).

        Clear ends a thread; compress distills it and CONTINUES. In order:
        (1) the brain writes a faithful continuity summary of the thread;
        (2) the verbatim transcript is archived + palace-mined, identical to
        /new \u2014 nothing is lost, only the live window shrinks;
        (3) the thread is reseeded with the summary, so the next turn carries
        meaning at a fraction of the tokens. Costs exactly one brain call.
        Summarize FIRST, archive second: if the brain call fails, the
        conversation is left completely untouched."""
        messages = self.conversations.get(channel_id) or []
        if len(messages) < 4:
            return {"compressed": False,
                    "reason": "This conversation is still too short to distill "
                              "\u2014 nothing would be saved."}
        transcript = self._transcript_for_compress(messages)
        try:
            resp = await self.provider.complete(
                model=self.model, max_tokens=1500,
                system=[{"type": "text", "text": self._COMPRESS_SYSTEM}],
                tools=[],
                messages=[{"role": "user", "content":
                           "Distill this conversation:\n\n" + transcript}],
            )
            summary = "".join(getattr(b, "text", "") for b in resp.content
                              if getattr(b, "type", "") == "text").strip()
        except Exception as e:
            log.warning(f"compress_history: distillation call failed: {e}")
            return {"compressed": False,
                    "reason": f"The brain could not distill: {e}"}
        if not summary:
            return {"compressed": False,
                    "reason": "The brain returned an empty summary; "
                              "the conversation was left untouched."}
        archived = len(messages)
        try:
            from . import palace
            await palace.archive_conversation(channel_id, messages)
        except Exception as e:
            log.warning(f"Conversation archive failed on /compress: {e}")
        self._post_recovery_archive_tag.pop(channel_id, None)
        self._output_ceiling_streak.pop(channel_id, None)
        self.conversations[channel_id] = [
            {"role": "user", "content":
                "[SYSTEM:COMPRESS] The conversation so far was distilled at the "
                "user's request. The verbatim transcript is archived on this "
                "machine and palace-searchable. Carry this summary as your "
                "working memory of it and continue naturally:\n\n" + summary},
            {"role": "assistant", "content":
                "Understood \u2014 I hold the distilled thread and we continue "
                "from here."},
        ]
        return {"compressed": True, "archived_messages": archived,
                "summary_chars": len(summary)}

    async def pop_and_archive_history(self, channel_id: str = "default") -> int:
        """Archive the channel's conversation to the palace, then clear it.

        Used by Discord `/new` / `!new` / `!clear`. Returns the number of
        messages archived (0 if the channel was already empty). The archive is
        awaited, but a failure is logged, never raised. Without mempalace the
        history is still cleared, just not archived.
        """
        messages = self.conversations.pop(channel_id, None)
        # Clear per-channel transient state alongside the history.
        self._reset_channel_state(channel_id)
        if not messages:
            return 0
        try:
            from . import palace
            await palace.archive_conversation(channel_id, messages)
        except Exception as e:
            log.warning(f"Conversation archive failed on /new: {e}")
        return len(messages)


# Backwards-compatibility alias (class renamed to MindAgent in v1.28.169-mind).
GaladrielAgent = MindAgent
