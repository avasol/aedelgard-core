"""THE PROMPT, MEASURED — what rides to the model, layer by layer.

Every number here is produced by harness code, never by asking a model, and
each one says what kind of number it is:

    exact       characters, bytes and hashes of the text the body assembles
                now; the provider's own usage counts for calls already made.
    estimated   tokens per layer. No provider reports tokens per layer, so
                these are characters / 4 scaled by the ratio between what the
                provider counted and what the harness estimated on recent
                calls (``calibration``). They are labelled as estimates
                wherever they are shown.

Pure: no Flask, no network, no clock but the one passed in. The Tower route
(tower/prompt_routes.py) gathers the inputs and calls ``build``.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .prompt_studio import PROMPT_LAYERS, QUICKSETS, match_quickset
from .provider_routing import uses_gemini_implicit_cache

SEP = "\n\n---\n\n"                      # what memory.py puts between pieces
_TITLES = {layer["id"]: layer for layer in PROMPT_LAYERS}
_DYNAMIC = {
    "heading": ("Heading banner", "the compass corridor"),
    "wake_up": ("Palace wake-up", "the memory palace"),
    "first_run": ("First-run hint", "config/first_run_demo.txt"),
    "daily_context": ("Daily logs", "memory/"),
    "clock": ("Clock", "the body's clock"),
}
# Pieces the body adds to the stable block itself (harness/prompt_budget.py).
_BODY_NOTES = {"budget": ("Budget note", "config/prompt_budget.json")}
CALIBRATION_WINDOW = 20


def _sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:12]


def group(parts) -> list[tuple[str, str]]:
    """Merge neighbouring pieces of the same layer into one (id, text)."""
    out: list[tuple[str, str]] = []
    for layer, text in parts or []:
        if out and out[-1][0] == layer:
            out[-1] = (layer, out[-1][1] + SEP + text)
        else:
            out.append((layer, text))
    return out


def _row(layer_id, text, side, included=True):
    meta = _TITLES.get(layer_id)
    title, source = (meta["title"], meta["source"]) if meta else \
        _DYNAMIC.get(layer_id) or _BODY_NOTES.get(layer_id, (layer_id, ""))
    return {
        "id": layer_id, "title": title, "source": source, "side": side,
        "locked": bool(meta and meta["locked"]),
        "switchable": bool(meta and not meta["locked"]),
        "included": included,
        "chars": None if text is None else len(text),
        "bytes": None if text is None else len(text.encode("utf-8")),
        "sha12": None if text is None else _sha12(text),
        "budget": None, "over": False,
    }


def measure(stable_every, dynamic, excluded) -> list[dict]:
    """One row per layer, in the order it rides. A stable layer that is
    switched off is still measured (``included`` False). The daily logs are
    not read while switched off, so their size is then unknown (None)."""
    rows = [_row(lid, text, "stable", lid not in excluded) for lid, text in group(stable_every)]
    seen = {r["id"] for r in rows}
    for layer in PROMPT_LAYERS:          # a layer with nothing to say today
        if layer["cache_block"] == "stable" and layer["id"] not in seen:
            rows.append(_row(layer["id"], "", "stable", layer["id"] not in excluded))
    dyn = group(dynamic)
    for lid, text in dyn:
        rows.append(_row(lid, text, "dynamic"))
    if "daily_context" in excluded and not any(lid == "daily_context" for lid, _ in dyn):
        rows.insert(len(rows) - 1 if dyn else len(rows), _row("daily_context", None, "dynamic", False))
    return rows


def calibration(records) -> dict:
    """How far the harness's characters / 4 is from what the provider counted.

    Uses the newest calls that carry provider usage. Calls traced before the
    tool definitions were recorded are used only when no newer ones exist, and
    the answer says so.
    """
    usable = []
    for r in records or []:
        u = r.get("usage") or {}
        measured = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read", "cache_write"))
        est = int(r.get("system_est_tokens") or 0) + int(r.get("messages_est_tokens") or 0) \
            + int(r.get("tools_est_tokens") or 0)
        if measured > 0 and est > 0:
            usable.append((measured, est, "tools_est_tokens" in r))
    with_tools = [x for x in usable if x[2]]
    chosen = (with_tools or usable)[:CALIBRATION_WINDOW]
    if not chosen:
        return {"ratio": None, "samples": 0, "tools_counted": False,
                "basis": "characters / 4, not calibrated: no call with provider usage yet"}
    ratio = sum(m for m, _, _ in chosen) / sum(e for _, e, _ in chosen)
    return {"ratio": round(ratio, 4), "samples": len(chosen), "tools_counted": bool(with_tools),
            "basis": "characters / 4, scaled by provider-counted / harness-estimated input over the last "
                     f"{len(chosen)} call(s)" + ("" if with_tools else "; tool definitions were not traced in those calls")}


def _est(chars, ratio):
    if chars is None:
        return None
    return int(round(chars / 4 * (ratio or 1.0)))


def _epoch(ts: str):
    try:
        return datetime.fromisoformat(ts).timestamp()
    except Exception:
        return None


_NO_CACHE_PROVIDERS = ("bedrock", "ollama", "local")
_OPENAI_MODEL_PREFIXES = ("gpt-", "o1", "o3", "o4", "chatgpt-")
_ANTHROPIC_MODEL_PREFIXES = ("claude-",)
_GEMINI_PROVIDERS = ("gemini", "google")
_LABEL_IMPLICIT = "Implicit caching (provider-managed window)"
_LABEL_NONE = "No prompt caching on this brain"


def _ttl_seconds(ttl) -> int:
    """The configured explicit cache TTL in seconds (1 h or 5 min)."""
    return 3600 if str(ttl or "").strip().lower() in ("1h", "60m", "3600") else 300


def _ttl_label(ttl_s: int) -> str:
    return "1 h TTL" if ttl_s == 3600 else "5 min TTL"


def _model_keys(model) -> list[str]:
    """Lowercased model ids to match prefixes against, ``models/`` stripped and
    the vendor namespace (``anthropic/claude-…``) dropped as a second key."""
    name = str(model or "").strip().lower()
    if name.startswith("models/"):
        name = name[len("models/"):]
    keys = [name] if name else []
    if "/" in name:
        tail = name.rsplit("/", 1)[-1].strip()
        if tail and tail not in keys:
            keys.append(tail)
    return keys


def _starts_with_any(keys, prefixes) -> bool:
    return any(k.startswith(p) for k in keys for p in prefixes)


def cache_mode_for(provider: str = "", model: str = "", ttl: str = "5m",
                   explicit_caching: str | None = None) -> dict:
    """How this brain caches a prompt — the one descriptor every screen reads.

    Some providers cache automatically (Gemini 4, OpenAI): the window is the
    provider's own and no write is billed, so a TTL countdown would be a lie.
    Some cache explicitly (Anthropic, Gemini 3): the harness sets a TTL and the
    provider reports cache writes. Bedrock and local brains do not cache prompts
    at all. An empty or ``fallback`` provider is inferred from the model, so a
    fallback chain still reports the active brain's real mode.
    """
    prov = str(provider or "").strip().lower()
    mod = str(model or "").strip().lower()
    caching = str(explicit_caching or "").strip().lower()
    keys = _model_keys(mod)

    if prov in _NO_CACHE_PROVIDERS or caching in ("none", "explicit_unwired"):
        return {"mode": "none", "ttl_seconds": None, "writes_reported": False,
                "label": _LABEL_NONE, "reason": caching or "none"}

    gemini_4 = uses_gemini_implicit_cache(mod)
    gemini_direct = prov in _GEMINI_PROVIDERS or _starts_with_any(keys, ("gemini-",))

    if gemini_4:
        return {"mode": "implicit", "ttl_seconds": None, "writes_reported": False,
                "label": _LABEL_IMPLICIT, "reason": "gemini_4_implicit"}

    if prov == "openai" or _starts_with_any(keys, _OPENAI_MODEL_PREFIXES):
        return {"mode": "implicit", "ttl_seconds": None, "writes_reported": False,
                "label": _LABEL_IMPLICIT, "reason": "openai_implicit"}

    if prov == "anthropic" or _starts_with_any(keys, _ANTHROPIC_MODEL_PREFIXES):
        ttl_s = _ttl_seconds(ttl)
        return {"mode": "explicit", "ttl_seconds": ttl_s, "writes_reported": True,
                "label": f"Explicit caching ({_ttl_label(ttl_s)})", "reason": "anthropic_explicit"}

    if gemini_direct:
        ttl_s = _ttl_seconds(ttl)
        return {"mode": "explicit", "ttl_seconds": ttl_s, "writes_reported": True,
                "label": f"Explicit caching ({_ttl_label(ttl_s)})", "reason": "gemini_explicit"}

    if caching == "automatic":
        return {"mode": "implicit", "ttl_seconds": None, "writes_reported": False,
                "label": _LABEL_IMPLICIT, "reason": "automatic"}

    ttl_s = _ttl_seconds(ttl)
    return {"mode": "explicit", "ttl_seconds": ttl_s, "writes_reported": True,
            "label": f"Explicit caching ({_ttl_label(ttl_s)})", "reason": "default"}


def cache_state(last, ttl, now, prefix_now, prefix_sent, *, provider="", model="") -> dict:
    """What the harness knows about the provider's cache. ``warm_until`` is
    the last call plus the configured TTL: the provider's stated rule, which
    the harness cannot observe directly.

    With ``provider``/``model`` (or a traced ``model``) the answer also carries
    the canonical cache mode. Implicit and absent caching get no TTL countdown:
    the window is the provider's, and the harness cannot state it."""
    last = last or {}
    at = _epoch(last.get("ts") or "")
    if prefix_sent is None or prefix_now is None:
        prefix = "unknown"
    else:
        prefix = "unchanged" if prefix_sent == prefix_now else "changed"
    ttl_s = _ttl_seconds(ttl)
    out = {"ttl_seconds": ttl_s, "last_call_at": at,
           "warm_until": None if at is None else at + ttl_s,
           "warm": bool(at is not None and now < at + ttl_s),
           "prefix": prefix, "prefix_now": prefix_now, "prefix_sent": prefix_sent}

    model_name = model or last.get("model") or ""
    provider_name = provider or last.get("provider") or ""
    if not model_name and not provider_name:
        return out                       # nothing to classify: keep the old shape

    mode = cache_mode_for(provider=provider_name, model=model_name, ttl=ttl)
    out["mode"] = mode["mode"]
    out["label"] = mode["label"]
    out["writes_reported"] = mode["writes_reported"]
    if mode["mode"] == "implicit":
        last_read = int((last.get("usage") or {}).get("cache_read") or 0)
        out["ttl_seconds"] = None
        out["warm_until"] = None
        out["warm"] = bool(at is not None and (last_read > 0 or now < at + 300))
    elif mode["mode"] == "none":
        out["ttl_seconds"] = None
        out["warm_until"] = None
        out["warm"] = False
    else:
        out["ttl_seconds"] = mode["ttl_seconds"]
    return out


