"""Body-side model discovery for Melious.

Sovereignty article, applied at the seam (2026-08-03):
the user's Melious key stays LOCAL. When it lands on /keys, the body
itself hits https://api.melious.ai/v1/models with that local key and
caches the response — Aedelsten never sees the key, never mediates the
discovery. Same pattern extends to any future OpenAI-compatible
sovereign provider.

Cache lives at ``<config_dir>/melious_models.json`` so it survives a
restart. Best-effort: any failure returns an empty list and logs a
warning — attaching a key must never be blocked by a flaky discovery.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger("aedelgard.melious_discovery")

MELIOUS_MODELS_URL = "https://api.melious.ai/v1/models"
CACHE_FILENAME = "melious_models.json"

# Model IDs Melious surfaces are open-weight IDs (deepseek-v3, gpt-oss-120b,
# qwen-2.5-72b, kimi-k2, glm-4.5, llama-3.3-70b, mistral-large, …). Tier
# inference is heuristic — Melious's public API doesn't ship a tier field,
# so we classify by name-shape. Wrong-but-close is fine; the aedelgard_note
# tells the human what they're picking.
def _infer_tier(mid: str) -> str:
    m = mid.lower()
    # Flagship-scale open-weight
    if any(k in m for k in ("kimi-k2", "deepseek-v3", "deepseek-r1",
                            "gpt-oss-120b", "llama-3.3-70b", "qwen-2.5-72b",
                            "mistral-large", "glm-4.6", "glm-4.5")):
        return "fast-flagship"
    # Reasoning-focused
    if "reasoner" in m or "-r1" in m or "-r-" in m:
        return "reasoning"
    # Small/fast
    if any(k in m for k in ("mini", "8b", "7b", "3b", "small", "voxtral")):
        return "fast"
    return "unclassified"


def _to_picker_dict(mid: str) -> dict:
    """Shape a Melious model id into the picker's expected schema —
    same fields as the catalogue loader emits, so downstream code
    (model_map, /api/model, the picker UI) treats it identically."""
    tier = _infer_tier(mid)
    return {
        "id": mid,
        "label": mid,
        "note": ("Melious — sovereign EU inference. "
                 "Append :speed / :price / :eco to bias routing.")[:100],
        "provider": "melious",
        "tier": tier,
        "cost_str": "EUR · per-token",
        "ctx_str": "128k ctx",  # most Melious open-weight IDs; will refine when the API surfaces it
        "key_env": "MELIOUS_API_KEY",
        "cost": {"input_per_1m": None, "output_per_1m": None,
                 "cached_input_per_1m": None, "cache_write_per_1m": None},
    }


def _cache_path(config_dir: str | Path) -> Path:
    return Path(config_dir) / CACHE_FILENAME


def load_cache(config_dir: str | Path) -> list[dict]:
    """Read the previously-discovered Melious catalogue, if any.

    Returns [] silently on any read / parse failure — the caller falls
    back to the empty picker for Melious, never to a crash."""
    p = _cache_path(config_dir)
    if not p.exists():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or "models" not in raw:
            return []
        out: list[dict] = []
        for mid in raw["models"]:
            if isinstance(mid, str) and mid.strip():
                out.append(_to_picker_dict(mid.strip()))
        return out
    except Exception as e:
        log.warning("melious cache unreadable at %s: %s", p, e)
        return []


def discover(api_key: str, config_dir: str | Path,
             *, timeout: float = 8.0) -> list[dict]:
    """Fetch Melious's live catalogue with the user's local key, cache it,
    and return picker-shaped dicts.

    On any network / auth failure, returns whatever was previously cached
    (possibly empty) and logs a warning. Attaching a key must never fail
    because api.melious.ai was briefly slow."""
    req = urllib.request.Request(
        MELIOUS_MODELS_URL,
        headers={"Authorization": f"Bearer {api_key}",
                 "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        log.warning("melious discovery HTTP %s: %s", e.code, e.reason)
        return load_cache(config_dir)
    except Exception as e:
        log.warning("melious discovery failed: %s", e)
        return load_cache(config_dir)

    # OpenAI-compatible list shape: {"object":"list","data":[{"id":"…",…}]}
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        log.warning("melious /v1/models returned unexpected shape; keeping cache")
        return load_cache(config_dir)

    ids: list[str] = []
    for it in items:
        if isinstance(it, dict):
            mid = it.get("id")
            if isinstance(mid, str) and mid.strip():
                ids.append(mid.strip())

    # Persist — atomic write so a partial write never corrupts the cache.
    p = _cache_path(config_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({
            "discovered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": MELIOUS_MODELS_URL,
            "models": ids,
        }, indent=2), encoding="utf-8")
        tmp.replace(p)
    except Exception as e:
        log.warning("melious cache persist failed: %s", e)

    log.info("melious discovery: %d models cached", len(ids))
    return [_to_picker_dict(mid) for mid in ids]
