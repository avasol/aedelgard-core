"""The context window a LOCAL brain is actually served with.

A local model's window is a server setting, not a property of the model id.
Ollama serves 4k tokens by default on machines under 24 GiB of VRAM (more on
bigger cards, or whatever OLLAMA_CONTEXT_LENGTH says) and silently cuts a
longer prompt. The body used to assume 200k for every unknown model, so it
never trimmed and the server threw away the front of the prompt instead.

Sources, first answer wins:
  1. Ollama ``POST /api/show`` -> ``serving_context_length`` (set when the
     server's configuration fixes it without loading the model);
  2. Ollama ``GET /api/ps`` -> ``context_length`` of the loaded model;
  3. an Ollama that states neither -> its documented default, 4096;
  4. any other server's ``GET /models`` row (vLLM ``max_model_len``, and the
     ``context_length`` / ``max_context_length`` spellings others use).
None when nothing answers: the caller keeps its own fallback.
"""
from __future__ import annotations

import os
import time

DEFAULT_BASE = "http://localhost:11434/v1"
OLLAMA_DEFAULT = 4096
_TTL_S = 60.0
_cache: dict[tuple[str, str], tuple[float, int | None]] = {}


def base_url() -> str:
    """The local brain's endpoint, read the way providers.LocalProvider does."""
    return (os.environ.get("LOCAL_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
            or DEFAULT_BASE).rstrip("/")


def _positive(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def _same_model(name, model: str) -> bool:
    """Ollama names carry a tag: 'llama3.2' is served as 'llama3.2:latest'."""
    if not isinstance(name, str):
        return False
    return name == model or name == f"{model}:latest" or f"{name}:latest" == model


def _probe(base: str, model: str, client) -> int | None:
    root = base[:-3] if base.endswith("/v1") else base
    is_ollama = False
    try:
        r = client.post(f"{root}/api/show", json={"model": model})
        if r.status_code == 200:
            is_ollama = True
            v = _positive(r.json().get("serving_context_length"))
            if v:
                return v
    except Exception:
        pass
    if is_ollama:
        try:
            r = client.get(f"{root}/api/ps")
            if r.status_code == 200:
                for m in r.json().get("models") or []:
                    if _same_model(m.get("name"), model) or _same_model(m.get("model"), model):
                        v = _positive(m.get("context_length"))
                        if v:
                            return v
        except Exception:
            pass
        return OLLAMA_DEFAULT
    try:
        r = client.get(f"{base}/models")
        if r.status_code == 200:
            for m in r.json().get("data") or []:
                if isinstance(m, dict) and m.get("id") == model:
                    for k in ("max_model_len", "context_length", "max_context_length"):
                        v = _positive(m.get(k))
                        if v:
                            return v
    except Exception:
        pass
    return None


def served_window(model: str, base: str | None = None, *, client=None) -> int | None:
    """The window the local server gives ``model``, or None if it won't say.

    Never raises. Answers are kept for a minute, so a model Ollama loads later
    (with a bigger window) is noticed on the next resolve."""
    if not model:
        return None
    base = (base or base_url()).rstrip("/")
    key = (base, model)
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < _TTL_S:
        return hit[1]
    try:
        if client is None:
            import httpx
            with httpx.Client(timeout=2.0) as c:
                v = _probe(base, model, c)
        else:
            v = _probe(base, model, client)
    except Exception:
        v = None
    _cache[key] = (now, v)
    return v
