"""The Provider Seam — separate the mind from the brain power.

The agent's mind (soul + memory) is persistent,
portable, and ours to keep. The brain power (the model) is rented and swappable.
Everything in this harness is already model-blind EXCEPT the single call site
where it talks to the model. This module is that seam.

Design contract (do not break — caching is a paid promise):
  * AnthropicProvider is a BYTE-IDENTICAL wrapper of the original direct
    `client.messages.create(...)` call. It forwards the exact kwargs and returns
    the raw SDK response object unchanged, so every downstream consumer
    (_log_usage, _maybe_warn_context, _maybe_warn_output_ceiling, content
    serialization) sees precisely what it saw before the seam existed.
  * Selection is via AGENT_PROVIDER (default "anthropic"). The live hot path is
    unchanged unless explicitly switched.
  * Alternate providers normalise their response so the agent's downstream code
    keeps working; until one is wired end-to-end they raise NotImplementedError
    rather than pretend.

Guarded by tests/test_provider_parity.py.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Protocol, runtime_checkable

# Sol 6.2+ /v1/responses routing and Gemini 4 / thinking-config helpers (pure).
from harness.device_key import wire
from harness.anthropic_thinking import anthropic_thinking_kwargs, complete_with_adaptive_retry
from harness.provider_routing import (
    build_gemini_prompt_parts, gemini_thinking_config, is_chat_tools_responses_400,
    is_gemini_thinking_400, is_shipped_tools_responses_model, sanitize_anthropic_thinking,
    place_responses_system, uses_gemini_implicit_cache,
)

log = logging.getLogger("aedelgard.providers")


def _env_float(name: str, default: float) -> float:
    """Boot-safe float from the environment: a malformed value (e.g.
    AGENT_HTTP_READ_TIMEOUT=300s) falls back to ``default`` instead of stopping
    the body from importing or booting."""
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    """Boot-safe int from the environment (see ``_env_float``)."""
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


# Normalised usage shape — matches what _log_usage stores in agent.last_usage,
# so the /status cost panel is provider-relative, not Anthropic-shaped.
Usage = dict  # {"input": int, "cache_read": int, "cache_write": int, "output": int}


@runtime_checkable
class LLMProvider(Protocol):
    """The seam the agent calls instead of a raw vendor client."""

    async def complete(self, *, model: str, max_tokens: int,
                       system: Any, tools: Any, messages: Any,
                       thinking: Any = None) -> Any:
        """Run one completion. Returns a response object exposing at least
        `.usage`, `.content`, `.stop_reason` in the Anthropic SDK shape (the
        agent's downstream code reads those). For Anthropic this is the raw SDK
        response; alternate providers return a compatible shim."""
        ...

    def usage(self, raw: Any) -> Usage:
        """Normalise a raw response's token usage to the common Usage dict."""
        ...


_FOREIGN_TOOL_USE_KEYS = ("thought_signature",)


def _strip_foreign_keys(messages):
    """Remove keys another brain left on tool_use blocks (Gemini's
    thought_signature) before an Anthropic call — the Messages API rejects
    unknown fields. IDENTITY-PRESERVING: returns the very same list object when
    there is nothing to strip, so the byte-identical parity path is untouched."""
    dirty = False
    for m in messages or []:
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and b.get("type") == "tool_use" \
                        and any(k in b for k in _FOREIGN_TOOL_USE_KEYS):
                    dirty = True
                    break
        if dirty:
            break
    if not dirty:
        return messages
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            nc = []
            for b in c:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    b = {k: v for k, v in b.items() if k not in _FOREIGN_TOOL_USE_KEYS}
                nc.append(b)
            m = {**m, "content": nc}
        out.append(m)
    return out


# ── Provider call hygiene ────────────────────────────────────────────────────
# A hung outbound call must never hold the mind forever (field: the body UI
# "lock-up", 2026-09-22 — a stalled provider response with the 630s default and
# the SDK's 2 automatic retries meant up to ~31 minutes of a frozen mind on ONE
# stalled call). Two bounds replace that:
#   1. a sane READ timeout — 600s default, long enough for a thinking turn,
#      env-overridable via AGENT_HTTP_READ_TIMEOUT, and otherwise governed per
#      provider slot by Aedelsten's own timeout metadata (provider_table);
#   2. max_retries=1, so a transient blip costs two attempts, not three.
# Only a stall emitting NO bytes for the whole window now gives up.
_DEFAULT_READ_TIMEOUT = _env_float("AGENT_HTTP_READ_TIMEOUT", 600.0)
_DEFAULT_MAX_RETRIES = _env_int("AGENT_HTTP_MAX_RETRIES", 1)


def _client_timeout(slot: str | None = None, model: str | None = None):
    """Timeout for OUR OWN httpx clients (the broker / OpenAI-dialect paths).

    Read the env at CALL time, not import time: a test or a runtime override
    (AGENT_HTTP_READ_TIMEOUT) must take effect on the next client built, without
    reimporting the module. When no env override is present and a provider
    ``slot`` is known, the slot's Aedelsten-governed policy (provider_table)
    supplies the read/connect windows — e.g. 600s for a thinking provider.
    """
    import httpx
    if os.environ.get("AGENT_HTTP_READ_TIMEOUT"):
        read = _env_float("AGENT_HTTP_READ_TIMEOUT", _DEFAULT_READ_TIMEOUT)
        return httpx.Timeout(read, connect=10.0)
    if slot:
        try:
            from harness import provider_table
            policy = provider_table.timeout_for(slot, model)
            return httpx.Timeout(policy.get("read_s", _DEFAULT_READ_TIMEOUT),
                                 connect=policy.get("connect_s", 10.0))
        except Exception:
            pass
    return httpx.Timeout(_DEFAULT_READ_TIMEOUT, connect=10.0)


async def _post_with_retry(client, url, *, max_retries=1, **kwargs):
    """POST ``url``, retrying once on a transient transport failure.

    A corporate NAT idle reset / momentary connect blip surfaces as an
    httpx.TimeoutException, ConnectError or RemoteProtocolError. Retrying the
    identical request up to ``max_retries`` times turns a single blip into a
    recovered turn rather than a failed one; the final failure still raises.
    """
    import httpx
    transient = (httpx.TimeoutException, httpx.ConnectError,
                 httpx.RemoteProtocolError)
    attempt = 0
    while True:
        try:
            return await client.post(url, **kwargs)
        except transient:
            if attempt >= max_retries:
                raise
            attempt += 1


def _sdk_timeout():
    """Timeout for the anthropic SDK client, built from the SDK's OWN Timeout.

    anthropic 1.x moved from httpx to httpx2 and refuses an httpx.Timeout with
    a TypeError at construction (field: Mac shell v0.26.6, 2026-10-02 — the
    body crashed on boot, every launch, before any window). anthropic.Timeout
    is whatever transport class the installed SDK actually uses, so this holds
    on both sides of that boundary.
    """
    from anthropic import Timeout
    return Timeout(_DEFAULT_READ_TIMEOUT, connect=10.0)


class AnthropicProvider:
    """Verbatim wrapper of the original Claude call. Zero behavioural change."""

    name = "anthropic"

    def __init__(self, client=None, api_key: str | None = None):
        self._key_defect = None
        self._adaptive_models: set[str] = set()   # models that demanded adaptive
        if client is not None:
            self.client = client
        else:
            from anthropic import AsyncAnthropic
            key = api_key or os.environ["ANTHROPIC_API_KEY"]
            # THE CLEAN KEY: a key that can't travel in an ASCII header must
            # fail as a sentence at complete(), not as a UnicodeEncodeError
            # inside httpx. (Field wound 2026-07-12: U+25B8 at position 42.)
            from harness.keyring import secret_defect
            self._key_defect = secret_defect(key)
            self.client = AsyncAnthropic(
                api_key=key,
                timeout=_sdk_timeout(),
                max_retries=_DEFAULT_MAX_RETRIES,
            )

    async def complete(self, *, model, max_tokens, system, tools, messages,
                       thinking=None):
        # IDENTICAL to the original agent.py:555 call. cache_control markers on
        # system[0] / tools[-1] / messages[-1] are passed through untouched —
        # they are attached upstream and ARE the caching contract.
        # `thinking` (THE MIRROR, body v0.14.1) is additive: absent -> byte-identical.
        if getattr(self, "_key_defect", None):
            raise RuntimeError("🔑 The stored Anthropic key can't be sent — "
                               + self._key_defect + " Fix it on the Keys page.")
        kwargs = dict(
            model=model,
            max_tokens=max_tokens,
            system=system,
            tools=tools,
            messages=_strip_foreign_keys(messages),
        )
        return await complete_with_adaptive_retry(
            self, model, thinking, kwargs, self.client.messages.create, log)

    def stream_complete(self, *, model, max_tokens, system, tools, messages,
                        thinking=None):
        """Return a context-manager that streams text deltas.
        Mirrors complete() exactly — same kwargs, same cache_control pass-through.
        Returns the SDK stream context manager; caller does 'async with ... as s'.
        """
        kwargs = dict(
            model=model,
            max_tokens=max_tokens,
            system=system,
            tools=tools,
            messages=_strip_foreign_keys(messages),
        )
        kwargs.update(anthropic_thinking_kwargs(self, model, thinking))
        return self.client.messages.stream(**kwargs)

    def usage(self, raw) -> Usage:
        u = raw.usage
        return {
            "input": getattr(u, "input_tokens", 0) or 0,
            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
            "output": getattr(u, "output_tokens", 0) or 0,
        }

    async def list_models(self) -> list[dict]:
        """Models THIS key may use, per the provider's own registry
        (GET /v1/models — no hardcoded catalogue to go stale). Newest first.

        Optional capability: the picker (/model) probes for this method with
        hasattr(); providers without it simply don't offer a listing yet.
        """
        page = await self.client.models.list(limit=50)
        return [
            {
                "id": m.id,
                "display_name": getattr(m, "display_name", None) or m.id,
                "created_at": str(getattr(m, "created_at", "") or ""),
            }
            for m in page.data
        ]


class _NotYetWired:
    """Base for providers whose wiring is roadmap, not code. Fails honestly
    instead of pretending to work — Discipline #2 (name the gap; don't imply
    it's closed)."""

    name = "unwired"

    async def complete(self, **_):
        raise NotImplementedError(
            f"The {self.name!r} provider is on the roadmap but not yet wired. "
            f"Only 'anthropic' is live today. Set AGENT_PROVIDER=anthropic."
        )

    def usage(self, raw) -> Usage:
        raise NotImplementedError


class ProviderAuthError(RuntimeError):
    """A TERMINAL credential failure: the brain-key was rejected by its
    issuer. Deterministic — the same key fails the same way on every retry
    until the key itself changes. Ported from aedelgard-body (v0.7.2 THE
    HONEST DOOR) alongside OpenAIProvider, 2026-08-26 (the Council build)."""


class ProviderVisionError(RuntimeError):
    """The active brain cannot see images — it is text-only.
    Raised BEFORE the API call so the agent can surface a clean
    message to the user instead of a cryptic HTTP error."""
    pass


def _image_block_to_openai_chat(b):
    """An Anthropic image block -> the OpenAI chat.completions image_url shape,
    or None when it carries nothing sendable. Shared by the user-turn path and
    the tool-result hoist path."""
    src = b.get("source", {}) or {}
    if src.get("type") == "base64" and src.get("data"):
        return {"type": "image_url",
                "image_url": {"url": "data:%s;base64,%s" % (
                    src.get("media_type", "image/png"), src["data"])}}
    if src.get("type") == "url" and src.get("url"):
        return {"type": "image_url", "image_url": {"url": src["url"]}}
    return None


def _tool_result_images(content):
    """Image blocks riding inside a tool_result's content list (look(),
    generate_image() return these). The 'tool' role has no image slot in the
    OpenAI chat dialect, so callers HOIST these into a following user turn —
    without this, a multimodal brain never sees what look() returned."""
    if not isinstance(content, list):
        return []
    out = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "image":
            img = _image_block_to_openai_chat(b)
            if img:
                out.append(img)
    return out


def _anthropic_tools_to_openai(tools):
    """Anthropic tool defs -> OpenAI function tools. cache_control markers are
    an Anthropic caching contract and are stripped here."""
    out = []
    for t in tools or []:
        if not isinstance(t, dict) or "name" not in t:
            continue
        out.append({"type": "function", "function": {
            "name": t["name"],
            "description": t.get("description", ""),
            "parameters": t.get("input_schema", {"type": "object"}),
        }})
    return out


def _flatten_tool_result_content(content):
    """tool_result content (str | [blocks]) -> plain text for a 'tool' message.
    Image blocks are NOT flattened here — they are hoisted into a following
    user turn by the caller (see _tool_result_images)."""
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n".join(parts)


def _anthropic_messages_to_openai(messages):
    """Anthropic messages -> chat.completions messages.

    The sharp edge (SPEC): tool-call IDs round-trip VERBATIM. The agent echoes
    the id from tool_use into tool_result; minting or rewriting ids here would
    desynchronise the orphan-repair passes."""
    import json as _json
    out = []
    for m in messages:
        role = m.get("role")
        content = m.get("content")
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        texts, images, tool_calls, tool_msgs, hoisted = [], [], [], [], []
        for b in content or []:
            if not isinstance(b, dict):
                continue
            btype = b.get("type")
            if btype == "text":
                if b.get("text"):
                    texts.append(b["text"])
            elif btype == "tool_use":
                tool_calls.append({
                    "id": b.get("id"),
                    "type": "function",
                    "function": {"name": b.get("name"),
                                 "arguments": _json.dumps(b.get("input") or {})},
                })
            elif btype == "tool_result":
                tr = b.get("content")
                tool_msgs.append({
                    "role": "tool",
                    "tool_call_id": b.get("tool_use_id"),
                    "content": _flatten_tool_result_content(tr) or "",
                })
                # images inside a tool_result (look()/generate_image()) cannot
                # ride a 'tool' message — hoist them to the user turn below.
                hoisted.extend(_tool_result_images(tr))
            elif btype == "image":
                img = _image_block_to_openai_chat(b)
                if img:
                    images.append(img)
        if role == "assistant":
            msg = {"role": "assistant",
                   "content": "\n".join(texts) if texts else None}
            if tool_calls:
                msg["tool_calls"] = tool_calls
            if msg["content"] is not None or tool_calls:
                out.append(msg)
        else:
            # user turn: tool results answer the assistant's preceding
            # tool_calls, so they go FIRST as their own 'tool' messages.
            out.extend(tool_msgs)
            all_images = images + hoisted
            if all_images:
                parts = [{"type": "text", "text": t} for t in texts]
                if not parts and hoisted:
                    parts = [{"type": "text",
                              "text": "[image from the tool result above]"}]
                out.append({"role": "user", "content": parts + all_images})
            elif texts:
                out.append({"role": "user", "content": "\n".join(texts)})
    return out


def _anthropic_tools_to_responses(tools):
    """Anthropic tool defs -> OpenAI /v1/responses flat function tools."""
    out = []
    for t in tools or []:
        if not isinstance(t, dict) or "name" not in t:
            continue
        out.append({
            "type": "function",
            "name": t["name"],
            "description": t.get("description", ""),
            "parameters": t.get("input_schema", {"type": "object"}),
        })
    return out


def _anthropic_messages_to_responses_input(messages):
    """Anthropic messages -> OpenAI /v1/responses input items.

    Converts tool_use to function_call items and tool_result to
    function_call_output items with call_ids preserved verbatim."""
    import json as _json
    out = []
    for m in messages:
        role = m.get("role")
        content = m.get("content")
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        texts = []
        images = []
        hoisted = []
        for b in content or []:
            if not isinstance(b, dict):
                continue
            btype = b.get("type")
            if btype == "text":
                if b.get("text"):
                    texts.append(b["text"])
            elif btype == "image" and role == "user":
                img = _image_block_to_responses_input(b)
                if img:
                    images.append(img)
            elif btype == "tool_use":
                out.append({
                    "type": "function_call",
                    "call_id": b.get("id"),
                    "name": b.get("name"),
                    "arguments": _json.dumps(b.get("input") or {}),
                })
            elif btype == "tool_result":
                tr = b.get("content")
                out.append({
                    "type": "function_call_output",
                    "call_id": b.get("tool_use_id"),
                    "output": _flatten_tool_result_content(tr) or "",
                })
                for tb in _tool_result_images(tr):
                    hoisted.append({"type": "input_image",
                                    "image_url": tb["image_url"]["url"]})
        if images or hoisted:
            parts = [{"type": "input_text", "text": t} for t in texts]
            if not parts and hoisted:
                parts = [{"type": "input_text",
                          "text": "[image from the tool result above]"}]
            out.append({"role": "user", "content": parts + images + hoisted})
        elif texts:
            out.append({"role": role, "content": "\n".join(texts)})
    return out


def _image_block_to_responses_input(b):
    """Anthropic image block -> /v1/responses input_image shape, or None."""
    src = b.get("source") or {}
    if src.get("type") == "base64" and src.get("data"):
        return {"type": "input_image",
                "image_url": "data:%s;base64,%s" % (
                    src.get("media_type", "image/png"), src["data"])}
    if src.get("type") == "url" and src.get("url"):
        return {"type": "input_image", "image_url": src["url"]}
    return None


def _has_user_images(messages):
    """True if any user-turn message carries an image — either a top-level
    image block (a pasted screenshot) OR one riding inside a tool_result
    (look()/generate_image()). The tool-result case matters: a text-only brain
    must refuse the look() image cleanly, not silently drop it.
    Fast scan — stops at the first match, no full traversal."""
    for m in messages or []:
        role = m.get("role") if isinstance(m, dict) else None
        if role != "user":
            continue
        content = m.get("content")
        if isinstance(content, list):
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "image":
                    return True
                if b.get("type") == "tool_result":
                    inner = b.get("content")
                    if isinstance(inner, list):
                        for tb in inner:
                            if isinstance(tb, dict) and tb.get("type") == "image":
                                return True
    return False


class OpenAIProvider:
    """chat.completions against a configurable base_url. Default =
    api.openai.com (BYO OpenAI key, direct — we are not on the wire). The
    same class speaks to the whole OpenAI-compatible ecosystem (Groq,
    OpenRouter, DeepSeek, vLLM, Ollama) via OPENAI_BASE_URL — see
    LocalProvider for the keyless offline case.

    Caching on this brain is AUTOMATIC: OpenAI caches any identical prompt
    prefix >= 1024 tokens with no markup; cached tokens are billed as read
    hits; GPT-5.6+ also bills writes (1.25x, reported as cache_write_tokens). Two things the seam does to
    make hits likely: the system prompt (soul + memory) always goes first and
    byte-identical, and `prompt_cache_key` pins a stable routing key derived
    from that prefix so consecutive turns land on the same cache shard."""

    name = "openai"
    supports_vision = True  # GPT-4o family sees images; overridden by text-only subclasses
    _default_base = "https://api.openai.com/v1"

    def _supports_vision_for(self, model):
        """Does this provider+model combination support vision?
        Default: the class-level supports_vision flag. Subclasses with
        mixed-vision model families override this to check per-model."""
        if hasattr(self, "_model_supports_vision"):
            return self._model_supports_vision(model)
        return getattr(self, "supports_vision", True)

    # Model ids this brain will honour when the CALLER names one (the /model
    # dial, a fallback rung, a cross-provider pick). Anything else — e.g. the
    # agent's Anthropic default id — falls back to default_model.
    _OWN_MODEL_PREFIXES = ("gpt-", "o1", "o3", "o4", "chatgpt-")
    # reasoning_effort is accepted only by reasoning-capable families on
    # api.openai.com; other models and compatible servers 400 on the field.
    _REASONING_MODEL_PREFIXES = ("o1", "o3", "o4", "gpt-5", "gpt-6")

    def __init__(self, *, api_key: str | None = None,
                 base_url: str | None = None, model: str | None = None):
        import httpx
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL")
                         or self._default_base).rstrip("/")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY") or ""
        if not self.api_key and self._is_openai_com():
            raise RuntimeError(
                "OpenAIProvider needs OPENAI_API_KEY. Or set AGENT_PROVIDER "
                "to another brain."
            )
        self.default_model = model or os.environ.get("OPENAI_MODEL") or (
            "gpt-4o-mini" if self._is_openai_com() else "")
        if not self.default_model:
            raise RuntimeError(
                "No model named for endpoint %s — set OPENAI_MODEL to the "
                "model tag your server hosts." % self.base_url)
        # NOTE: httpx.AsyncClient has NO max_retries kwarg (that is an SDK /
        # transport concern) — passing one raised TypeError for every
        # OpenAI-compatible provider. The read bound is the timeout alone.
        self._client = httpx.AsyncClient(timeout=_client_timeout())
        # Models whose chat.completions endpoint cannot handle function tools
        # with reasoning (e.g. gpt-6-astra); routed cleanly to /v1/responses.
        # Kept as an (empty) compatibility attribute: endpoint choice is now
        # driven by each model's reasoning contract, never learned from a 400.
        self._use_responses_endpoint: set[str] = set()

    def _is_openai_com(self) -> bool:
        return "api.openai.com" in self.base_url

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = "Bearer " + self.api_key
        return h

    def _max_tokens_param(self):
        # api.openai.com's newer models demand max_completion_tokens; the
        # wider compatible ecosystem (Ollama, Groq, OpenRouter, ...) speaks
        # the original max_tokens. Choose by endpoint, not by hope.
        return "max_completion_tokens" if self._is_openai_com() else "max_tokens"

    def _pick_model(self, requested: str | None) -> str:
        """Honour a caller-named model when it is one of ours (so the /model
        dial and fallback rungs work); otherwise use the configured default."""
        r = (requested or "").lower()
        if r and (not self._is_openai_com()
                  or r.startswith(self._OWN_MODEL_PREFIXES)):
            return requested
        return self.default_model

    def _supports_reasoning_effort(self, model: str | None = None) -> bool:
        if not self._is_openai_com():
            return False
        m = (model or self.default_model or "").lower()
        return m.startswith(self._REASONING_MODEL_PREFIXES)

    def _reasoning_plan(self, oai_model: str, contract, thinking, has_tools):
        """(effort, use_responses) for one request — the shared contract, honoured.

        Effort is the agent's thinking budget mapped to a discrete tier and then
        gated by the model's normalized contract through ``validate_effort``:
        ``supported`` True is honoured regardless of endpoint/family, ``False``
        refuses regardless, and only an *unknown* contract falls back to the old
        family + compatible-server gate (which is what keeps reasoning_effort off
        compatible servers and non-reasoning families when nothing is attested).

        Endpoint choice applies to a request that carries tools. Explicit
        per-endpoint evidence is honoured on ANY endpoint — official or
        compatible. Absent evidence, the built-in floor routes an astra model,
        and any shipped api.openai.com family whose chat endpoint refuses
        function tools, to /v1/responses; everything else stays on chat.
        """
        from harness import reasoning_contract
        supported = contract.get("supported")
        effort = None
        if thinking:
            budget = thinking.get("budget_tokens") if isinstance(thinking, dict) else None
            effort = self._effort_from_budget(budget)
        if effort is not None:
            effort = reasoning_contract.validate_effort(contract, effort)
            if supported is None and not self._supports_reasoning_effort(oai_model):
                effort = None

        low = oai_model.lower()
        legacy_responses = (self._is_openai_com()
                            and ("astra" in low
                                 or low in self._use_responses_endpoint))
        # Built-in floor (api.openai.com only): the shipped families below
        # refuse function tools on /v1/chat/completions outright — with a
        # reasoning effort AND, because the model applies a default effort of
        # its own, with thinking off too. With tools, they go to /v1/responses.
        shipped_tools = (self._is_openai_com() and has_tools
                         and is_shipped_tools_responses_model(oai_model))
        default_responses = legacy_responses or shipped_tools
        if not has_tools:
            return effort, legacy_responses

        endpoints = contract.get("endpoints")
        endpoints = endpoints if isinstance(endpoints, dict) else {}

        def _perm(dialect: str):
            block = endpoints.get(dialect)
            if isinstance(block, dict):
                v = block.get("reasoning_with_tools")
                if isinstance(v, bool):
                    return v
            return None

        chat_perm = _perm("chat_completions")
        resp_perm = _perm("responses")
        if effort is not None:
            if chat_perm is False:
                if resp_perm is True:
                    return effort, True
                raise RuntimeError(
                    "%s: reasoning with tools is refused by the endpoint contract "
                    "for %s (neither dialect permits it)." % (self.name, oai_model))
            if resp_perm is False:
                return effort, False
            return effort, default_responses
        # No effort requested: an explicit denial of responses still steers the
        # dialect back to chat, but it never refuses the turn (that stays an
        # effort-time decision, exactly as today).
        if resp_perm is False and chat_perm is not False:
            return effort, False
        return effort, default_responses

    @staticmethod
    def _effort_from_budget(budget_tokens) -> str | None:
        """Translate the agent's continuous thinking budget (Claude/Gemini
        dialect) into OpenAI's discrete tiers. No budget -> no opinion (let
        the model default)."""
        if not budget_tokens:
            return None
        if budget_tokens <= 2048:
            return "low"
        if budget_tokens <= 8192:
            return "medium"
        return "high"

    @staticmethod
    def _cache_key(sys_text: str) -> str:
        import hashlib
        return "galadriel-" + hashlib.sha256(sys_text.encode("utf-8")).hexdigest()[:24]

    async def _complete_responses(self, *, oai_model, max_tokens, sys_text, tools, messages, thinking=None, model=None, effort=None):
        """Responses API dialect (/v1/responses). Supports reasoning AND function tools
        natively on reasoning families (e.g. gpt-6-astra)."""
        import json as _json
        input_items = _anthropic_messages_to_responses_input(messages)

        # Vision guard: refuse BEFORE the API call if this brain is text-only
        _guard_model = model or oai_model
        if not self._supports_vision_for(_guard_model) and _has_user_images(messages):
            raise ProviderVisionError(
                self.name + ": " + _guard_model + " is text-only and cannot see images. "
                "Switch to a vision-capable brain to use screenshots and look().")

        body = {
            "model": oai_model,
            "input": input_items,
            "max_output_tokens": max_tokens,
        }
        if sys_text:
            place_responses_system(body, oai_model, sys_text)  # GPT-6.2+: never uncached `instructions`
            if self._is_openai_com():
                body["prompt_cache_key"] = self._cache_key(sys_text)
        resp_tools = _anthropic_tools_to_responses(tools)
        if resp_tools:
            body["tools"] = resp_tools
        if effort and effort != "none":
            body["reasoning"] = {"effort": effort}

        r = await _post_with_retry(self._client, self.base_url + "/responses",
                                   json=body, headers=self._headers())
        if r.status_code == 401:
            raise ProviderAuthError(
                self.name + ": the endpoint rejected the key (HTTP 401). Check OPENAI_API_KEY.")
        if r.status_code != 200:
            exc = RuntimeError("%s HTTP %s: %s" % (self.name, r.status_code, r.text[:200]))
            exc.status_code = r.status_code
            raise exc
        data = r.json()

        out_blocks = []
        for item in data.get("output", []) or []:
            itype = item.get("type")
            if itype == "function_call":
                fn_name = item.get("name")
                raw_args = item.get("arguments") or "{}"
                try:
                    args = _json.loads(raw_args)
                    if not isinstance(args, dict):
                        args = {"_raw": raw_args}
                except (ValueError, TypeError):
                    args = {"_raw": raw_args}
                out_blocks.append(_NovaBlock(tool_use={
                    "id": item.get("call_id") or item.get("id") or ("call_%d" % len(out_blocks)),
                    "name": fn_name,
                    "input": args,
                }))
            elif itype == "message":
                for c in item.get("content", []) or []:
                    if c.get("type") == "output_text":
                        out_blocks.append(_NovaBlock(text=c.get("text", "")))

        if not out_blocks:
            out_blocks = [_NovaBlock(text="")]

        finish = "end_turn"
        if data.get("status") == "incomplete":
            _why = (data.get("incomplete_details") or {}).get("reason")
            finish = {"max_output_tokens": "max_tokens",
                      "content_filter": "refusal"}.get(_why, "end_turn")
        if finish != "refusal" and any(getattr(b, "type", None) == "tool_use" for b in out_blocks):
            finish = "tool_use"

        u = data.get("usage", {}) or {}
        cached, written = ((u.get("input_tokens_details") or {}).get(k, 0) or 0 for k in ("cached_tokens", "cache_write_tokens"))
        prompt = u.get("input_tokens", 0) or 0
        resp = _NovaResponse(out_blocks, finish,
                             max(prompt - cached - written, 0),
                             u.get("output_tokens", 0) or 0)
        resp.usage.cache_read_input_tokens, resp.usage.cache_creation_input_tokens = cached, written
        resp.model = data.get("model") or oai_model
        resp.status_usage_available = bool(data.get("usage"))
        return resp


    async def complete(self, *, model, max_tokens, system, tools, messages,
                       thinking=None):
        import json as _json
        oai_model = self._pick_model(model)

        # Vision guard: refuse BEFORE the API call if this brain is text-only
        if not self._supports_vision_for(model) and _has_user_images(messages):
            raise ProviderVisionError(
                self.name + ": " + model + " is text-only and cannot see images. "
                "Switch to a vision-capable brain to use screenshots and look().")

        sys_text = _anthropic_system_to_text(system)
        # Resolve the reasoning contract for the ACTUAL model about to be sent —
        # every request, never a prior selection — and derive both the effort and
        # the dialect from the same contract before any byte leaves.
        from harness import provider_table
        contract = provider_table.reasoning_for(self.name, oai_model)
        oai_tools = _anthropic_tools_to_openai(tools)
        effort, use_responses = self._reasoning_plan(
            oai_model, contract, thinking, bool(oai_tools))
        if use_responses:
            return await self._complete_responses(
                oai_model=oai_model, max_tokens=max_tokens, sys_text=sys_text,
                tools=tools, messages=messages, thinking=thinking, model=model,
                effort=effort)
        oai_messages = []
        if sys_text:
            oai_messages.append({"role": "system", "content": sys_text})
        oai_messages.extend(_anthropic_messages_to_openai(messages))
        body = {"model": oai_model, "messages": oai_messages,
                self._max_tokens_param(): max_tokens}
        if oai_tools:
            body["tools"] = oai_tools
        if effort:
            body["reasoning_effort"] = effort
        if sys_text and self._is_openai_com():
            body["prompt_cache_key"] = self._cache_key(sys_text)

        r = await _post_with_retry(self._client, self.base_url + "/chat/completions",
                                   json=body, headers=self._headers())
        if r.status_code == 401:
            # TERMINAL: the key is provably dead — not a rung to step past.
            _hint = "NEBIUS_API_KEY" if self.name == "nebius" else ("MISTRAL_API_KEY" if self.name == "mistral" else ("BERGET_API_KEY" if self.name == "berget" else ("MELIOUS_API_KEY" if self.name == "melious" else "OPENAI_API_KEY")))
            raise ProviderAuthError(
                self.name + ": the endpoint rejected the key (HTTP 401). "
                f"Check {_hint}.")
        if (self._is_openai_com() and oai_tools
                and is_chat_tools_responses_400(r.status_code, r.text)):
            # Chat refuses function tools for this family: learn the endpoint and
            # re-send on /v1/responses. Any other 400 is a real error, never a route.
            self._use_responses_endpoint.add(oai_model.lower())
            log.info("%s refuses tools on chat — retrying on /v1/responses." % oai_model)
            return await self._complete_responses(
                oai_model=oai_model, max_tokens=max_tokens, sys_text=sys_text,
                tools=tools, messages=messages, thinking=thinking, model=model,
                effort=effort)
        if r.status_code != 200:
            exc = RuntimeError("%s HTTP %s: %s" % (
                self.name, r.status_code, r.text[:200]))
            exc.status_code = r.status_code   # feeds _is_fallback_worthy
            raise exc
        data = r.json()

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message", {}) or {}
        out_blocks = []
        if msg.get("content"):
            out_blocks.append(_NovaBlock(text=msg["content"]))
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {}) or {}
            try:
                args = _json.loads(fn.get("arguments") or "{}")
                if not isinstance(args, dict):
                    args = {"_raw": fn.get("arguments")}
            except (ValueError, TypeError):
                # Compatible servers sometimes emit broken argument JSON. The
                # cascade degrades to an is_error tool result; it must not
                # die here.
                args = {"_raw": fn.get("arguments")}
            out_blocks.append(_NovaBlock(tool_use={
                "id": tc.get("id") or "oai_call_%d" % len(out_blocks),
                "name": fn.get("name"), "input": args}))
        if not out_blocks:
            out_blocks = [_NovaBlock(text="")]

        finish = {"tool_calls": "tool_use", "length": "max_tokens",
                  "content_filter": "refusal"}.get(
            choice.get("finish_reason"), "end_turn")
        if finish != "refusal" and any(getattr(b, "type", None) == "tool_use" for b in out_blocks):
            finish = "tool_use"

        u = data.get("usage", {}) or {}
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
        prompt = u.get("prompt_tokens", 0) or 0
        # Honest accounting: OpenAI's prompt_tokens INCLUDES the cached share.
        # Report uncached input + cache_read separately, the way the Anthropic
        # path does, so /status and the cost panel compare like with like.
        resp = _NovaResponse(out_blocks, finish,
                             max(prompt - cached, 0),
                             u.get("completion_tokens", 0) or 0)
        resp.usage.cache_read_input_tokens = cached
        resp.model = data.get("model") or oai_model
        resp.status_usage_available = bool(data.get("usage"))
        return resp

    def usage(self, raw) -> Usage:
        u = raw.usage
        return {"input": u.input_tokens,
                "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,  # GPT-5.6+ bills writes
                "output": u.output_tokens}

    async def list_models(self) -> list[dict]:
        """Models THIS key may use, per GET /v1/models — powers the /model
        dial. On api.openai.com the catalogue is filtered to chat-capable
        families (embeddings, audio, image and moderation ids are not brains);
        compatible servers return whatever they host, unfiltered."""
        r = await self._client.get(self.base_url + "/models", headers=self._headers())
        if r.status_code == 401:
            _hint = "NEBIUS_API_KEY" if self.name == "nebius" else ("MISTRAL_API_KEY" if self.name == "mistral" else ("BERGET_API_KEY" if self.name == "berget" else ("MELIOUS_API_KEY" if self.name == "melious" else "OPENAI_API_KEY")))
            raise ProviderAuthError(self.name + f": the endpoint rejected the key (HTTP 401). Check {_hint}.")
        r.raise_for_status()
        data = r.json().get("data", []) or []
        out = []
        for m in data:
            mid = m.get("id") or ""
            if not mid:
                continue
            if self._is_openai_com():
                low = mid.lower()
                if not low.startswith(self._OWN_MODEL_PREFIXES):
                    continue
                if any(x in low for x in ("embedding", "audio", "realtime", "tts",
                                          "transcribe", "image", "moderation",
                                          "search", "instruct")):
                    continue
            out.append({"id": mid,
                        "display_name": mid,
                        "created_at": str(m.get("created") or "")})
        out.sort(key=lambda x: x["created_at"], reverse=True)
        return out


