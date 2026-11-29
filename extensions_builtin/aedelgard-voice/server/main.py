#!/usr/bin/env python3
"""aedelgard-voice — speak aloud through the user's own ElevenLabs account.

An MCP extension (SPEC_extensions.md §13.6, §13.8). The body runs this file in
its own process and speaks newline-delimited JSON-RPC 2.0 to it over stdio.
Stdlib only.
"""
import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from harness.mcp_server import Server

DEFAULT_BASE = "https://api.elevenlabs.io"
SETTINGS = Path(os.environ.get("HOME", ".")) / "settings.json"

s = Server("aedelgard-voice")


# ── settings ─────────────────────────────────────────────────────────────

def _settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_settings(settings):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_name(SETTINGS.name + ".tmp")
    tmp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS)


def _base(settings):
    """The API base: the real one, unless a local test hook is set."""
    base = settings.get("api_base")
    if isinstance(base, str) and (base.startswith("http://127.0.0.1")
                                  or base.startswith("http://localhost")):
        return base.rstrip("/")
    return DEFAULT_BASE


def _key():
    key = os.environ.get("AEDELGARD_KEY_ELEVENLABS", "")
    if not key:
        raise RuntimeError("No ElevenLabs key on this body. "
                           "Add it on the Voice card in Extensions.")
    return key


def _request(url, key, data=None, method="GET"):
    accept = "audio/mpeg" if method == "POST" else "application/json"
    headers = {"xi-api-key": key, "Accept": accept}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=80) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError("ElevenLabs rejected the key. "
                               "Replace it on the Voice card in Extensions.")
        raise RuntimeError(f"ElevenLabs answered HTTP {exc.code}.")
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach ElevenLabs ({exc.reason}).")


def _voices(base, key):
    raw = _request(f"{base}/v1/voices", key)
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    voices = data.get("voices") if isinstance(data, dict) else None
    return voices if isinstance(voices, list) else []


# ── tools ────────────────────────────────────────────────────────────────

@s.tool("speak", "Speak text aloud through the user's ElevenLabs account.",
        {"type": "object",
         "properties": {"text": {"type": "string"}},
         "required": ["text"]})
def speak(args):
    text = str(args.get("text") or "").strip()
    if not text:
        raise RuntimeError("Nothing to speak.")
    if len(text) > 2500:
        raise RuntimeError("Text is too long to speak (over 2500 characters).")
    key = _key()
    settings = _settings()
    base = _base(settings)
    voice_id = settings.get("voice_id")
    if not voice_id:
        voices = _voices(base, key)
        if not voices:
            raise RuntimeError("No voices on this ElevenLabs account.")
        voice_id = voices[0].get("voice_id")
        settings["voice_id"] = voice_id
        _save_settings(settings)
    url = f"{base}/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128"
    payload = {"text": text,
               "model_id": settings.get("model_id", "eleven_multilingual_v2")}
    audio = _request(url, key, data=payload, method="POST")
    return [
        {"type": "text", "text": f"Spoke {len(text)} characters."},
        {"type": "audio",
         "data": base64.b64encode(audio).decode("ascii"),
         "mimeType": "audio/mpeg"},
    ]


@s.tool("list_voices", "List the voices on the ElevenLabs account.",
        {"type": "object", "properties": {}, "required": []})
def list_voices(args):
    key = _key()
    settings = _settings()
    base = _base(settings)
    lines = []
    for voice in _voices(base, key):
        if isinstance(voice, dict):
            lines.append(f"{voice.get('voice_id')} — {voice.get('name')}")
    current = settings.get("voice_id") or "none chosen yet"
    lines.append(f"Current voice: {current}")
    return "\n".join(lines)


@s.tool("set_voice", "Choose the voice to speak with.",
        {"type": "object",
         "properties": {"voice_id": {"type": "string"}},
         "required": ["voice_id"]})
def set_voice(args):
    voice_id = str(args.get("voice_id") or "").strip()
    if not voice_id:
        raise RuntimeError("A voice id is required.")
    settings = _settings()
    settings["voice_id"] = voice_id
    _save_settings(settings)
    return f"Voice set to {voice_id}."


if __name__ == "__main__":
    s.run()
