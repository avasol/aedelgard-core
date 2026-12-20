"""THE WORKER DRONE — slice 1: setup core (docs/SPEC_drone.md).

Pure functions; network and sandbox probes are injected. Keys never transit
chat: candidates and reports reference a SLOT, never a key value.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time

from . import provider_table

__all__ = [
    "KeyRejected",
    "ProviderNotConfigured",
    "require_base_url",
    "sandbox_policy",
    "drone_candidates",
    "onboard",
    "QualificationStore",
    "dispatch_allowed",
    "credential_ready",
]

# The provider table is the one source of truth for slots (SPEC_provider_slots).
_table_row = provider_table.row

# Slots that carry a key directly.
_KEY_SLOTS = ("custom", "openai", "gemini", "anthropic", "berget", "mistral", "nebius")
# Slots that carry an endpoint instead of a key.
_ENDPOINT_SLOTS = ("local",)

# Default endpoints for doors that ship with a known base URL.
_DOOR_DEFAULTS = {
    "berget": "https://api.berget.ai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "local": "http://localhost:11434/v1",
}

# Wire dialect spoken by each slot.
_DIALECT = {
    "openai": "openai",
    "gemini": "gemini",
    "anthropic": "anthropic",
    "berget": "openai",
    "mistral": "openai",
    "custom": "openai",
    "local": "openai",
}


class KeyRejected(Exception):
    """The provider refused the key (e.g. 401)."""


class ProviderNotConfigured(Exception):
    """A provider slot has no base URL configured (a configuration fault)."""

    def __init__(self, slot):
        self.slot = slot
        super().__init__(f"provider slot {slot!r} has no base URL configured")


def require_base_url(slot, url):
    """Return ``url`` when truthy, else raise ``ProviderNotConfigured(slot)``."""
    if url:
        return url
    raise ProviderNotConfigured(slot)


def sandbox_policy(platform: str, which=shutil.which, exists=os.path.exists,
                   appcontainer=None) -> dict:
    """Decide whether an OS sandbox is available on ``platform``.

    There is never an unsandboxed kind: if no sandbox is available the policy
    is unavailable and dispatch must be refused.
    """
    plat = (platform or "").lower()
    if appcontainer is None:
        from . import drone_win
        appcontainer = drone_win.appcontainer_supported

    if plat.startswith("linux"):
        if which("bwrap"):
            return {"available": True, "kind": "bwrap", "reason": "", "remedy": ""}
        return {
            "available": False,
            "kind": None,
            "reason": "no_sandbox_linux",
            "remedy": "Install bubblewrap (bwrap) to sandbox drone code.",
        }

    if plat == "darwin":
        if exists("/usr/bin/sandbox-exec"):
            return {"available": True, "kind": "sandbox-exec", "reason": "", "remedy": ""}
        return {
            "available": False,
            "kind": None,
            "reason": "no_sandbox_macos",
            "remedy": "Install /usr/bin/sandbox-exec (macOS sandbox) to sandbox drone code.",
        }

    if plat.startswith("win"):
        if appcontainer():
            return {"available": True, "kind": "appcontainer", "reason": "", "remedy": ""}
        return {
            "available": False,
            "kind": None,
            "reason": "no_sandbox_windows",
            "remedy": "Windows 10 or later is needed for the AppContainer sandbox.",
        }

    if plat == "cygwin":
        return {
            "available": False,
            "kind": None,
            "reason": "no_sandbox_windows",
            "remedy": "An AppContainer sandbox is pending; dispatch is refused until it ships.",
        }

    return {
        "available": False,
        "kind": None,
        "reason": "no_sandbox_unsupported",
        "remedy": "No sandbox is available on this platform; dispatch is refused.",
    }


def credential_ready(slot: str, entry) -> bool:
    """Can this ring entry drive a drone? A key for keyed slots; the keyless
    local slot needs only its endpoint or model (it borrows no key)."""
    if not isinstance(entry, dict):
        return False
    if slot in _ENDPOINT_SLOTS:
        return bool(entry.get("base_url") or entry.get("model"))
    return bool(entry.get("key"))


def _attached(slot: str, entry) -> bool:
    if not isinstance(entry, dict):
        return False
    if slot in _KEY_SLOTS:
        return bool(entry.get("key"))
    if slot in _ENDPOINT_SLOTS:
        return bool(entry.get("base_url") or entry.get("model"))
    return False


def drone_candidates(ring: dict, aedk_present: bool) -> list:
    """List drone candidates from the /keys ring. Never carries key values."""
    ring = ring if isinstance(ring, dict) else {}
    out = []
    seen = set()
    for slot in _KEY_SLOTS + _ENDPOINT_SLOTS:
        entry = ring.get(slot)
        if not _attached(slot, entry):
            continue
        seen.add(slot)
        cand = {
            "source": slot,
            "available": True,
            "sees_code_in_transit": False,
            "dialect": _DIALECT.get(slot, "openai"),
        }
        if slot in _ENDPOINT_SLOTS or slot == "custom":
            base_url = entry.get("base_url")
            if base_url:
                cand["base_url"] = base_url
        else:
            row = _table_row(slot)
            default = _DOOR_DEFAULTS.get(slot) or (row or {}).get("base_url")
            base_url = entry.get("base_url") or default
            if base_url:
                cand["base_url"] = base_url
        out.append(cand)

    # Any other attached ring slot that the provider table knows about.
    for slot, entry in ring.items():
        if slot in seen or not isinstance(entry, dict) or not entry.get("key"):
            continue
        row = _table_row(slot)
        if not row:
            continue
        cand = {
            "source": slot,
            "available": True,
            "sees_code_in_transit": False,
            "dialect": row.get("dialect") or _DIALECT.get(slot, "openai"),
        }
        base_url = entry.get("base_url") or row.get("base_url")
        if base_url:
            cand["base_url"] = base_url
        out.append(cand)

    if aedk_present:
        out.append({
            "source": "broker",
            "available": False,
            "reason": "broker_drone_not_offered",
            "sees_code_in_transit": True,
        })
    return out


def _check(name: str, status: str, detail: str = "") -> dict:
    return {"name": name, "status": status, "detail": detail}


def onboard(candidate, model, *, key_present, list_models, probe_tool_call,
            sandbox, run_trial=None) -> dict:
    """Run the onboarding gates in order, stopping at the first failure."""
    checks = []

    def fail(name, remedy, trial="not_run"):
        return {"ok": False, "failed": name, "remedy": remedy, "trial": trial, "checks": checks}

    # candidate_available is only recorded when it FAILS.
    if not candidate.get("available", False):
        return fail("candidate_available", candidate.get("reason", "candidate_unavailable"))

    if not key_present:
        checks.append(_check("key_present", "fail"))
        return fail("key_present", "Add a key for this slot on the /keys page.")
    checks.append(_check("key_present", "ok"))

    try:
        models = list_models()
    except KeyRejected:
        checks.append(_check("key_accepted", "fail"))
        return fail("key_accepted", "The provider rejected this key; replace it on the /keys page.")
    except ProviderNotConfigured:
        checks.append(_check("key_accepted", "fail"))
        return fail("key_accepted", "This provider has no base URL configured; check the provider table and the /keys page.")
    except Exception:
        checks.append(_check("key_accepted", "fail"))
        return fail("key_accepted", "Could not reach the provider (network error); check connectivity and retry.")
    checks.append(_check("key_accepted", "ok"))

    if model not in (models or []):
        checks.append(_check("model_listed", "fail"))
        return fail("model_listed", "The model is not listed by the provider; pick a listed model.")
    checks.append(_check("model_listed", "ok"))

    try:
        tool_ok = probe_tool_call(model) is True
    except Exception:
        tool_ok = False
    if not tool_ok:
        checks.append(_check("tool_calls", "fail"))
        return fail("tool_calls", "The model did not produce a well-formed tool call.")
    checks.append(_check("tool_calls", "ok"))

    if not sandbox.get("available", False):
        checks.append(_check("sandbox_ready", "fail"))
        return fail("sandbox_ready", sandbox.get("remedy", ""))
    checks.append(_check("sandbox_ready", "ok"))

    if run_trial is None:
        return {"ok": True, "failed": None, "remedy": "", "trial": "skipped", "checks": checks}

    result = run_trial(model) or {}
    if result.get("verdict") == "pass":
        checks.append(_check("trial", "ok"))
        return {"ok": True, "failed": None, "remedy": "", "trial": "pass", "checks": checks}

    checks.append(_check("trial", "fail"))
    return {"ok": False, "failed": "trial", "remedy": "The trial job did not pass.",
            "trial": "fail", "checks": checks}


class QualificationStore:
    """Persist drone qualifications and the selected drone. Never stores keys."""

    def __init__(self, path):
        self.path = str(path)
        self._state = self._load()

    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return {"selected": None, "qualifications": {}}
        if not isinstance(data, dict):
            return {"selected": None, "qualifications": {}}
        quals = data.get("qualifications")
        if not isinstance(quals, dict):
            quals = {}
        selected = data.get("selected")
        if not isinstance(selected, dict):
            selected = None
        return {"selected": selected, "qualifications": quals}

    def _save(self) -> None:
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".drone-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._state, fh, indent=2, sort_keys=True)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def _key(source, model) -> str:
        return f"{source}\x00{model}"

    def select(self, source, model) -> None:
        self._state["selected"] = {"source": source, "model": model}
        self._save()

    def selected(self):
        sel = self._state.get("selected")
        if not isinstance(sel, dict):
            return None
        return {"source": sel.get("source"), "model": sel.get("model")}

    def record(self, source, model, report) -> None:
        report = report or {}
        checks = {}
        for c in report.get("checks", []) or []:
            if isinstance(c, dict) and "name" in c:
                checks[c["name"]] = c.get("status")
        entry = {
            "ok": bool(report.get("ok")),
            "failed": report.get("failed"),
            "trial": report.get("trial"),
            "timestamp": time.time(),
            "checks": checks,
        }
        self._state.setdefault("qualifications", {})[self._key(source, model)] = entry
        self._save()

    def is_qualified(self, source, model) -> bool:
        entry = self._state.get("qualifications", {}).get(self._key(source, model))
        return bool(isinstance(entry, dict) and entry.get("ok"))


def dispatch_allowed(store, source, model, sandbox):
    """Dispatch needs both a qualified model and an available sandbox."""
    if not store.is_qualified(source, model):
        return (False, "model_unqualified")
    if not sandbox.get("available", False):
        return (False, sandbox.get("reason", "no_sandbox"))
    return (True, "")