class LocalProvider(OpenAIProvider):
    """The keyless local brain: Ollama / LM Studio / vLLM / llama.cpp on your own
    machine via their OpenAI-compatible endpoint. Prompts never leave the hardware,
    and it NEVER borrows OPENAI_API_KEY — one secret, one purpose (LOCAL_API_KEY)."""

    name = "local"
    _default_base = "http://localhost:11434/v1"

    def __init__(self, *, api_key=None, base_url=None, model=None):
        super().__init__(
            api_key=api_key or os.environ.get("LOCAL_API_KEY") or "local",
            base_url=base_url or os.environ.get("LOCAL_BASE_URL"),
            model=model or os.environ.get("LOCAL_MODEL"))


class CustomEndpointProvider(OpenAIProvider):
    """Any OpenAI-compatible endpoint the user names: OpenRouter, DeepSeek,
    Groq, xAI, Mistral, a vLLM box in the closet. base_url is REQUIRED —
    'custom' with no endpoint is a question, not an attachment."""

    name = "custom"

    def __init__(self, *, api_key=None, base_url=None, model=None):
        base = base_url or os.environ.get("OPENAI_BASE_URL") or ""
        if not base:
            raise RuntimeError(
                "CustomEndpointProvider needs OPENAI_BASE_URL — the endpoint "
                "that speaks /chat/completions.")
        super().__init__(api_key=api_key, base_url=base, model=model)


