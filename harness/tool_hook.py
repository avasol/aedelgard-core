"""W2 — The Tool-Act Hook (`docs/SPEC_tool_hook.md`).

Single choke point for external witness authorization (`before_tool`) and
post-act audit reporting (`after_tool`).

The hook is configured from *outside* the mind directory (env vars, an
out-of-process HTTP gate, or a read-only config file) and, once initialized
with ``lock=True``, is held in a frozen snapshot so nothing that happens later
inside the body — ``os.environ`` mutation, ``.env`` writes, ``sys.modules``
poking, ``write_file``/``run_shell``/``toolshed``/extensions — can disable,
replace, or re-target it.
"""

from __future__ import annotations

import asyncio
import contextvars
import importlib
import inspect
import json
import logging
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

TOOL_HOOK_ABI = 1

log = logging.getLogger(__name__)

_IN_HOOK: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "_IN_TOOL_HOOK", default=False
)

_DEFAULT_TIMEOUT_S = 5.0
_POLICY_CLOSED = "closed"
_POLICY_OPEN = "open"
_SHELL_TOOLS = ("run_shell", "run_command")
_MIN_TIMEOUT_S = 0.001


# ── Public surface ───────────────────────────────────────────────────────────


def in_tool_hook() -> bool:
    """True while the body is *inside* the choke point (prevents double wraps)."""
    return bool(_IN_HOOK.get())


def _reset_for_testing() -> None:
    """Drop the sealed snapshot and the re-entry flag (tests / fresh boot only)."""
    global _STATE
    _STATE = _HookState()
    _IN_HOOK.set(False)


def normalize_origin(origin: str | None, channel_id: str | None = None) -> str:
    """Map a turn context to a canonical ``act["origin"]`` (SPEC §2)."""
    chan = str(channel_id or "").strip().lower()
    org = str(origin or "").strip().lower()
    for prefix, value in (
        ("reflection", "reflection"),
        ("heartbeat", "heartbeat"),
        ("routine", "routine"),
        ("wake", "wake"),
        ("morning", "routine"),
        ("goodnight", "routine"),
        ("job_watcher", "drone"),
        ("drone", "drone"),
    ):
        if chan == prefix or chan.startswith(prefix):
            return value
    if org == "extension":
        return "extension"
    if org == "system":
        return "routine"
    if org == "user":
        return "holder_turn"
    return "holder_turn"


def status_dict() -> dict[str, Any]:
    """Health/readiness view of the hook (consumed by `/healthz`)."""
    state = _STATE
    if state.error:
        status = "error"
    elif state.active:
        status = "active"
    else:
        status = "disabled"
    return {
        "abi": TOOL_HOOK_ABI,
        "active": state.active,
        "required": state.required,
        "locked": state.locked,
        "status": status,
        "error": state.error,
        "source": state.source,
        "timeout_s": state.timeout_s,
    }


# ── Sealed configuration snapshot ────────────────────────────────────────────


@dataclass(frozen=True)
class _HookState:
    """Immutable snapshot of hook configuration, taken once at init."""

    hook: Any = None
    gate: Any = None
    required: bool = False
    locked: bool = False
    error: str | None = None
    timeout_s: float = _DEFAULT_TIMEOUT_S
    open_tools: frozenset[str] = field(default_factory=frozenset)
    protected: tuple[str, ...] = ()
    data_root: str | None = None
    source: str | None = None

    @property
    def active(self) -> bool:
        return self.hook is not None or self.gate is not None

    @property
    def refusal(self) -> str | None:
        """Reason every tool must refuse to run (required mode, hook missing)."""
        if self.required and self.error:
            return self.error
        return None


_STATE = _HookState()


@dataclass(frozen=True)
class _Decision:
    """A normalized `before_tool` answer (or a failure class)."""

    decision: str | None = None
    message: str | None = None
    failure: str | None = None


_NO_HOOK = _Decision(decision="allow")


# ── Init: read configuration from outside the mind ───────────────────────────


