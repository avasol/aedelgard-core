"""GENERATE_IMAGE — make an image with the user's own OpenAI or Gemini key.

SPEC_abilities.md §5. Backends in order: the person's saved order over the keys
Aedelsten marks image-capable (harness/image_backends.py); with neither, OpenAI
first, then Gemini — unless the brain itself is Gemini, in which case Gemini
goes first. The model for each backend comes from there too: the person's own
IMAGE_MODEL_* setting, else Aedelsten's first image model, then the built-in
default. On success the result
is a LIST of content blocks like ``look`` (the image, downscaled for the model
if needed, plus a text caption carrying the ``[media:<id>]`` marker) so the mind
SEES what it made and the reply carries it.

Never raises past the tool: a dead key or a vendor outage becomes a clear
``[image] …`` string naming each backend's error. Keys are never echoed.
"""

import asyncio
import base64
import json
import os
import urllib.request
from pathlib import Path

from . import image_backends, media
from .look import MAX_EDGE, MAX_RAW_BYTES, _downscale, _sniff

_OPENAI_URL = "https://api.openai.com/v1/images/generations"
_GEMINI_URL = ("https://generativelanguage.googleapis.com/v1beta/models/"
               "{model}:generateContent")
_DEFAULT_OPENAI_MODEL = image_backends.DEFAULT_MODEL["openai"]
_DEFAULT_GEMINI_MODEL = image_backends.DEFAULT_MODEL["gemini"]
_SIZES = ("1024x1024", "1536x1024", "1024x1536")


def _default_http(method, url, body, headers):
    """Real HTTP via urllib, run in a worker thread. Returns response bytes."""
    def _do():
        req = urllib.request.Request(url, data=body, headers=headers or {},
                                     method=method)
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.read()
    return asyncio.to_thread(_do)


async def _call_http(http, method, url, body, headers):
    """Call the injectable HTTP seam, tolerating a sync or async callable."""
    result = http(method, url, body, headers)
    if asyncio.iscoroutine(result) or hasattr(result, "__await__"):
        return await result
    return result


def available(environ=None) -> bool:
    env = os.environ if environ is None else environ
    return any(env.get(k) for k in ("OPENAI_API_KEY", "GEMINI_API_KEY",
                                    "GOOGLE_API_KEY"))


def _scrub(text, environ) -> str:
    out = str(text)
    for value in (environ or {}).values():
        if isinstance(value, str) and value:
            out = out.replace(value, "<redacted>")
    return out


def _normalize_size(size) -> str:
    return size if size in _SIZES else "1024x1024"


def _image_block(data: bytes, media_type: str) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.standard_b64encode(data).decode("ascii"),
        },
    }


def _prepare_image(data: bytes, media_type: str) -> tuple:
    """Downscale for the model when needed, reusing look's helpers."""
    if len(data) > MAX_RAW_BYTES:
        try:
            data, media_type, _ = _downscale(data, media_type)
        except Exception:
            pass
    return data, media_type


async def _openai(prompt, size, env, http):
    key = env.get("OPENAI_API_KEY")
    model = env.get("IMAGE_MODEL_OPENAI") or _DEFAULT_OPENAI_MODEL
    payload = json.dumps({"model": model, "prompt": prompt, "size": size}).encode()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    raw = await _call_http(http, "POST", _OPENAI_URL, payload, headers)
    data = json.loads(raw)
    entry = (data.get("data") or [{}])[0]
    meta = {"model": model}
    revised = entry.get("revised_prompt")
    if revised:
        meta["revised_prompt"] = revised
    b64 = entry.get("b64_json")
    if b64:
        return base64.b64decode(b64), meta
    url = entry.get("url")
    if url:
        return await _call_http(http, "GET", url, None, {}), meta
    raise RuntimeError("openai returned no image")


async def _gemini(prompt, size, env, http):
    key = env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY")
    model = env.get("IMAGE_MODEL_GEMINI") or _DEFAULT_GEMINI_MODEL
    url = _GEMINI_URL.format(model=model) + f"?key={key}"
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
    }).encode()
    headers = {"Content-Type": "application/json"}
    raw = await _call_http(http, "POST", url, payload, headers)
    data = json.loads(raw)
    for cand in data.get("candidates", []):
        for part in (cand.get("content") or {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"]), {"model": model}
    raise RuntimeError("gemini returned no image")


async def generate(prompt, size="1024x1024", *, memory_dir, based_on=None,
                   environ=None, _http=None):
    env = os.environ if environ is None else environ
    http = _http or _default_http
    size = _normalize_size(size)

    calls = {"openai": _openai, "gemini": _gemini}
    data_root = Path(memory_dir).parent
    backends = [(name, calls[name], model)
                for name in image_backends.resolve(data_root, env)
                for model in image_backends.models_for(data_root, name, env)]

    if not backends:
        return ("[image] No image backend available — set OPENAI_API_KEY or "
                "GEMINI_API_KEY/GOOGLE_API_KEY.")

    errors = []
    for name, fn, model in backends:
        try:
            data, meta = await fn(prompt, size,
                                  {**env, image_backends.MODEL_VAR[name]: model}, http)
        except Exception as e:
            errors.append(f"{name} ({model}): {_scrub(e, env)}")
            continue
        media_type = _sniff(data) or "image/png"
        rec = media.register_bytes(
            memory_dir, data, "image", media_type, f"{name}.png",
            source="generate_image", prompt=prompt, caption=prompt[:200],
            generator={"tool": "generate_image", "backend": name,
                       "model": meta.get("model"), "size": size},
            based_on=based_on, revised_prompt=meta.get("revised_prompt"))
        shown, shown_type = _prepare_image(data, media_type)
        blocks = [
            _image_block(shown, shown_type),
            {"type": "text",
             "text": (f"Image made ({name}, {size}). {media.marker(rec['id'])} "
                      "It will be attached to your reply.")},
        ]
        return blocks

    return "[image] All backends failed — " + "; ".join(errors)