class MeliousProvider(OpenAIProvider):
    """The European door: Melious's OpenAI-compatible API — direct.

    Melious (Sovereign European AI, api.melious.ai) routes inference across
    nine EU providers in eight countries, runs only open-weight models
    (DeepSeek, Qwen, Kimi, Mistral, Llama, gpt-oss, GLM …), and returns an
    `environment_impact` block on every response. One key, sixty-plus
    models, EU-only inference — no US or APAC fallback.

    Same class shape as OpenAIProvider (Melious deliberately speaks the
    OpenAI dialect), pinned to its own base URL and its own key slot so
    it never collides with a direct-OpenAI attachment. Model IDs may
    carry a routing suffix — ``:speed``, ``:price``, ``:eco`` — to bias
    which provider answers.
    """

    name = "melious"
    _default_base = "https://api.melious.ai/v1"

    def __init__(self, *, api_key=None, base_url=None, model=None):
        key = api_key or os.environ.get("MELIOUS_API_KEY") or ""
        if not key:
            raise RuntimeError(
                "MeliousProvider needs MELIOUS_API_KEY (paste it on /keys, "
                "or set AGENT_PROVIDER to another brain).")
        # OpenAIProvider reads OPENAI_API_KEY from env when api_key is falsy;
        # we force the Melious key through the api_key parameter so the two
        # slots never cross-talk.
        super().__init__(api_key=key,
                         base_url=base_url or self._default_base,
                         model=model or os.environ.get("MELIOUS_MODEL"))


