"""The provider table — one source of truth for provider slots.

docs/SPEC_provider_slots.md §2. Pure Python, stdlib only. The built-in
(PINNED) slots live here; Aedelsten's catalogue is read through ``fetch`` and
cached beside the .env as ``aedelsten-providers.json`` so the body still knows
its slots offline. Nothing here ever raises.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path

# ── The pinned table ────────────────────────────────────────────────────────

_THINKING_TIMEOUT = {"read_s": 600.0, "connect_s": 10.0,
                     "drone_read_s": 300.0, "max_retries": 2}
_FAST_TIMEOUT = {"read_s": 360.0, "connect_s": 10.0,
                 "drone_read_s": 300.0, "max_retries": 2}

PINNED = (
    {"slot": "anthropic", "label": "Anthropic", "dialect": "anthropic",
     "base_url": "https://api.anthropic.com", "key_prefix": ("sk-ant-",),
     "timeout": dict(_THINKING_TIMEOUT)},
    {"slot": "gemini", "label": "Google", "dialect": "gemini",
     "base_url": "https://generativelanguage.googleapis.com/v1beta",
     "key_prefix": ("AIza",), "timeout": dict(_THINKING_TIMEOUT)},
    {"slot": "openai", "label": "OpenAI", "dialect": "openai",
     "base_url": "https://api.openai.com/v1", "key_prefix": ("sk-",),
     "timeout": dict(_THINKING_TIMEOUT)},
    {"slot": "mistral", "label": "Mistral", "dialect": "openai",
     "base_url": "https://api.mistral.ai/v1", "key_prefix": (),
     "timeout": dict(_FAST_TIMEOUT)},
    {"slot": "berget", "label": "Berget", "dialect": "openai",
     "base_url": "https://api.berget.ai/v1", "key_prefix": (),
     "timeout": dict(_FAST_TIMEOUT)},
    {"slot": "nebius", "label": "Nebius", "dialect": "openai",
     "base_url": "https://api.studio.nebius.ai/v1", "key_prefix": (),
     "timeout": dict(_FAST_TIMEOUT)},
)

# The body's own slots — never from a catalogue.
BODY_ONLY = ("local", "custom")

# Ground slots: opened by the machine's cloud identity, not a pasted key
# (docs/SPEC_ground.md). Never listed as key slots; a ring record holds only
# the picked model and where to reach it.
GROUND = ("bedrock", "azure", "vertex")

_CACHE_NAME = "aedelsten-providers.json"
_MISS_NAME = "aedelsten-providers.miss"
_MISS_MAX_AGE = 10 * 60
_DIALECTS = {"anthropic", "gemini", "openai"}
_SLOT_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_RESERVED = {"local", "custom", "discord", "aedk", "edge", "elevenlabs",
             "firecrawl", "tavily"}
_CACHE_MAX_AGE = 6 * 3600


def env_names(slot: str) -> tuple[str, str, str]:
    """(key_var, model_var, base_var) for a provider slot — one rule for all."""
    up = slot.upper()
    return (up + "_API_KEY", up + "_MODEL", up + "_BASE_URL")


def from_aedelsten(payload) -> list[dict]:
    """Map a ``/v1/providers`` payload to table rows. Malformed → ``[]``."""
    try:
        providers = payload.get("providers")
    except AttributeError:
        return []
    if not isinstance(providers, list):
        return []
    rows = []
    for p in providers:
        if not isinstance(p, dict):
            continue
        if not p.get("connectable"):
            continue
        if p.get("auth") != "api_key":
            continue
        dialect = p.get("dialect")
        if dialect not in _DIALECTS:
            continue
        slot = p.get("slot")
        if not isinstance(slot, str) or not _SLOT_RE.match(slot):
            continue
        if slot in _RESERVED:
            continue
        base_url = p.get("base_url")
        if dialect == "openai" and not (isinstance(base_url, str)
                                        and base_url.startswith("https://")):
            continue
        prefix = p.get("key_prefix")
        if not isinstance(prefix, (list, tuple)):
            prefix = ()
        rows.append(_with_timeout({
            "slot": slot,
            "label": p.get("display_name") or slot,
            "dialect": dialect,
            "base_url": base_url,
            "key_prefix": tuple(prefix),
        }, p.get("timeout")))
    return rows


def _with_timeout(row: dict, raw) -> dict:
    """Attach a normalized ``timeout`` policy dict to ``row`` when the incoming
    Aedelsten payload carries one. Malformed fields are dropped individually —
    this must never raise on a bad catalogue."""
    if not isinstance(raw, dict):
        return row
    norm = {}
    for key in ("read_s", "connect_s", "drone_read_s"):
        try:
            norm[key] = float(raw[key])
        except (KeyError, TypeError, ValueError):
            continue
    try:
        norm["max_retries"] = int(raw["max_retries"])
    except (KeyError, TypeError, ValueError):
        pass
    if norm:
        row["timeout"] = norm
    return row


def _cache_dir(dotenv_path):
    """The directory the cache lives in, or None when there is no .env."""
    if dotenv_path is not None:
        return Path(dotenv_path).resolve().parent
    env = os.environ.get("AEDELGARD_DOTENV")
    if env:
        return Path(env).resolve().parent
    return None


def _cache_path(dotenv_path):
    d = _cache_dir(dotenv_path)
    return (d / _CACHE_NAME) if d is not None else None


def _default_fetch():
    from harness import aedelsten
    import urllib.request
    url = aedelsten.base_url().rstrip("/") + "/providers"
    with urllib.request.urlopen(url, timeout=4) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _read_cache(dotenv_path) -> list[dict]:
    path = _cache_path(dotenv_path)
    if path is None or not path.exists():
        return []
    try:
        return from_aedelsten(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def _write_cache(dotenv_path, payload) -> None:
    path = _cache_path(dotenv_path)
    if path is None or not isinstance(payload, dict):
        return
    # Serialize before touching the filesystem: a bad payload must leave the
    # previous cache untouched.
    try:
        data = json.dumps(payload, indent=2)
    except (TypeError, ValueError):
        return
    tmp_path = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    except OSError:
        pass
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _miss_path(dotenv_path):
    d = _cache_dir(dotenv_path)
    return (d / _MISS_NAME) if d is not None else None


def _miss_is_fresh(dotenv_path) -> bool:
    path = _miss_path(dotenv_path)
    if path is None or not path.exists():
        return False
    try:
        return (time.time() - path.stat().st_mtime) < _MISS_MAX_AGE
    except OSError:
        return False


def _touch_miss(dotenv_path) -> None:
    path = _miss_path(dotenv_path)
    if path is None:
        return
    try:
        path.touch()
    except OSError:
        pass


def _clear_miss(dotenv_path) -> None:
    path = _miss_path(dotenv_path)
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def slots(dotenv_path=None, *, fetch=None) -> tuple[str, ...]:
    """PINNED slots, then Aedelsten's extra openai rows, then BODY_ONLY.

    Aedelsten's list is read through ``fetch`` (default: GET
    ``{aedelsten.base_url()}/providers``, 4 s timeout) and cached beside the
    .env. Offline → the cache → PINNED only. Never raises.
    """
    pinned = tuple(r["slot"] for r in PINNED)
    extra: list[str] = []
    if fetch is not None:
        try:
            payload = fetch()
            rows = from_aedelsten(payload)
            if rows:
                _write_cache(dotenv_path, payload)
            else:
                rows = _read_cache(dotenv_path)
        except Exception:
            rows = _read_cache(dotenv_path)
    else:
        path = _cache_path(dotenv_path)
        if path is None:
            # No .env directory at all: never touch the network.
            rows = []
        elif path.exists() and (time.time() - path.stat().st_mtime) < _CACHE_MAX_AGE:
            rows = _read_cache(dotenv_path)
        elif _miss_is_fresh(dotenv_path):
            # A recent failed/empty fetch: back off, use the cache.
            rows = _read_cache(dotenv_path)
        else:
            try:
                payload = _default_fetch()
                rows = from_aedelsten(payload)
                if rows:
                    _write_cache(dotenv_path, payload)
                    _clear_miss(dotenv_path)
                else:
                    _touch_miss(dotenv_path)
                    rows = _read_cache(dotenv_path)
            except Exception:
                _touch_miss(dotenv_path)
                rows = _read_cache(dotenv_path)
    for r in rows:
        if r["dialect"] == "openai" and r["slot"] not in pinned and r["slot"] not in extra:
            extra.append(r["slot"])
    return pinned + tuple(extra) + BODY_ONLY


def row(slot: str, dotenv_path=None) -> dict | None:
    """The table row for a slot (pinned first, then the cached Aedelsten rows)."""
    for r in PINNED:
        if r["slot"] == slot:
            return r
    for r in _read_cache(dotenv_path):
        if r["slot"] == slot:
            return r
    return None


# ── Timeout policy (Aedelsten-governed) ─────────────────────────────────────

_CATALOGUE_NAME = "aedelsten-catalogue.json"

_THINKING_SLOTS = ("anthropic", "gemini", "google", "openai")
_REASONING_TIERS = ("flagship", "reasoning")


def _default_timeout_policy(slot: str) -> dict:
    return {
        "read_s": 600.0 if slot in _THINKING_SLOTS else 360.0,
        "connect_s": 10.0,
        "drone_read_s": 300.0,
        "max_retries": 2,
    }


def _catalogue_path(dotenv_path):
    d = _cache_dir(dotenv_path)
    return (d / _CATALOGUE_NAME) if d is not None else None


def reasoning_for(slot: str, model: str, dotenv_path=None) -> dict:
    """The normalized reasoning contract for one provider slot and model.

    The catalogue is re-read on every lookup (like the timeout path), matched on
    the exact requested provider *and* model — by ``id`` or ``name`` — and the
    matched row is normalized through ``harness.reasoning_contract.normalize``.
    A missing/malformed file, a bad schema, or no match is unknown
    (``normalize({})``), never a stale or substituted provider's contract.
    """
    from harness.reasoning_contract import normalize
    path = _catalogue_path(dotenv_path)
    if path is not None and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        models = data.get("models") if isinstance(data, dict) else None
        if isinstance(models, list):
            for entry in models:
                if not isinstance(entry, dict):
                    continue
                if entry.get("provider") != slot:
                    continue
                if entry.get("id") != model and entry.get("name") != model:
                    continue
                return normalize(entry)
    return normalize({})


def _model_is_thinking(entry: dict) -> bool:
    features = entry.get("features") or []
    if isinstance(features, (list, tuple)) and (
            "thinking" in features or "reasoning" in features):
        return True
    if entry.get("tier") in _REASONING_TIERS:
        return True
    ladder = entry.get("cost_ladder")
    if isinstance(ladder, dict) and ladder.get("supports_reasoning"):
        return True
    return False


def timeout_for(slot: str, model: str | None = None, dotenv_path=None) -> dict:
    """The timeout policy for one provider slot (and, optionally, one model).

    The PINNED rows carry a ``timeout`` dict; the cached Aedelsten
    ``/v1/providers`` rows may override it entirely (a provider that told us its
    own limits wins). A thinking/reasoning model on a fast provider is then
    bumped to at least a 600s read window. Never raises — a bad catalogue or a
    missing cache just leaves the default policy in place.
    """
    policy = _default_timeout_policy(slot)
    try:
        pinned_cfg = None
        for r in PINNED:
            if r.get("slot") == slot and isinstance(r.get("timeout"), dict):
                pinned_cfg = r["timeout"]
                break
        if pinned_cfg:
            policy.update(pinned_cfg)
        for r in _read_cache(dotenv_path):
            if r.get("slot") == slot and isinstance(r.get("timeout"), dict):
                policy.update(r["timeout"])
                break
        if model:
            _apply_model_reasoning(policy, model, dotenv_path)
    except Exception:
        pass
    return policy


def _apply_model_reasoning(policy: dict, model: str, dotenv_path) -> None:
    path = _catalogue_path(dotenv_path)
    if path is None or not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return
    for entry in models:
        if not isinstance(entry, dict):
            continue
        if entry.get("id") != model and entry.get("name") != model:
            continue
        if _model_is_thinking(entry):
            policy["read_s"] = max(policy.get("read_s", 0.0), 600.0)
        return