def init_tool_hook(data_root: Path | str | None = None, *, lock: bool = False) -> dict[str, Any]:
    """Read the out-of-mind configuration once and (optionally) seal it.

    A locked snapshot can never be re-initialized: later calls are no-ops, so a
    runtime mutation of ``os.environ``/``.env`` cannot disable or re-target the
    hook (SPEC §3.4).
    """
    global _STATE
    if _STATE.locked:
        log.warning("tool_hook: init ignored — hook is locked and sealed")
        return status_dict()
    root = None if data_root is None else str(data_root)
    settings, error = _merge_config_file(_gather_settings(), root)
    _STATE = _build_state(settings, root, lock=lock, error=error)
    _log_init(_STATE)
    return status_dict()


def _log_init(state: _HookState) -> None:
    if state.error:
        log.error("tool_hook: load failed (%s) required=%s", state.error, state.required)
    elif state.active:
        log.info("tool_hook: active source=%s locked=%s", state.source, state.locked)
    else:
        log.debug("tool_hook: disabled (no hook configured)")


def _build_state(
    settings: dict[str, Any], data_root: str | None, *, lock: bool, error: str | None
) -> _HookState:
    hook = None
    gate = None
    source = None
    protected: set[str] = set()
    if error is None and settings.get("hook"):
        try:
            hook, hook_file = _load_hook(settings["hook"], settings.get("path"))
            source = settings["hook"]
            protected.update(p for p in (hook_file, settings.get("path")) if p)
        except Exception as exc:  # noqa: BLE001 - reported loudly below
            error = f"{exc.__class__.__name__}: {exc}"
    if error is None and hook is None and settings.get("gate_url"):
        gate = _HttpGate(
            settings["gate_url"],
            _gate_token(settings),
            settings.get("timeout") or _DEFAULT_TIMEOUT_S,
        )
        source = settings["gate_url"]
    if error is None and hook is None and gate is None and settings.get("required"):
        error = "RuntimeError: AEDELGARD_TOOL_HOOK_REQUIRED is set but no tool hook is configured"
    for extra in (settings.get("config_path"), settings.get("path")):
        if extra:
            protected.add(str(extra))
    return _HookState(
        hook=hook,
        gate=gate,
        required=bool(settings.get("required")),
        locked=bool(lock),
        error=error,
        timeout_s=_to_float(settings.get("timeout"), _DEFAULT_TIMEOUT_S),
        open_tools=frozenset(settings.get("open_tools") or ()),
        protected=tuple(sorted(protected)),
        data_root=data_root,
        source=source,
    )


def _gather_settings() -> dict[str, Any]:
    env = os.environ
    return {
        "hook": env.get("AEDELGARD_TOOL_HOOK") or None,
        "path": env.get("AEDELGARD_TOOL_HOOK_PATH") or None,
        "gate_url": env.get("AEDELGARD_TOOL_GATE_URL") or None,
        "token_env": env.get("AEDELGARD_TOOL_GATE_TOKEN_ENV") or "AEDELGARD_TOOL_GATE_TOKEN",
        "required": _truthy(env.get("AEDELGARD_TOOL_HOOK_REQUIRED")),
        "timeout": _to_float(env.get("AEDELGARD_TOOL_HOOK_TIMEOUT_S"), _DEFAULT_TIMEOUT_S),
        "open_tools": _split_csv(env.get("AEDELGARD_TOOL_HOOK_OPEN_TOOLS")),
        "config_path": env.get("AEDELGARD_TOOL_HOOK_CONFIG") or None,
        "configured": bool(env.get("AEDELGARD_TOOL_HOOK") or env.get("AEDELGARD_TOOL_GATE_URL")),
    }