class NebiusProvider(OpenAIProvider):
    """The European sovereign door: Nebius Token Factory (api.studio.nebius.ai).

    Direct serverless inference for DeepSeek (V4-Pro, V4-Flash, R1, V3), Qwen,
    and open-weight powerhouses hosted in Mäntsälä, Finland under EU jurisdiction.
    Speaks the OpenAI chat/completions dialect.
    """

    name = "nebius"
    # Vision-capable DeepSeek models on Nebius. V4.1 Flash is the only
    # multimodal DeepSeek on Nebius; V4 Pro / V3 are text-only.
    _VISION_MODEL_PREFIXES = ("deepseek-ai/DeepSeek-V4.1",)

    def _model_supports_vision(self, model_id):
        """Per-model vision gate: V4.1 Flash sees images; V4 Pro does not."""
        low = (model_id or "").lower()
        return any(low.startswith(p.lower()) for p in self._VISION_MODEL_PREFIXES)
    _default_base = "https://api.studio.nebius.ai/v1"

    def __init__(self, *, api_key=None, base_url=None, model=None):
        key = api_key or os.environ.get("NEBIUS_API_KEY") or ""
        if not key:
            raise RuntimeError(
                "NebiusProvider needs NEBIUS_API_KEY. Set it in your keyring or environment."
            )
        super().__init__(
            api_key=key,
            base_url=base_url or os.environ.get("NEBIUS_BASE_URL") or self._default_base,
            model=model or os.environ.get("NEBIUS_MODEL") or "deepseek-ai/DeepSeek-V3",
        )


class MistralProvider(OpenAIProvider):
    """The European sovereign door: Mistral (api.mistral.ai).

    Direct serverless inference for Mistral's own models (mistral-medium,
    mistral-small, ministral, pixtral, codestral, magistral, ...) hosted in
    the EU under EU jurisdiction. Speaks the OpenAI chat/completions dialect.
    """

    name = "mistral"
    _default_base = "https://api.mistral.ai/v1"
    # Vision-capable Mistral models. Pixtral is multimodal; the medium/small
    # and ministral families see images too. Codestral, magistral, mistral-code
    # and friends are text-only.
    _VISION_MODEL_PREFIXES = ("mistral-medium", "mistral-small", "ministral", "pixtral")

    def _model_supports_vision(self, model_id):
        """Per-model vision gate: medium/small/ministral/pixtral see images."""
        low = (model_id or "").lower()
        return any(low.startswith(p.lower()) for p in self._VISION_MODEL_PREFIXES)

    def __init__(self, *, api_key=None, base_url=None, model=None):
        key = api_key or os.environ.get("MISTRAL_API_KEY") or ""
        if not key:
            raise RuntimeError(
                "MistralProvider needs MISTRAL_API_KEY. Set it in your keyring or environment."
            )
        super().__init__(
            api_key=key,
            base_url=base_url or os.environ.get("MISTRAL_BASE_URL") or self._default_base,
            model=model or os.environ.get("MISTRAL_MODEL") or "mistral-medium-latest",
        )


class BergetProvider(OpenAIProvider):
    """The Swedish sovereign door: Berget AI (api.berget.ai).

    EU-hosted (Sweden) inference for open models (Gemma, Kimi, GLM, Qwen, ...)
    under EU jurisdiction. Speaks the OpenAI chat/completions dialect with tool
    calling. The catalogue lists Berget rows as "berget:<id>"; the API wants the
    bare id, so the prefix is stripped before the call.
    """

    name = "berget"
    _default_base = "https://api.berget.ai/v1"
    # Vision-capable Berget model families. The rest are text-only.
    _VISION_MODEL_MARKERS = ("gemma-4", "kimi-k3", "glm-5", "qwen3.8")

    def _model_supports_vision(self, model_id):
        """Per-model vision gate: gemma-4/kimi-k3/glm-5/qwen3.8 see images."""
        low = (model_id or "").lower()
        if low.startswith("berget:"):
            low = low[len("berget:"):]
        return any(m in low for m in self._VISION_MODEL_MARKERS)

    def _pick_model(self, requested: str | None) -> str:
        """Strip the catalogue's "berget:" route prefix before the API call."""
        picked = super()._pick_model(requested)
        if picked and picked.startswith("berget:"):
            picked = picked[len("berget:"):]
        return picked

    def __init__(self, *, api_key=None, base_url=None, model=None):
        key = api_key or os.environ.get("BERGET_API_KEY") or ""
        if not key:
            raise RuntimeError(
                "BergetProvider needs BERGET_API_KEY. Set it in your keyring or environment."
            )
        super().__init__(
            api_key=key,
            base_url=base_url or os.environ.get("BERGET_BASE_URL") or self._default_base,
            model=model or os.environ.get("BERGET_MODEL") or "google/gemma-4-31B-it",
        )