def _history(records, n=30) -> list[dict]:
    out = []
    for r in (records or [])[:n]:
        u = r.get("usage") or {}
        if not u:
            continue
        out.append({"ts": r.get("ts"), "model": r.get("model"),
                    "read": int(u.get("cache_read") or 0), "write": int(u.get("cache_write") or 0),
                    "input": int(u.get("input_tokens") or 0), "output": int(u.get("output_tokens") or 0)})
    return out[::-1]                     # oldest first, for drawing left to right


def build(stable_every, dynamic, excluded, *, tools=None, records=(), context_window=0,
          ttl="1h", now=0.0, prefix_now=None, prefix_sent=None, volatile_tail=False,
          provider="", model="", budgets=None, caps=None) -> dict:
    """The whole anatomy. ``records`` are prompt-trace records, newest first.
    ``budgets`` ({layer id: bytes}, harness/prompt_budget.py) marks each row
    with its budget and whether it is over it. ``caps`` (prompt_budget.load_caps)
    puts the daily-log caps, in characters, on the daily_context row."""
    cal = calibration(records)
    ratio = cal["ratio"]
    layers = measure(stable_every, dynamic, set(excluded or ()))
    for row in layers:
        row["est_tokens"] = _est(row["chars"], ratio)
        row["budget"] = (budgets or {}).get(row["id"])
        row["over"] = bool(row["budget"] and row["bytes"] and row["bytes"] > row["budget"])
        if row["id"] == "daily_context" and caps is not None:
            row["cap"] = {"today": caps.get("daily_today"), "yesterday": caps.get("daily_yesterday")}
    tools_text = json.dumps(tools or [], ensure_ascii=False, default=str) if tools else ""
    last = (records or [None])[0]
    conv_est = int((last or {}).get("messages_est_tokens") or 0)
    included = {r["id"]: r["included"] for r in layers if r["switchable"]}

    def total(side):
        rows = [r for r in layers if r["side"] == side and r["included"] and r["chars"]]
        return sum(r["chars"] for r in rows) + len(SEP) * max(len(rows) - 1, 0)

    stable_chars, dynamic_chars = total("stable"), total("dynamic")
    return {
        "layers": layers,
        "tools": {"count": len(tools or []), "chars": len(tools_text), "est_tokens": _est(len(tools_text), ratio)},
        "conversation": {"messages": int((last or {}).get("n_messages") or 0),
                         "est_tokens": int(round(conv_est * (ratio or 1.0))),
                         "as_of": (last or {}).get("ts")},
        "totals": {"stable_chars": stable_chars, "dynamic_chars": dynamic_chars,
                   "stable_est_tokens": _est(stable_chars, ratio), "dynamic_est_tokens": _est(dynamic_chars, ratio)},
        "calibration": cal,
        "last_call": None if not last else {"ts": last.get("ts"), "model": last.get("model"),
                                            "channel": last.get("channel"), "usage": last.get("usage") or {}},
        "history": _history(records),
        "cache": cache_state(last, ttl, now, prefix_now, prefix_sent,
                             provider=provider, model=model),
        "context_window": int(context_window or 0),
        "volatile_tail": bool(volatile_tail),
        "quicksets": [dict(q, layers=list(q["layers"])) for q in QUICKSETS],
        "active_quickset": match_quickset(included),
    }