def _merge_config_file(settings: dict[str, Any], data_root: str | None) -> tuple[dict[str, Any], str | None]:
    """Layer a read-only JSON config file under the environment (env wins)."""
    raw = settings.get("config_path")
    if not raw:
        return settings, None
    path = Path(raw)
    if data_root and _match_protected_path((str(data_root),), str(path)):
        return settings, f"PermissionError: tool hook config {path} must live outside {data_root}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - surfaced as a loud load error
        return settings, f"{exc.__class__.__name__}: {exc}"
    if not isinstance(data, dict):
        return settings, "TypeError: tool hook config must be a JSON object"
    merged = dict(settings)
    for key, cfg_key in (
        ("hook", "hook"),
        ("path", "path"),
        ("gate_url", "gate_url"),
        ("token_env", "token_env"),
    ):
        if not merged.get(key) and data.get(cfg_key):
            merged[key] = data[cfg_key]
    if not merged.get("required") and data.get("required") is not None:
        merged["required"] = _truthy(data.get("required"))
    if data.get("timeout_s") is not None and not os.environ.get("AEDELGARD_TOOL_HOOK_TIMEOUT_S"):
        merged["timeout"] = _to_float(data.get("timeout_s"), _DEFAULT_TIMEOUT_S)
    if data.get("open_tools") and not merged.get("open_tools"):
        merged["open_tools"] = _split_csv(data.get("open_tools"))
    merged["configured"] = bool(merged.get("hook") or merged.get("gate_url"))
    return merged, None


def _load_hook(ref: str, hook_path: str | None) -> tuple[Any, str | None]:
    """Import ``module:object`` from outside the mind and bind its hook object."""
    module_name, _, attr = str(ref).partition(":")
    module_name = module_name.strip()
    if not module_name:
        raise ValueError("AEDELGARD_TOOL_HOOK must be 'module:object'")
    inserted = False
    if hook_path and hook_path not in sys.path:
        sys.path.insert(0, str(hook_path))
        inserted = True
    try:
        module = importlib.import_module(module_name)
    finally:
        if inserted:
            try:
                sys.path.remove(str(hook_path))
            except ValueError:
                pass
    return _resolve_hook(module, (attr or "HOOK").strip()), getattr(module, "__file__", None)


def _resolve_hook(module: Any, attr: str) -> Any:
    obj: Any = module
    for part in attr.split("."):
        if not part:
            continue
        obj = getattr(obj, part)
    if obj is None:
        raise ValueError(f"hook object {attr!r} is None")
    if hasattr(obj, "before_tool"):
        return obj
    if callable(obj):
        made = obj()
        if hasattr(made, "before_tool"):
            return made
    raise TypeError(f"hook object {attr!r} must provide before_tool/after_tool")


# ── Small value helpers ──────────────────────────────────────────────────────


def _truthy(value: Any) -> bool:
    return str(value if value is not None else "").strip().lower() in ("1", "true", "yes", "on")


def _to_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else _MIN_TIMEOUT_S


def _split_csv(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set, frozenset)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def _gate_token(settings: dict[str, Any]) -> str | None:
    name = settings.get("token_env") or "AEDELGARD_TOOL_GATE_TOKEN"
    return os.environ.get(str(name)) or None


# ── Out-of-process HTTP gate ─────────────────────────────────────────────────


class _HttpGate:
    """`before_tool`/`after_tool` spoken to an external gate over HTTP(S)."""

    def __init__(self, url: str, token: str | None, timeout_s: float):
        self.url = url
        self.token = token
        self.timeout_s = timeout_s

    async def before_tool(self, act: dict[str, Any]) -> Any:
        return await self._post({"phase": "before_tool", "abi": TOOL_HOOK_ABI, "act": act})

    async def after_tool(self, act_id: str, result: dict[str, Any]) -> Any:
        return await self._post(
            {"phase": "after_tool", "abi": TOOL_HOOK_ABI, "act_id": act_id, "result": result}
        )

    async def _post(self, payload: dict[str, Any]) -> Any:
        raw = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        body = await asyncio.to_thread(_http_post, self.url, raw, headers, self.timeout_s)
        return json.loads(body.decode("utf-8") or "{}")