class AedelgardProvider:
    """The body thinks via the Aedelgard broker as its provider endpoint — one
    key (aedk), no sk-ant-. The 'killer' one-key onboarding.

    The body owns its soul + memory locally and assembles its OWN Anthropic-
    shaped request (system, tools, messages). This provider forwards that
    request verbatim to the broker's transparent completion relay
    (POST /v1/relay/complete), authenticating with the device token minted from
    the aedk. The broker injects the metered Claude key server-side and returns
    the raw Anthropic response, which we rebuild into a real anthropic.types
    Message — so the agent's tool cascade (stop_reason/.type/.name/.input/.id)
    walks a relayed turn IDENTICALLY to a direct Anthropic turn.

    ── ONE KEY, the killer onboarding ──────────────────────────────────────
    The aedk (the Aedelgard registration key) is the ONLY secret the user pastes.
    A device token is short-lived (~1h TTL, fingerprint-bound) and must be minted
    from the aedk via POST /v1/sessions and SILENTLY RE-MINTED when it expires.
    This provider owns that whole lifecycle, so "paste your key once" is true,
    not hollow: the body keeps thinking for as long as the aedk is valid.

    Config (env), two ways:
      Preferred (true one-key):
        AEDELGARD_BROKER_URL  — broker base, e.g. https://hq.aedelgard.com
        AEDELGARD_AEDK        — the registration key (aedk…); provider self-mints
        AEDELGARD_DEVICE_FINGERPRINT — optional; a stable per-install fingerprint
                                       is derived + persisted if unset
      Legacy/advanced (pre-minted token, no self-mint):
        AEDELGARD_DEVICE_TOKEN  — a device token you minted yourself
        AEDELGARD_DEVICE_FINGERPRINT — the fingerprint bound into that token

    Honest cost (named, not hidden): relaying puts Aedelgard in the in-flight
    inference path — the broker sees the prompt in transit while forwarding it.
    Blind at rest; not operator-blind in-flight. The BYO-key path (AnthropicProvider
    et al.) avoids this by talking to the model directly. This is the documented
    trade of one-key convenience."""

    name = "aedelgard"

    def __init__(self, *, broker_url: str | None = None,
                 device_token: str | None = None,
                 device_fingerprint: str | None = None,
                 aedk: str | None = None):
        import httpx
        self.broker_url = (broker_url or os.environ.get("AEDELGARD_BROKER_URL", "")).rstrip("/")
        self.aedk = aedk or os.environ.get("AEDELGARD_AEDK", "")
        self.device_fingerprint = (device_fingerprint
                                   or os.environ.get("AEDELGARD_DEVICE_FINGERPRINT", "")
                                   or self._stable_fingerprint())
        # A pre-minted token (legacy/advanced) short-circuits self-minting.
        self.device_token = device_token or os.environ.get("AEDELGARD_DEVICE_TOKEN", "")
        if not self.broker_url:
            raise RuntimeError(
                "AedelgardProvider needs AEDELGARD_BROKER_URL. Or set "
                "AGENT_PROVIDER=anthropic to use a direct key."
            )
        if not self.device_token and not self.aedk:
            raise RuntimeError(
                "AedelgardProvider needs either AEDELGARD_AEDK (one-key: the "
                "provider mints + refreshes device tokens for you) or a "
                "pre-minted AEDELGARD_DEVICE_TOKEN. Or AGENT_PROVIDER=anthropic."
            )
        self._httpx = httpx
        # NOTE: do NOT cache an httpx.AsyncClient on self here. The Tower serves
        # each chat request on its own short-lived loop; a client bound to the
        # loop alive at construction raises "Event loop is closed" on the next
        # request. We open a fresh client per complete() — always the live loop.

    @staticmethod
    def _stable_fingerprint() -> str:
        """A stable per-install device fingerprint. Persisted under the body's
        data dir so the same machine re-mints against the same fingerprint
        (the broker binds tokens to it). Falls back to a host-derived hash."""
        import hashlib
        from pathlib import Path
        # Honour the native body's data dir if present; else a dotfile in HOME.
        base = os.environ.get("AEDELGARD_DATA_DIR") or os.environ.get("XDG_DATA_HOME")
        root = Path(base) if base else (Path.home() / ".aedelgard")
        try:
            root.mkdir(parents=True, exist_ok=True)
            fp_file = root / "device_fingerprint"
            if fp_file.exists():
                return fp_file.read_text(encoding="utf-8").strip()
            import uuid
            fp = hashlib.sha256(f"{uuid.getnode()}:{uuid.uuid4()}".encode()).hexdigest()[:32]
            fp_file.write_text(fp, encoding="utf-8")
            try:
                fp_file.chmod(0o600)
            except OSError:
                pass
            return fp
        except OSError:
            import uuid
            return hashlib.sha256(str(uuid.getnode()).encode()).hexdigest()[:32]

    async def _mint_device_token(self, client) -> None:
        """Exchange the aedk for a fresh device token via POST /v1/sessions.
        Raises if the aedk is invalid/revoked — same opaque 401 the broker
        gives (no oracle). Uses the caller's live (current-loop) httpx client."""
        if not self.aedk:
            raise RuntimeError(
                "Aedelgard device token expired and no AEDELGARD_AEDK is set to "
                "re-mint it. Re-paste your Aedelgard key."
            )
        # A device-made key never leaves the machine; its token goes instead.
        r = await client.post(f"{self.broker_url}/v1/sessions", json={
            "registration_key": wire(self.aedk), "device_fingerprint": self.device_fingerprint})
        if r.status_code != 200:
            detail = ""
            try:
                detail = r.json().get("error", "")
            except Exception:
                detail = r.text[:160]
            exc_cls = ProviderAuthError if r.status_code in (401, 403) else RuntimeError
            raise exc_cls(
                f"Aedelgard session mint HTTP {r.status_code}: {detail} "
                "(check your AEDELGARD_AEDK)."
            )
        self.device_token = r.json().get("device_token", "")
        if not self.device_token:
            raise RuntimeError("Aedelgard /v1/sessions returned no device_token")

    async def complete(self, *, model, max_tokens, system, tools, messages,
                       thinking=None):
        from anthropic.types import Message
        # Open a fresh client bound to the CURRENT event loop (see __init__ note).
        async with self._httpx.AsyncClient(
            # Read window clears the broker ALB but no longer freezes the mind
            # (field: 2026-09-22). Overridable via AGENT_HTTP_READ_TIMEOUT.
            timeout=_client_timeout()
        ) as client:
            # Ensure we hold a token (mint from aedk on first use).
            if not self.device_token:
                await self._mint_device_token(client)
            payload = {
                "model": model,
                "max_tokens": max_tokens,
                "system": system,
                "tools": tools,
                "messages": messages,
            }
            if cleaned := sanitize_anthropic_thinking(thinking):
                payload["thinking"] = cleaned

            async def _post():
                headers = {"Authorization": f"Bearer {self.device_token}"}
                if self.device_fingerprint:
                    headers["X-Device-Fingerprint"] = self.device_fingerprint
                return await client.post(
                    f"{self.broker_url}/v1/relay/complete", json=payload, headers=headers,
                )

            r = await _post()
            # A 401 means the short-TTL token expired (or was revoked). If we own
            # an aedk, silently re-mint ONCE and retry — what makes one-key real.
            if r.status_code == 401 and self.aedk:
                await self._mint_device_token(client)
                r = await _post()
            # Consume the response while the client is still open.
            if r.status_code != 200:
                detail = ""
                try:
                    detail = r.json().get("error", "")
                except Exception:
                    detail = r.text[:160]
                d_lower = detail.lower()
                is_auth = (
                    r.status_code in (401, 402, 403)
                    or "does not serve inference" in d_lower
                    or "not set on broker" in d_lower
                    or "cannot serve aedk-only" in d_lower
                    or "provider_key_required" in d_lower
                )
                exc_cls = ProviderAuthError if is_auth else RuntimeError
                log.warning("Aedelgard relay HTTP %s: %s", r.status_code, detail)
                if is_auth:
                    msg = detail if "does not serve inference" in d_lower else (
                        "Aedelgard does not serve inference. Attach your provider key on /keys to power the thinking brain."
                    )
                    raise ProviderAuthError(msg)
                raise exc_cls(f"Aedelgard relay HTTP {r.status_code}: {detail}")
            raw = (relay := r.json()).get("response") or relay
            if not raw:
                raise RuntimeError("Aedelgard relay returned no response payload")
        # Rebuild a real Anthropic Message (provider parity), flooring relay gaps.
        floor = {"id": "", "type": "message", "role": "assistant", "model": model,
                 "stop_sequence": None, "usage": {"input_tokens": 0, "output_tokens": 0}}
        return Message.model_validate({**floor, **raw, "usage": {**floor["usage"], **(raw.get("usage") or {})}})

    def usage(self, raw) -> Usage:
        u = raw.usage
        return {
            "input": getattr(u, "input_tokens", 0),
            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
            "output": getattr(u, "output_tokens", 0),
        }


#: What an empty provider reply serializes to. Non-empty by construction: an
#: empty text block is a hard 400 on Anthropic ("text content blocks must be
#: non-empty") and one was minted here, tolerated by the OpenAI-compatible
#: family, poisoning the history that a later brain switch inherited.
_EMPTY_REPLY_PLACEHOLDER = "(the model returned no content)"


class _NovaBlock:
    """Anthropic-SDK-shaped content block so downstream serialization
    (_serialize_content via .model_dump) and the agent's tool-cascade reader
    (block.type/.name/.input/.id) keep working unchanged across an alternate
    brain. Carries either a text block or a tool_use block."""
    def __init__(self, *, text=None, tool_use=None):
        if tool_use is not None:
            self.type = "tool_use"
            self.id = tool_use["id"]
            self.name = tool_use["name"]
            self.input = tool_use["input"]
            self.text = None
            # Gemini 3.x: every functionCall part carries a thoughtSignature
            # that MUST be replayed verbatim on the next turn, or the API
            # rejects the whole request (400, found live 2026-09-04). It rides
            # in the stored history as an extra key on the tool_use dict; the
            # Anthropic path strips it (see _strip_foreign_keys).
            self.thought_signature = tool_use.get("thought_signature")
        else:
            self.type = "text"
            self.text = text
            self.thought_signature = None
    def model_dump(self, exclude_none=True):
        if self.type == "tool_use":
            d = {"type": "tool_use", "id": self.id,
                 "name": self.name, "input": self.input}
            if self.thought_signature:
                d["thought_signature"] = self.thought_signature
            return d
        # THE EMPTY-TEXT WOUND (2026-11-05): an empty response was minted as
        # _NovaBlock(text=""), and model_dump() then handed the wire
        # {"type": "text", "text": ""}. Anthropic refuses that shape outright
        # ("messages: text content blocks must be non-empty"), while the
        # OpenAI-compatible family tolerates it — so a buffer poisoned under
        # one brain killed the first call under the other.
        #
        # The sentinel keeps type "text": the cascade reader branches on
        # tool_use, and a tool_use-shaped sentinel would flip finish to
        # "tool_use" and send the agent hunting for a tool that does not exist.
        # So it serializes to a short NON-EMPTY placeholder instead — true to
        # what happened, harmless to every consumer of .text, and legal on
        # both wire formats. _strip_empty_text_blocks in the agent heals any
        # empty block that still arrives from elsewhere.
        if not str(self.text or "").strip():
            return {"type": "text", "text": _EMPTY_REPLY_PLACEHOLDER}
        return {"type": "text", "text": self.text}


