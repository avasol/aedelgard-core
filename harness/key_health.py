"""Key health — the last Test result per keyring slot (docs/SPEC_key_health.md §1).

Pure, no Flask. The store is ``<data_root>/key_health.json``, shaped
``{slot: {"status", "checked", "reason"}}`` with ``status`` in
``"ok" | "failed" | "unreachable"``. A key is NEVER written here.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .atomic_write import write_text_atomic

__all__ = ["load", "record", "clear", "status", "probe", "permission_only"]

_FILE = "key_health.json"

# Human names for the reason sentences.
_PROVIDERS = {
    "anthropic": "Anthropic",
    "gemini": "Google",
    "openai": "OpenAI",
    "mistral": "Mistral",
    "berget": "Berget",
    "nebius": "Nebius",
    "local": "Local",
    "custom": "Custom",
    "elevenlabs": "ElevenLabs",
    "firecrawl": "Firecrawl",
    "tavily": "Tavily",
    "discord": "Discord",
}

# Where to mint a fresh key, per slot (used in the "failed" sentence).
_MINT = {
    "anthropic": "Mint a new one at console.anthropic.com → API keys.",
    "gemini": "Mint a new one at aistudio.google.com → API keys.",
    "openai": "Mint a new one at platform.openai.com → API keys.",
    "mistral": "Mint a new one at console.mistral.ai → API keys.",
    "berget": "Mint a new one at berget.ai → API keys.",
    "nebius": "Mint a new one at studio.nebius.ai → API keys.",
    "local": "Check the local server's key and endpoint.",
    "custom": "Check the endpoint's key and base URL.",
    "elevenlabs": "Check it at elevenlabs.io → Profile → API keys.",
    "firecrawl": "Check it at firecrawl.dev → Dashboard → API Keys.",
    "tavily": "Check it at app.tavily.com → API Keys.",
    "discord": "Check it at discord.com/developers/applications.",
}

_DOOR_DEFAULTS = {
    "mistral": "https://api.mistral.ai/v1",
    "berget": "https://api.berget.ai/v1",
    "nebius": "https://api.studio.nebius.ai/v1",
}


def _path(root) -> Path:
    return Path(root) / _FILE


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read(root) -> dict | None:
    """The stored health map; ``{}`` when there is no file yet, ``None`` when
    a file exists but cannot be read (so a writer never saves that back)."""
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else {}


def load(root) -> dict:
    """The stored health map; missing or corrupt file → ``{}``."""
    return _read(root) or {}


def _write(root, data: dict) -> None:
    path = _path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, json.dumps(data, indent=2, sort_keys=True))
    except OSError:
        pass


def record(root, slot: str, status: str, reason: str = "") -> None:
    """Store the outcome of a test for ``slot`` (never the key itself)."""
    data = _read(root)
    if data is None:
        return
    data[slot] = {"status": status, "checked": _now(), "reason": reason}
    _write(root, data)


def clear(root, slot: str) -> None:
    """Forget a slot's health (a new key is untested)."""
    data = _read(root)
    if data and slot in data:
        del data[slot]
        _write(root, data)


def status(root, slot: str):
    """The stored status for ``slot``, or ``None``."""
    rec = load(root).get(slot)
    return rec.get("status") if isinstance(rec, dict) else None


def _spec(slot: str, entry: dict):
    """(method, url, headers, params) for the cheapest call that proves the key."""
    entry = entry or {}
    key = entry.get("key", "") or ""
    base = (entry.get("base_url") or "").rstrip("/")
    if slot == "anthropic":
        return ("GET", "https://api.anthropic.com/v1/models",
                {"x-api-key": key, "anthropic-version": "2023-06-01"}, None)
    if slot == "gemini":
        return ("GET", "https://generativelanguage.googleapis.com/v1beta/models",
                {}, {"key": key})
    if slot == "openai":
        return ("GET", "https://api.openai.com/v1/models",
                {"Authorization": f"Bearer {key}"}, None)
    if slot in ("mistral", "berget", "nebius", "local", "custom"):
        base = base or _DOOR_DEFAULTS.get(slot, "")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return ("GET", base.rstrip("/") + "/models", headers, None)
    if slot == "elevenlabs":
        return ("GET", "https://api.elevenlabs.io/v1/user",
                {"xi-api-key": key}, None)
    if slot == "firecrawl":
        return ("GET", "https://api.firecrawl.dev/v1/team/credit-usage",
                {"Authorization": f"Bearer {key}"}, None)
    if slot == "tavily":
        return ("POST", "https://api.tavily.com/search", {},
                {"api_key": key, "query": "ping"})
    if slot == "discord":
        return ("GET", "https://discord.com/api/v10/users/@me",
                {"Authorization": f"Bot {key}"}, None)
    # Any other slot known to the provider table: probe its row's base_url.
    from harness import provider_table
    row = provider_table.row(slot)
    if row is not None and row.get("dialect") == "openai":
        base = (base or row.get("base_url") or "").rstrip("/")
        if base:
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            return ("GET", base + "/models", headers, None)
    return None


def permission_only(resp) -> bool:
    """True iff a 401/403 body says the key is real but lacks a permission."""
    if resp.status_code not in (401, 403):
        return False
    try:
        body = resp.json()
    except Exception:
        return False
    if not isinstance(body, dict):
        return False
    detail = body.get("detail")
    return isinstance(detail, dict) and detail.get("status") == "missing_permissions"


def probe(slot: str, entry: dict, transport=None):
    """Prove a key with the cheapest call. Returns ``(status, reason)``."""
    import httpx

    spec = _spec(slot, entry)
    if spec is None:
        return ("unreachable", "No test for this key yet.")
    method, url, headers, params = spec
    provider = _PROVIDERS.get(slot)
    if provider is None:
        from harness import provider_table
        row = provider_table.row(slot)
        provider = (row.get("label") if row else None) or slot.title()
    try:
        with httpx.Client(transport=transport, timeout=10) as client:
            if method == "POST":
                resp = client.post(url, headers=headers, json=params)
            else:
                resp = client.get(url, headers=headers, params=params)
    except httpx.HTTPError:
        return ("unreachable", f"Could not reach {provider}.")
    code = resp.status_code
    if 200 <= code < 300:
        return ("ok", "")
    if code in (401, 403) and permission_only(resp):
        return ("ok", "")
    if code in (401, 403) or (slot == "gemini" and code == 400):
        hint = _MINT.get(slot, "Check the key and try again.")
        return ("failed", f"{provider} rejected that key (invalid or revoked). {hint}")
    return ("failed", f"{provider} answered HTTP {code}.")