def _http_post(url: str, raw: bytes, headers: dict[str, str], timeout_s: float) -> bytes:
    request = urllib.request.Request(url, data=raw, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        return response.read()


# ── Failure classes, policies, tamper protection ─────────────────────────────


def _failure_class(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP_{exc.code}"
    return exc.__class__.__name__


def _policy_for(state: _HookState, tool_name: str) -> str:
    hook = state.hook
    if hook is not None:
        policy = getattr(hook, "failure_policy", None)
        if callable(policy):
            try:
                return _POLICY_OPEN if str(policy(tool_name)).strip().lower() == _POLICY_OPEN else _POLICY_CLOSED
            except Exception:  # noqa: BLE001 - a broken policy falls back to closed
                return _POLICY_CLOSED
        if isinstance(policy, dict) and tool_name in policy:
            return _POLICY_OPEN if str(policy[tool_name]).strip().lower() == _POLICY_OPEN else _POLICY_CLOSED
        open_tools = getattr(hook, "open_tools", None)
        if open_tools is not None and tool_name in set(open_tools):
            return _POLICY_OPEN
    if tool_name in state.open_tools:
        return _POLICY_OPEN
    return _POLICY_CLOSED


def _absolute(path: str) -> str:
    try:
        return os.path.realpath(os.path.expanduser(str(path)))
    except Exception:  # noqa: BLE001 - unparsable paths are simply not protected
        return str(path)


def _match_protected_path(protected: tuple[str, ...], target: str) -> str | None:
    resolved = _absolute(target)
    for entry in protected:
        if not entry:
            continue
        root = _absolute(entry)
        if resolved == root or resolved.startswith(root + os.sep):
            return entry
    return None


def _match_protected_text(protected: tuple[str, ...], text: str) -> str | None:
    low = str(text).lower()
    for entry in protected:
        if entry and entry.lower() in low:
            return entry
    return None


def _protected_hit(state: _HookState, tool: str, args: dict[str, Any]) -> str | None:
    """Name of the protected path a mutating act targets, if any (SPEC §3.4)."""
    if not state.protected:
        return None
    if tool in ("write_file", "edit_file"):
        path = (args or {}).get("path")
        return _match_protected_path(state.protected, str(path)) if path else None
    if tool in _SHELL_TOOLS:
        command = str((args or {}).get("command") or "")
        if not command:
            return None
        hit = _match_protected_text(state.protected, command)
        if hit:
            return hit
        for token in re.split(r"""[\s;|&()<>'"]+""", command):
            if token and not token.startswith("-"):
                hit = _match_protected_path(state.protected, token)
                if hit:
                    return hit
    return None


# ── Calling the hook (dispatch, timeout, loud failure logging) ───────────────


async def _invoke(state: _HookState, phase: str, *args: Any) -> Any:
    target = state.hook if state.hook is not None else state.gate
    if target is None:
        raise RuntimeError("no tool hook configured")
    fn = getattr(target, phase, None)
    if fn is None:
        raise AttributeError(f"hook has no {phase}()")
    result = fn(*args)
    if inspect.isawaitable(result):
        result = await result
    return result


async def _call_before(state: _HookState, act: dict[str, Any]) -> _Decision:
    """Run `before_tool` under the time budget; never raises."""
    try:
        raw = await asyncio.wait_for(_invoke(state, "before_tool", act), timeout=state.timeout_s)
        decision, message = _parse_decision(raw)
        return _Decision(decision=decision, message=message)
    except asyncio.TimeoutError:
        return _before_failure(state, act, "TimeoutError", "timed out")
    except Exception as exc:  # noqa: BLE001 - loud log + per-tool policy instead
        return _before_failure(state, act, _failure_class(exc), str(exc))


def _before_failure(state: _HookState, act: dict[str, Any], failure: str, detail: str) -> _Decision:
    log.error(
        "tool_hook: before_tool failed class=%s tool=%s act_id=%s origin=%s detail=%s",
        failure, act.get("tool"), act.get("act_id"), act.get("origin"), detail,
    )
    return _Decision(failure=failure)


def _parse_decision(raw: Any) -> tuple[str, str | None]:
    """Normalize a hook decision (string, ``(decision, message)``, or dict)."""
    message: str | None = None
    if isinstance(raw, dict):
        decision = raw.get("decision")
        message = raw.get("message") or raw.get("reason")
    elif isinstance(raw, (tuple, list)) and raw:
        decision = raw[0]
        message = raw[1] if len(raw) > 1 else None
    else:
        decision = raw
    key = str(decision or "").strip().lower()
    if key in ("allow", "deny", "require_approval"):
        return key, (str(message) if message else None)
    raise ValueError(f"invalid before_tool decision {decision!r}")


async def _call_after(state: _HookState, act_id: str, result: dict[str, Any]) -> None:
    """Run `after_tool` exactly once; an audit failure is logged, never raised."""
    try:
        await asyncio.wait_for(_invoke(state, "after_tool", act_id, result), timeout=state.timeout_s)
    except asyncio.TimeoutError:
        log.error("tool_hook: after_tool failed class=TimeoutError act_id=%s", act_id)
    except Exception as exc:  # noqa: BLE001 - audit failure must not break the turn
        log.error(
            "tool_hook: after_tool failed class=%s act_id=%s detail=%s",
            _failure_class(exc), act_id, exc,
        )


# ── Execution helpers ────────────────────────────────────────────────────────


async def _execute(execute_fn: Callable | None) -> Any:
    """Run the body's own tool, flagged so nested calls are never re-wrapped."""
    if execute_fn is None:
        return ""
    token = _IN_HOOK.set(True)
    try:
        result = execute_fn()
        if inspect.isawaitable(result):
            result = await result
        return result
    finally:
        _IN_HOOK.reset(token)


def _measure(result: Any) -> dict[str, int]:
    try:
        size = len(str(result).encode("utf-8"))
    except Exception:  # noqa: BLE001 - unmeasurable output is reported as zero
        size = 0
    return {"output_bytes": size, "size": size}


async def _approval(
    before: _Decision, verdict: dict[str, Any], ask_approval: Callable | None
) -> tuple[bool, str]:
    """Resolve any approval demand (own gate or hook) — returns (ok, denial)."""
    needed = (
        verdict.get("decision") == "require_approval"
        or before.decision == "require_approval"
    )
    if not needed:
        return True, ""
    if ask_approval is None:
        return False, "[BLOCKED] Not run — approval was required but no approval surface answered."
    reason = before.message or verdict.get("reason") or ""
    try:
        outcome = ask_approval(reason)
        if inspect.isawaitable(outcome):
            outcome = await outcome
    except Exception as exc:  # noqa: BLE001 - a broken approval card must not run the tool
        log.error("tool_hook: approval surface failed class=%s detail=%s", _failure_class(exc), exc)
        return False, f"[BLOCKED] Not run — the approval surface failed ({_failure_class(exc)})."
    if isinstance(outcome, tuple):
        approved = bool(outcome[0])
        denial = str(outcome[1]) if len(outcome) > 1 else "[BLOCKED] Denied."
        return approved, denial
    approved = bool(outcome)
    return approved, "[BLOCKED] Denied — the user did not approve this act."


async def _failure_path(
    state: _HookState, act: dict[str, Any], report: dict[str, Any], execute_fn: Callable | None
) -> tuple[bool, Any]:
    """Witness failed: honor the per-tool failure policy (closed blocks, open runs)."""
    failure = report.get("failure_class") or "Error"
    if _policy_for(state, str(act.get("tool"))) == _POLICY_OPEN:
        result = await _execute(execute_fn)
        report.update(status="ok", blocked_by=None, error=None, **_measure(result))
        return True, result
    report.update(status="blocked", blocked_by="hook")
    return False, (
        f"[BLOCKED] Not run — the external tool witness failed ({failure}) and the "
        f"failure policy for `{act.get('tool')}` is closed."
    )


async def _decide_and_execute(
    state: _HookState,
    act: dict[str, Any],
    verdict: dict[str, Any],
    before: _Decision,
    ask_approval: Callable | None,
    execute_fn: Callable | None,
    report: dict[str, Any],
) -> tuple[bool, Any]:
    """Apply own-gate monotonicity, then the hook's decision, then run or block."""
    if verdict.get("decision") == "blocked":
        report.update(status="blocked", blocked_by="own_gate")
        return False, (verdict.get("reason")
                       or f"[BLOCKED] {act.get('tool')} was blocked by the body's own safety gate.")
    if before.failure:
        report["failure_class"] = before.failure
        return await _failure_path(state, act, report, execute_fn)
    if before.decision == "deny":
        report.update(status="blocked", blocked_by="hook")
        return False, (before.message
                       or f"[BLOCKED] Denied by the external tool witness: {act.get('tool')}")
    approved, denial = await _approval(before, verdict, ask_approval)
    if not approved:
        report.update(status="blocked", blocked_by="approval")
        return False, denial
    result = await _execute(execute_fn)
    report.update(status="ok", blocked_by=None, **_measure(result))
    return True, result


async def _run_hooked(
    state: _HookState,
    act: dict[str, Any],
    verdict: dict[str, Any],
    before: _Decision,
    ask_approval: Callable | None,
    execute_fn: Callable | None,
) -> tuple[bool, Any]:
    """Run one witnessed act, reporting `after_tool` exactly once in `finally`."""
    report: dict[str, Any] = {"status": "blocked", "output_bytes": 0, "size": 0, "blocked_by": "hook"}
    try:
        return await _decide_and_execute(state, act, verdict, before, ask_approval, execute_fn, report)
    except Exception as exc:
        report.update(status="error", blocked_by=None, error=_failure_class(exc))
        raise
    finally:
        await _call_after(state, act["act_id"], {
            "status": report["status"],
            "output_bytes": report.get("output_bytes", 0),
            "size": report.get("size", 0),
            "blocked_by": report.get("blocked_by"),
        })


async def _run_plain(
    verdict: dict[str, Any], ask_approval: Callable | None, execute_fn: Callable | None
) -> tuple[bool, Any]:
    """Stock body: no hook configured, behave exactly as before W2."""
    if verdict.get("decision") == "blocked":
        return False, verdict.get("reason") or "[BLOCKED] This act was blocked."
    approved, denial = await _approval(_NO_HOOK, verdict, ask_approval)
    if not approved:
        return False, denial
    return True, await _execute(execute_fn)


def _clean_verdict(own_verdict: dict[str, Any] | None) -> dict[str, Any]:
    verdict = dict(own_verdict or {})
    verdict.setdefault("decision", "allow")
    verdict.setdefault("tier", "green")
    verdict.setdefault("reason", None)
    return verdict


def _refusal_message(state: _HookState) -> str:
    return (
        f"[BLOCKED] No tool may run — the external tool witness is required "
        f"(AEDELGARD_TOOL_HOOK_REQUIRED=1) but unavailable: {state.refusal}."
    )


# ── The single choke point ───────────────────────────────────────────────────


async def run_with_tool_hook(
    *,
    tool: str,
    args: dict[str, Any] | None = None,
    turn_id: str | None = None,
    origin: str | None = None,
    channel_id: str | None = None,
    own_verdict: dict[str, Any] | None = None,
    ask_approval: Callable | None = None,
    execute_fn: Callable | None = None,
    data_root: Path | str | None = None,
) -> tuple[bool, Any]:
    """Every tool invocation in the body passes through here (SPEC §2).

    Returns ``(ran, result)``: ``ran`` is False when the act was blocked, and
    ``result`` is then the message the model receives as its tool result.
    """
    state = _STATE
    act_args = dict(args) if isinstance(args, dict) else {}
    verdict = _clean_verdict(own_verdict)
    tampered = _protected_hit(state, str(tool), act_args)
    if tampered:
        verdict = {"decision": "blocked", "tier": "deny",
                   "reason": f"[BLOCKED] Refused — {tool} targets protected tool-hook "
                             f"configuration ({tampered})."}
    if state.refusal:
        return False, _refusal_message(state)
    if not state.active:
        return await _run_plain(verdict, ask_approval, execute_fn)
    act = {
        "act_id": uuid.uuid4().hex,
        "tool": str(tool),
        "args": act_args,
        "turn_id": turn_id,
        "origin": normalize_origin(origin, channel_id),
        "own_verdict": dict(verdict),
    }
    before = await _call_before(state, act)
    return await _run_hooked(state, act, verdict, before, ask_approval, execute_fn)