class _NovaUsage:
    def __init__(self, in_tok, out_tok):
        self.input_tokens = in_tok
        self.output_tokens = out_tok
        self.cache_read_input_tokens = 0
        self.cache_creation_input_tokens = 0


class _NovaResponse:
    def __init__(self, blocks, stop_reason, in_tok, out_tok):
        self.content = blocks
        self.stop_reason = stop_reason
        self.usage = _NovaUsage(in_tok, out_tok)


def _anthropic_system_to_text(system):
    """Flatten Anthropic system blocks (list of {type,text,...}) to one string.
    This carries the SOUL + memory prefix verbatim into Nova — the mind, intact."""
    if isinstance(system, str):
        return system
    parts = []
    for b in system or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n\n".join(parts)


def _anthropic_tools_to_converse(tools):
    """Anthropic tool defs {name,description,input_schema} -> Bedrock Converse
    toolConfig. cache_control (an Anthropic-only caching marker) is dropped — it
    has no meaning to another brain (Discipline #2: don't smuggle one vendor's
    concepts into another)."""
    if not tools:
        return None
    specs = []
    for t in tools:
        spec = {
            "name": t["name"],
            "description": t.get("description", ""),
            "inputSchema": {"json": t.get("input_schema", {"type": "object"})},
        }
        specs.append({"toolSpec": spec})
    return {"tools": specs}


def _anthropic_messages_to_bedrock(messages):
    """Map Anthropic messages -> Bedrock Converse messages WITH tool parity.

    text        -> {"text": ...}
    tool_use    -> {"toolUse": {toolUseId, name, input}}     (assistant turn)
    tool_result -> {"toolResult": {toolUseId, content:[{text}]}}  (user turn)

    This is the brick that lets an alternate brain run the full tool cascade,
    not just answer in text. The agent appends Anthropic-shaped tool_result
    messages after running a tool; we round-trip them back into Converse here so
    the next complete() call continues the cascade."""
    out = []
    for m in messages:
        role = m["role"]
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": role, "content": [{"text": content or "(empty)"}]})
            continue
        blocks = []
        for blk in content:
            if not isinstance(blk, dict):
                blocks.append({"text": str(blk)}); continue
            t = blk.get("type")
            if t == "text":
                txt = blk.get("text", "")
                if txt:
                    blocks.append({"text": txt})
            elif t == "tool_use":
                blocks.append({"toolUse": {
                    "toolUseId": blk.get("id"),
                    "name": blk.get("name"),
                    "input": blk.get("input", {}),
                }})
            elif t == "tool_result":
                c = blk.get("content")
                txt = _flatten_tool_result_content(c)
                blocks.append({"toolResult": {
                    "toolUseId": blk.get("tool_use_id"),
                    "content": [{"text": txt or "(empty)"}],
                }})
        if not blocks:
            blocks = [{"text": "(empty)"}]
        out.append({"role": role, "content": blocks})
    return out


class BedrockNovaProvider:
    """Amazon Bedrock Nova via the Converse API. Cheapest brain in the account —
    used to PROVE the mind is portable, now with full tool parity (see notes)."""

    name = "bedrock-nova"

    def __init__(self, model_id=None, region=None):
        import boto3
        self.model_id = model_id or os.environ.get(
            "BEDROCK_MODEL_ID", "eu.amazon.nova-micro-v1:0")
        self.region = region or os.environ.get("AWS_REGION", "eu-north-1")
        self.client = boto3.client("bedrock-runtime", region_name=self.region)

    async def complete(self, *, model, max_tokens, system, tools, messages,
                       thinking=None):
        # `thinking` is accepted but not translated in v1 — no false parity.
        import asyncio
        sys_text = _anthropic_system_to_text(system)
        bedrock_msgs = _anthropic_messages_to_bedrock(messages)
        model_id = model or self.model_id
        kwargs = dict(
            modelId=model_id,
            messages=bedrock_msgs,
            inferenceConfig={"maxTokens": min(max_tokens, 4096), "temperature": 0.7},
        )
        if sys_text:
            kwargs["system"] = [{"text": sys_text}]
        tool_config = _anthropic_tools_to_converse(tools)
        if tool_config:
            kwargs["toolConfig"] = tool_config
        # boto3 is sync; run it off the event loop.
        resp = await asyncio.to_thread(self.client.converse, **kwargs)

        # Map the Converse response back into Anthropic-shaped blocks so the
        # agent's tool-cascade reader walks an alternate brain UNCHANGED.
        out_blocks = []
        for blk in resp["output"]["message"]["content"]:
            if "text" in blk:
                if blk["text"]:
                    out_blocks.append(_NovaBlock(text=blk["text"]))
            elif "toolUse" in blk:
                tu = blk["toolUse"]
                out_blocks.append(_NovaBlock(tool_use={
                    "id": tu["toolUseId"],
                    "name": tu["name"],
                    "input": tu.get("input", {}),
                }))
        if not out_blocks:
            out_blocks = [_NovaBlock(text="")]

        # Converse stopReason "tool_use" -> Anthropic "tool_use"; everything
        # else folds to "end_turn" (the agent only branches on those two + the
        # Anthropic-side max_tokens it never receives from Nova).
        stop = {"tool_use": "tool_use", "max_tokens": "max_tokens",
                "guardrail_intervened": "refusal",
                "content_filtered": "refusal"}.get(resp.get("stopReason"), "end_turn")
        u = resp.get("usage", {})
        result = _NovaResponse(out_blocks, stop,
                               u.get("inputTokens", 0), u.get("outputTokens", 0))
        result.model = model_id
        result.status_usage_available = bool(u)
        return result

    def usage(self, raw) -> Usage:
        u = raw.usage
        return {"input": u.input_tokens, "cache_read": 0,
                "cache_write": 0, "output": u.output_tokens}

# ── Gemini — a second BYO brain, direct to Google (we are not on the wire) ─────
#
# The thesis made visible across a genuinely different vendor: swap the brain,
# keep the mind. Talks to Google's generateContent REST API directly via httpx
# (no new SDK dependency). BYO key, so the
# body is operator-blind by construction on this path: plaintext goes from the
# user's machine straight to Google; we are not on the wire.
#
# Mapping (same discipline as the Bedrock-Nova brick — full tool parity):
#   system blocks      -> system_instruction (flattened text; the mind, intact)
#   anthropic tools    -> tools[].function_declarations[]
#   role "assistant"   -> "model"; "user" stays "user"
#   text               -> {"text": ...}
#   tool_use           -> {"functionCall": {name, args}}        (model turn)
#   tool_result        -> {"functionResponse": {name, response}} (user turn)
# Gemini's functionResponse needs the function NAME, but Anthropic tool_result
# carries only tool_use_id — so we first index id->name from prior tool_use
# blocks, then resolve each tool_result against it.

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


def _gemini_schema(node):
    """Gemini's parameters are an OpenAPI subset: "type" must be ONE string.
    JSON Schema allows a list ("type": ["integer", "string"], the plan tool's
    `item`), and Gemini answers that with HTTP 400 "Proto field is not
    repeating" on EVERY turn, so a mind switched to Gemini goes mute.
    Collapse a list to one type ("string" when offered, since it carries any
    scalar and our handlers coerce; else the first non-null) and map "null"
    to nullable. Recursive, and it never mutates the caller's schema."""
    if isinstance(node, list):
        return [_gemini_schema(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {k: _gemini_schema(v) for k, v in node.items()}
    t = out.get("type")
    if isinstance(t, list):
        kinds = [k for k in t if k != "null"]
        out["type"] = ("string" if "string" in kinds
                       else (kinds[0] if kinds else "string"))
        if "null" in t:
            out["nullable"] = True
    return out


def _anthropic_tools_to_gemini(tools):
    """Anthropic tool defs -> Gemini function_declarations. cache_control and
    other Anthropic-only keys are dropped (Discipline #2)."""
    if not tools:
        return None
    decls = []
    for t in tools:
        schema = _gemini_schema(t.get("input_schema", {"type": "object"}))
        decls.append({
            "name": t["name"],
            "description": t.get("description", ""),
            "parameters": schema,
        })
    return [{"function_declarations": decls}]


def _index_tool_names(messages):
    """Map tool_use id -> tool name across all assistant messages, so a later
    tool_result (which only has the id) can be turned into a Gemini
    functionResponse (which needs the name)."""
    id_to_name = {}
    for m in messages:
        content = m.get("content")
        if not isinstance(content, list):
            continue
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") == "tool_use":
                id_to_name[blk.get("id")] = blk.get("name")
    return id_to_name


# Gemini 3 accepts this documented dummy signature for functionCall parts that
# were NOT produced by Gemini (e.g. history minted by Claude before a brain
# swap) — without it the API 400s on the first replayed Claude tool call.
_GEMINI_DUMMY_SIGNATURE = "skip_thought_signature_validator"


def _gemini_image_part(blk):
    """Anthropic image block {source:{type:base64,media_type,data}} -> Gemini inlineData."""
    src = blk.get("source") or {}
    if src.get("type") == "base64" and src.get("data"):
        return {"inlineData": {"mimeType": src.get("media_type", "image/png"),
                               "data": src["data"]}}
    return None


def _anthropic_messages_to_gemini(messages):
    """Map Anthropic messages -> Gemini contents WITH tool parity.
    Vision-aware (2026-09-04): image blocks become inlineData parts instead of
    a str()'d base64 dump; tool_result LIST content is joined as text, its
    images lifted out as sibling parts; thinking blocks are dropped (they are
    another brain's private reasoning, never replayed across vendors)."""
    id_to_name = _index_tool_names(messages)
    out = []
    for m in messages:
        role = "model" if m["role"] == "assistant" else "user"
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": role, "parts": [{"text": content or " "}]})
            continue
        parts = []
        for blk in content:
            if not isinstance(blk, dict):
                parts.append({"text": str(blk)}); continue
            t = blk.get("type")
            if t == "text":
                txt = blk.get("text", "")
                if txt:
                    parts.append({"text": txt})
            elif t == "image":
                ip = _gemini_image_part(blk)
                if ip:
                    parts.append(ip)
            elif t in ("thinking", "redacted_thinking"):
                continue
            elif t == "tool_use":
                fc = {"functionCall": {
                    "name": blk.get("name"),
                    "args": blk.get("input", {}) or {},
                }}
                fc["thoughtSignature"] = blk.get("thought_signature") or _GEMINI_DUMMY_SIGNATURE
                parts.append(fc)
            elif t == "tool_result":
                c = blk.get("content")
                images = []
                if isinstance(c, list):
                    texts = []
                    for sub in c:
                        if isinstance(sub, dict) and sub.get("type") == "text":
                            texts.append(sub.get("text", ""))
                        elif isinstance(sub, dict) and sub.get("type") == "image":
                            ip = _gemini_image_part(sub)
                            if ip:
                                images.append(ip)
                                texts.append("[image attached below]")
                        else:
                            texts.append(str(sub))
                    txt = "\n".join(x for x in texts if x)
                else:
                    txt = c if isinstance(c, str) else ("" if c is None else str(c))
                name = id_to_name.get(blk.get("tool_use_id"), "unknown_tool")
                parts.append({"functionResponse": {
                    "name": name,
                    "response": {"result": txt or "(empty)"},
                }})
                parts.extend(images)
        if not parts:
            parts = [{"text": " "}]
        out.append({"role": role, "parts": parts})
    return out


class GeminiProvider:
    """Google Gemini via generateContent REST. BYO key, direct to Google —
    operator-blind by construction (we are not on the wire). Proves the mind is
    portable across a second, genuinely different vendor."""

    name = "gemini"

    def __init__(self, *, api_key: str | None = None, model: str | None = None):
        import httpx
        self.api_key = (api_key or os.environ.get("GEMINI_API_KEY")
                        or os.environ.get("GOOGLE_API_KEY") or "")
        if not self.api_key:
            raise RuntimeError(
                "GeminiProvider needs GEMINI_API_KEY (or GOOGLE_API_KEY). "
                "Or set AGENT_PROVIDER=anthropic to use a Claude key."
            )
        self.default_model = model or os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
        # Gemini 2.5 models "think" by default, burning the output budget on
        # hidden reasoning. GEMINI_THINKING_BUDGET controls it: 0 disables it
        # (fast, cheap — the default here), -1 lets the model decide.
        self.thinking_budget = _env_int("GEMINI_THINKING_BUDGET", 0)
        # No hardcoded 120s here: a long Gemini turn must be allowed to think.
        # GEMINI_HTTP_READ_TIMEOUT overrides just this provider; otherwise we
        # inherit the shared AGENT_HTTP_READ_TIMEOUT / _DEFAULT_READ_TIMEOUT.
        gem_read = os.environ.get("GEMINI_HTTP_READ_TIMEOUT")
        try:
            timeout = (httpx.Timeout(float(gem_read), connect=10.0)
                       if gem_read else _client_timeout())
        except ValueError:
            timeout = _client_timeout()
        self._client = httpx.AsyncClient(timeout=timeout)
        # Some 2.5-class models reject budget 0 ("only works in thinking mode");
        # learn which ones mandate thinking from their 400, once per model.
        self._requires_thinking: set[str] = set()
        # Models that refuse explicit caching ("not supported for models/..."),
        # learned once per model so cachedContents is never POSTed again.
        self._no_explicit_cache: set[str] = set()
        
        # Stateful explicit cache mapping (hash -> Google cachedContent name)
        self._cache_map: dict[str, str] = {}
        self._last_cache_write = False

    async def _post(self, gem_model: str, body: dict) -> "httpx.Response":
        url = f"{_GEMINI_API_BASE}/models/{gem_model}:generateContent"
        return await _post_with_retry(
            self._client, url,
            json=body, headers={"x-goog-api-key": self.api_key},
        )

    async def _get_or_create_cache(self, gem_model: str, stable_text: str, gem_tools: list | None) -> str | None:
        if not stable_text or len(stable_text) < 4000:
            return None
        if uses_gemini_implicit_cache(gem_model):
            # gemini-4* caches the stable prefix on its own; the handle is dead weight.
            return None

        if gem_model in self._no_explicit_cache:
            return None
            
        import hashlib
        import json
        raw = stable_text + (json.dumps(gem_tools, sort_keys=True) if gem_tools else "")
        h = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        
        if h in self._cache_map:
            return self._cache_map[h]
            
        url = f"{_GEMINI_API_BASE}/cachedContents"
        payload = {
            "model": f"models/{gem_model}",
            "systemInstruction": {"parts": [{"text": stable_text}]},
            "ttl": "3600s",
        }
        if gem_tools:
            payload["tools"] = gem_tools
            
        r = await self._client.post(
            url, json=payload, headers={"x-goog-api-key": self.api_key},
            timeout=30.0
        )
        if r.status_code == 200:
            name = r.json()["name"]
            self._cache_map[h] = name
            self._last_cache_write = True
            log.info(f"Gemini cached context created: {name} for {gem_model}")
            return name
        elif r.status_code == 400 and "not supported" in r.text.lower():
            self._no_explicit_cache.add(gem_model)
            log.info(f"Gemini model {gem_model} does not support explicit caching — using implicit caching.")
            return None
        elif r.status_code == 400 and "too small" in r.text.lower():
            return None
        else:
            log.warning(f"Gemini cache creation failed {r.status_code}: {r.text[:200]}")
            return None

    async def complete(self, *, model, max_tokens, system, tools, messages,
                       thinking=None):
        # `model` is normally the agent's own Anthropic id — Gemini ignores that
        # and uses its default, but a caller that DOES name a real Gemini id
        # (the cross-provider /supreme pick) is honoured, not substituted.
        gem_model = model if model and "gemini" in model.lower() else self.default_model
        gen_cfg = {"maxOutputTokens": max_tokens}
        # gemini-4* speaks thinkingLevel, 2.5 keeps thinkingBudget, and a model
        # that already said it mandates thinking gets no forced config at all.
        thinking_cfg = gemini_thinking_config(
            gem_model, thinking, self.thinking_budget, self._requires_thinking)
        if thinking_cfg:
            gen_cfg["thinkingConfig"] = thinking_cfg

        gem_tools = _anthropic_tools_to_gemini(tools)

        stable_text = ""
        dynamic_text = ""
        if isinstance(system, list):
            for b in system:
                if b.get("cache_control"):
                    stable_text += b.get("text", "") + "\n\n"
                else:
                    dynamic_text += b.get("text", "") + "\n\n"
            stable_text = stable_text.strip()
            dynamic_text = dynamic_text.strip()
        else:
            dynamic_text = _anthropic_system_to_text(system)

        cache_name = await self._get_or_create_cache(gem_model, stable_text, gem_tools) if stable_text else None
        # Stable prefix only in systemInstruction; volatile text rides turn one.
        system_instruction, injection = build_gemini_prompt_parts(
            stable_text, dynamic_text, cache_name)

        gem_messages = _anthropic_messages_to_gemini(messages)
        if injection:
            if gem_messages and gem_messages[0]["role"] == "user":
                gem_messages[0]["parts"].insert(0, {"text": injection})
            else:
                gem_messages.insert(0, {"role": "user", "parts": [{"text": injection}]})

        body = {"contents": gem_messages, "generationConfig": gen_cfg}
        if cache_name:
            body["cachedContent"] = cache_name
        else:
            if system_instruction:
                body["systemInstruction"] = system_instruction
            if gem_tools:
                body["tools"] = gem_tools

        r = await self._post(gem_model, body)
        
        # Auto-heal cache misses (TTL expired on Google's side)
        if r.status_code in (400, 404) and "cache" in r.text.lower() and cache_name:
            log.warning(f"Gemini cached content {cache_name} invalid, retrying without cache.")
            for k, v in list(self._cache_map.items()):
                if v == cache_name:
                    del self._cache_map[k]
            body.pop("cachedContent", None)
            if stable_text:
                body["systemInstruction"] = {"parts": [{"text": stable_text}]}
            if gem_tools:
                body["tools"] = gem_tools
            r = await self._post(gem_model, body)

        if is_gemini_thinking_400(r.status_code, r.text) and "thinkingConfig" in body.get("generationConfig", {}):
            # Learn it and retry once, this call, without any forced config. A
            # fresh body keeps the request already sent unmutated.
            self._requires_thinking.add(gem_model)
            gen_cfg = {k: v for k, v in gen_cfg.items() if k != "thinkingConfig"}
            body = {**body, "generationConfig": gen_cfg}
            log.info(f"Gemini model {gem_model} rejects thinkingConfig — retrying without it.")
            r = await self._post(gem_model, body)
            
        if r.status_code != 200:
            detail = r.text[:200]
            exc = RuntimeError(f"Gemini HTTP {r.status_code}: {detail}")
            exc.status_code = r.status_code
            raise exc
            
        data = r.json()

        cands = data.get("candidates") or []
        out_blocks = []
        finish = "end_turn"
        if cands:
            cand = cands[0]
            for part in cand.get("content", {}).get("parts", []):
                if part.get("thought"):
                    continue  # Gemini's own reasoning summary — not an answer block
                if "text" in part and part["text"]:
                    out_blocks.append(_NovaBlock(text=part["text"]))
                elif "functionCall" in part:
                    fc = part["functionCall"]
                    out_blocks.append(_NovaBlock(tool_use={
                        "id": f"gem_{fc.get('name','tool')}_{len(out_blocks)}",
                        "name": fc.get("name"),
                        "input": fc.get("args", {}) or {},
                        "thought_signature": part.get("thoughtSignature"),
                    }))
        if not out_blocks:
            out_blocks = [_NovaBlock(text="")]
        # THE HONEST STOP (2026-09-30): Gemini's finishReason was never read, so
        # a truncation or a safety block came back dressed as end_turn.
        _fr = (cands[0].get("finishReason") if cands else None) or ""
        if not cands and (data.get("promptFeedback") or {}).get("blockReason"):
            finish = "refusal"
        elif _fr == "MAX_TOKENS":
            finish = "max_tokens"
        elif _fr in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY"):
            finish = "refusal"
        # If any tool_use block is present, the agent must run the cascade --
        # unless the generation was refused: a refused call never runs.
        if finish != "refusal" and any(getattr(b, "type", None) == "tool_use" for b in out_blocks):
            finish = "tool_use"

        um = data.get("usageMetadata", {})
        
        cache_read = um.get("cachedContentTokenCount", 0)
        cache_write = 0
        if self._last_cache_write and cache_read > 0:
            cache_write = cache_read
            self._last_cache_write = False
            
        # thoughtsTokenCount is billed as OUTPUT by Google but reported apart
        # from candidatesTokenCount — fold it in or the ledger undercounts
        resp = _NovaResponse(
            out_blocks, finish,
            max((um.get("promptTokenCount", 0) or 0) - (cache_read or 0), 0),
            (um.get("candidatesTokenCount", 0) or 0) + (um.get("thoughtsTokenCount", 0) or 0),
        )
        resp.usage.cache_read_input_tokens = cache_read
        resp.usage.cache_creation_input_tokens = cache_write
        resp.usage.input_tokens_normalized = True
        resp.model = data.get("modelVersion") or gem_model
        resp.status_usage_available = bool(um)
        return resp

    def usage(self, raw) -> Usage:
        u = raw.usage
        return {"input": u.input_tokens, "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0, "output": u.output_tokens}


# ── Fallback ladder ───────────────────────────────────────────────────────────
# HTTP statuses that mean "this brain is unavailable right now" — closed model
# (404), revoked access (403), throttle (429), provider incident (5xx / 529).
# NOT here on purpose: 400 (malformed request — will fail on every rung) and
# 401 (bad credential — falling back would mask a key problem, not fix it).
_FALLBACK_WORTHY_STATUS = {402, 403, 404, 408, 409, 429, 500, 502, 503, 504, 529}

# Exception modules we treat as vendor-side when no HTTP status is attached
# (connection refused, DNS, TLS, stream death). A TypeError raised by OUR own
# shim code lives in 'builtins' and must surface as a bug, never a downgrade.
_VENDOR_MODULES = ("anthropic", "httpx", "httpcore", "google", "botocore",
                   "aiohttp", "urllib3", "requests")


def _is_fallback_worthy(exc: Exception) -> bool:
    """Decide whether an error means 'try the next rung' (True) or 'this is a
    bug/config problem that follows you down every rung' (False)."""
    if isinstance(exc, ProviderAuthError):
        return False
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status in _FALLBACK_WORTHY_STATUS
    if isinstance(exc, (ConnectionError, OSError, TimeoutError,
                        NotImplementedError)):
        return True
    mod = type(exc).__module__ or ""
    return mod.split(".")[0] in _VENDOR_MODULES


class _Rung:
    """One step of the ladder: a lazily-built provider + optional model pin."""

    def __init__(self, label: str, factory, model: str | None):
        self.label = label
        self.factory = factory      # () -> LLMProvider, called at most once
        self.model = model          # None = use the caller's model (rung 0)
        self.provider = None
        self.dead = False           # construction failed (e.g. missing key)

    def get(self):
        if self.provider is None and not self.dead:
            try:
                self.provider = self.factory()
            except Exception as e:
                self.dead = True
                log.warning("Fallback rung %s cannot be built: %s", self.label, e)
        return self.provider


class FallbackProvider:
    """The ladder. A dead brain steps down to the next rung (one cold cache-write);
    demotion is sticky, and a failed primary re-probe restarts `retry_primary_s`."""

    name = "fallback"

    def __init__(self, rungs: list, retry_primary_s: float = 3600.0):
        # A plain (provider, model) pair is pinned as a rung; rung objects pass.
        self._rungs = [r if hasattr(r, "get") else _Rung(
            f"{getattr(r[0], 'name', 'rung')}:{r[1]}", lambda p=r[0]: p, r[1]) for r in rungs]
        self._active = 0
        self._demoted_at: float | None = None
        self._last_used = None     # provider that produced the last raw response
        self.retry_primary_s = retry_primary_s

    @property
    def active_label(self) -> str:
        return self._rungs[self._active].label

    @property
    def active_provider_name(self) -> str:
        rung = self._rungs[self._active]    # the brain itself, not the ladder
        return getattr(rung.get(), "name", None) or rung.label.split(":", 1)[0]

    # The REAL serving vendor; the wrapper's own 'fallback' name is dispatch only.
    @property
    def serving_provider_name(self) -> str:
        return getattr(self._last_used, "name", None) or self.active_provider_name

    @property
    def using_fallback(self) -> bool:
        return self._active != 0

    async def complete(self, *, model, max_tokens, system, tools, messages,
                       thinking=None, prepare_request=None, on_success=None):
        start = self._active
        if start != 0 and self._demoted_at is not None and \
                time.monotonic() - self._demoted_at >= self.retry_primary_s:
            log.info("Fallback: probe window elapsed — re-trying primary %s",
                     self._rungs[0].label)
            start = 0
        last_exc: Exception | None = None
        for i in range(start, len(self._rungs)):
            rung = self._rungs[i]
            provider = rung.get()
            if provider is None:
                continue
            attempt_messages = messages if prepare_request is None else prepare_request(
                provider, rung.model or model, messages)
            try:
                raw = await provider.complete(
                    model=rung.model or model, max_tokens=max_tokens,
                    system=system, tools=tools, messages=attempt_messages,
                    thinking=thinking)
            except Exception as e:
                if not _is_fallback_worthy(e):
                    raise
                log.warning("Rung %s unavailable (%s: %s) — stepping down",
                            rung.label, type(e).__name__, e)
                if i == 0:      # dead primary: restart the re-probe window
                    self._demoted_at = time.monotonic()
                last_exc = e
                continue
            if on_success is not None:
                on_success(provider, rung.model or model)
            self._last_used = provider
            if i != self._active:
                if i == 0:
                    log.warning("Fallback: primary %s RECOVERED — back", rung.label)
                    self._demoted_at = None
                else:
                    log.warning("Fallback: DOWNGRADED to %s (was %s). One cold cache-write.",
                                rung.label, self._rungs[self._active].label)
                    self._demoted_at = time.monotonic()
                self._active = i
            return raw
        raise last_exc if last_exc is not None else RuntimeError("no usable rungs")

    def usage(self, raw) -> Usage:
        provider = self._last_used or self._rungs[0].get()
        return provider.usage(raw)


def _parse_fallback_chain(spec: str, primary_provider_name: str) -> list:
    """'claude-opus-4-8, gemini:gemini-3.1-pro' -> [(provider, model), ...].
    A bare model name means 'same provider as the primary, lesser model'."""
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            pname, mname = part.split(":", 1)
            out.append((pname.strip().lower(), mname.strip()))
        else:
            out.append((primary_provider_name, part))
    return out

_REGISTRY = {
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
    "openai": OpenAIProvider,
    "melious": MeliousProvider,
    "nebius": NebiusProvider,
    "mistral": MistralProvider,
    "berget": BergetProvider,
    "local": LocalProvider,
    "custom": CustomEndpointProvider,
    "aedelgard": AedelgardProvider,
    "bedrock-nova": BedrockNovaProvider,
    "bedrock": BedrockNovaProvider,
}


# ── Boot-time credential requirements per provider ───────────────────────────
#
# The two-path privacy switch made real: which credential the body needs depends
# entirely on which brain it talks to. main.py uses this to gate boot honestly —
# an Aedelgard-key-only body must NOT be blocked for lacking an ANTHROPIC_API_KEY
# it deliberately does not have; a local-model body needs no cloud key at all.
#
# Returns (env_vars_any_of, human_hint). env_vars_any_of is a tuple — boot is OK
# if ANY one is set. Empty tuple = no credential required (e.g. a local model).

_PROVIDER_REQUIREMENTS = {
    "anthropic":    (("ANTHROPIC_API_KEY",),
                     "your own Claude key — you talk to the model directly; "
                     "we are not on the wire (operator-blind by construction)."),
    "aedelgard":    (("AEDELGARD_AEDK", "AEDELGARD_DEVICE_TOKEN"),
                     "your Aedelgard key (aedk) — the body mints + refreshes "
                     "device tokens for you; one key, no sk-ant-."),
    "gemini":       (("GEMINI_API_KEY", "GOOGLE_API_KEY"),
                     "your own Gemini key — direct to Google; we are not on the wire."),
    "openai":       (("OPENAI_API_KEY",),
                     "your own OpenAI key — direct to OpenAI; we are not on the wire."),
    "melious":      (("MELIOUS_API_KEY",),
                     "your own Melious key (sk-mel-…) — direct to api.melious.ai; "
                     "we are not on the wire. Sovereign European inference across "
                     "nine EU providers; environment_impact on every response."),
    "nebius":       (("NEBIUS_API_KEY",),
                     "your own Nebius key — direct to api.studio.nebius.ai; "
                     "we are not on the wire. Sovereign European inference (Mäntsälä, Finland)."),
    "mistral":      (("MISTRAL_API_KEY",),
                     "your own Mistral key — direct to api.mistral.ai; "
                     "EU-hosted, we are not on the wire."),
    "berget":       (("BERGET_API_KEY",),
                     "your own Berget key — direct to api.berget.ai; "
                     "EU-hosted (Sweden), we are not on the wire."),
    "custom":       (("OPENAI_API_KEY",),
                     "a key for your named OpenAI-compatible endpoint "
                     "(OPENAI_BASE_URL) — direct; we are not on the wire."),
    "bedrock-nova": ((),  # uses the host's AWS credentials/role
                     "AWS credentials on the host (role or env)."),
    "bedrock":      ((),  # alias — same class, same host credentials
                     "AWS credentials on the host (role or env)."),
    "local":        ((),  # offline model, no cloud credential
                     "nothing — a local model runs offline on your own machine."),
}
from harness import cloud_providers  # noqa: E402,F401 -- registers the azure/vertex brains


def provider_requirements(provider_name: str | None = None) -> tuple[tuple, str]:
    """Return (env_vars_any_of, hint) for the selected provider. Used by main.py
    to gate boot per the chosen brain, so the body is never blocked for lacking a
    credential it intentionally does not carry."""
    name = (provider_name or os.environ.get("AGENT_PROVIDER") or "anthropic").lower()
    return _PROVIDER_REQUIREMENTS.get(name, (("ANTHROPIC_API_KEY",),
        f"a credential for provider {name!r}."))


def _make_single(name: str, *, anthropic_client=None,
                 api_key: str | None = None) -> LLMProvider:
    """Build a single (non-ladder) provider by name. Internal — callers outside
    this module should use make_provider()."""
    cls = _REGISTRY.get(name)
    if cls is None:
        from harness import provider_table
        row = provider_table.row(name)
        if row is not None and row.get("dialect") == "openai":
            key_var, model_var, base_var = provider_table.env_names(name)
            p = OpenAIProvider(
                api_key=os.environ.get(key_var),
                base_url=os.environ.get(base_var) or row.get("base_url"),
                model=os.environ.get(model_var),
            )
            p.name = name
            return p
        raise ValueError(
            f"Unknown AGENT_PROVIDER={name!r}. Known: {', '.join(_REGISTRY)}"
        )
    if cls is AnthropicProvider:
        return AnthropicProvider(client=anthropic_client, api_key=api_key)
    if cls is GeminiProvider:
        return GeminiProvider()
    return cls()


def make_provider(provider_name: str | None = None, *,
                  anthropic_client=None, api_key: str | None = None) -> LLMProvider:
    """Select a provider. Defaults to 'anthropic' so the live hot path is
    unchanged unless AGENT_PROVIDER says otherwise. AGENT_MODEL_FALLBACKS wraps
    the primary in a FallbackProvider ladder so throttled models step down."""
    name = (provider_name or os.environ.get("AGENT_PROVIDER") or "anthropic").lower()
    base = _make_single(name, anthropic_client=anthropic_client, api_key=api_key)

    chain = (os.environ.get("AGENT_MODEL_FALLBACKS") or "").strip()
    if not chain:
        return base   # parity path — byte-identical to the pre-ladder code

    rungs = [_Rung(f"{base.name}:<primary>", lambda b=base: b, None)]
    for pname, mname in _parse_fallback_chain(chain, base.name):
        rungs.append(_Rung(f"{pname}:{mname}",
                           lambda p=pname: _make_single(p, api_key=api_key), mname))
    retry_s = _env_float("AGENT_FALLBACK_RETRY_PRIMARY_S", 3600.0)
    return FallbackProvider(rungs, retry_primary_s=retry_s)
