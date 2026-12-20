"""Setup helpers: verify the Aedelgard key, the model catalogue for setup, key probing, homecoming.

Moved out of ``tower/app.py::create_tower`` unchanged; ``create_tower`` calls the
register functions below and hands each the helpers it reads.
"""
import os

from flask import jsonify, request

from harness import aedelsten


def register_setup_verify(app, *, _validate_brain_key):
    """Verify an Aedelgard key during setup."""
    @app.route("/api/setup/verify-aedk", methods=["POST"])
    def api_setup_verify_aedk():
        """Validate an Aedelgard key before proceeding to brain selection."""
        data = request.json or {}
        aedk = (data.get("aedk") or data.get("aedelgard_aedk") or "").strip()
        broker = (data.get("broker") or data.get("aedelgard_broker_url") or "https://hq.aedelgard.com").strip()
        if not aedk:
            return jsonify({"error": "Paste your Aedelgard key (starts with aedk_)."}), 400
        if not (aedk.startswith("aedk_") or aedk.startswith("grk_")):
            if aedk.startswith("sk-"):
                return jsonify({"error": "That looks like a model-provider key (sk-…), not an Aedelgard key. This step takes your Aedelgard key (aedk_…). Your model key comes next in Step 2."}), 400
            return jsonify({"error": "That's not an Aedelgard key — it should start with aedk_ (or grk_)."}), 400

        from harness.keyring import secret_defect as _sd
        _d = _sd(aedk) or _sd(broker)
        if _d:
            return jsonify({"error": f"That key format is invalid — {_d}"}), 400

        reason = _validate_brain_key("aedelgard", aedk, broker=broker)
        if reason:
            return jsonify({"error": reason}), 400

        returning = stale = False
        try:
            from harness.mind_sync import MindSyncClient
            _m = MindSyncClient(broker_url=broker, aedk=aedk).meta()
            returning = bool(_m.get("exists"))
            stale = returning and int(_m.get("key_generation") or 1) < int(_m.get("current_generation") or 1)
        except Exception:
            pass

        return jsonify({
            "status": "ok",
            "valid": True,
            "returning": returning, "stale_backup": stale,
            "message": "Founding vault connected." + (" Welcome home." if returning else " New mind at index zero.")
        })


# Display names for the "models you can use" list on the setup page.
_PROVIDER_NAMES = {
    "anthropic": "Anthropic", "google": "Google Gemini", "gemini": "Google Gemini",
    "openai": "OpenAI", "mistral": "Mistral", "nebius": "Nebius", "berget": "Berget",
    "bedrock": "Amazon Bedrock", "melious": "Melious", "deepseek": "DeepSeek",
    "xai": "xAI", "groq": "Groq",
}
_SETUP_MODEL_NOTES = {
    "bedrock": "Through your AWS account, when Aedelgard runs on AWS with Bedrock access.",
}


# Ollama serves 4k tokens by default on most machines and cuts a longer prompt
# without saying so; its own docs ask agents for at least 64k.
LOCAL_HELP = ("Install Ollama, pull a model that can use tools, and pick it below. "
              "Set its context length to 64k or more (the slider in Ollama's "
              "settings, or OLLAMA_CONTEXT_LENGTH=65536): the default 4k is too "
              "small for an agent. LM Studio and vLLM work too: change the endpoint.")


def _setup_words(pid):
    """Where a provider's card says the words go (harness/word_route.py)."""
    from harness import provider_table, word_route
    if pid == "local":
        return word_route.where(os.environ.get("LOCAL_BASE_URL") or "http://localhost:11434/v1")
    row = provider_table.row(pid) or {}
    return word_route.where(os.environ.get(provider_table.env_names(pid)[2]) or row.get("base_url"))


def _setup_providers() -> list[dict]:
    """The providers the first-run screen offers; models are filled from the catalogue."""
    return [
        {
            "id": "local",
            "name": "Local / Ollama",
            "badge": "No key",
            "tagline": "The model runs on this computer, so the conversation stays here. No account, no bill.",
            "models": [],
            "key_label": "Optional Auth Key (if configured)",
            "placeholder": "(optional for local)",
            "help_url": "https://ollama.com",
            "help_text": LOCAL_HELP,
            "cost_hint": "Free: runs on your hardware",
            "is_local": True,
        },
        {
            "id": "anthropic",
            "name": "Anthropic Claude",
            "badge": "Workhorse",
            "tagline": "Strong at long coding and tool work. Prompt caching cuts the cost of repeat context.",
            "models": [
                {"id": "claude-3-7-sonnet-20250219", "name": "Claude 3.7 Sonnet (Hybrid Thinking)", "default": True},
                {"id": "claude-3-5-sonnet-20241022", "name": "Claude 3.5 Sonnet"},
                {"id": "claude-3-5-haiku-20241022", "name": "Claude 3.5 Haiku (Fast)"},
            ],
            "key_prefix": "sk-ant-",
            "key_label": "Anthropic API Key",
            "placeholder": "sk-ant-api03-...",
            "help_url": "https://console.anthropic.com/settings/keys",
            "help_text": "Create a key at console.anthropic.com → API Keys and add credit. A Claude Pro or Max plan does not include API access.",
            "cost_hint": "~$3 / 1M tokens · prompt caching saves ~90%",
        },
        {
            "id": "gemini",
            "name": "Google Gemini",
            "badge": "Long context",
            "tagline": "1M-token context, fast, and low cost per token.",
            "models": [
                {"id": "gemini-3.1-pro-preview", "name": "Gemini 3.1 Pro Preview", "default": True},
                {"id": "gemini-3.8-flash", "name": "Gemini 3.8 Flash"},
                {"id": "gemini-2.5-flash", "name": "Gemini 2.5 Flash"},
            ],
            "key_prefix": "AIza",
            "key_label": "Google Gemini API Key",
            "placeholder": "AIzaSy...",
            "help_url": "https://aistudio.google.com/apikey",
            "help_text": "Create an API key at aistudio.google.com → Get API key. A Gemini app subscription is not an API key.",
            "cost_hint": "~$2 / 1M tokens · generous rate limits",
        },
        {
            "id": "openai",
            "name": "OpenAI",
            "badge": "Industry Standard",
            "tagline": "Broad reasoning and coding capability across OpenAI models.",
            "models": [
                {"id": "gpt-4o", "name": "GPT-4o", "default": True},
                {"id": "gpt-4o-mini", "name": "GPT-4o Mini"},
            ],
            "key_prefix": "sk-",
            "key_label": "OpenAI API Key",
            "placeholder": "sk-proj-...",
            "help_url": "https://platform.openai.com/api-keys",
            "help_text": "Create a secret key at platform.openai.com → API Keys and add credit. A ChatGPT Plus or Pro plan does not include API access.",
            "cost_hint": "~$2.50 / 1M tokens",
        },
        {
            "id": "mistral",
            "name": "Mistral",
            "badge": "Europe",
            "tagline": "Mistral's own models, plus GLM and DeepSeek, from a French provider.",
            "models": [],
            "key_label": "Mistral API Key",
            "placeholder": "your Mistral API key",
            "help_url": "https://console.mistral.ai/api-keys",
            "help_text": "Create a key at console.mistral.ai → API Keys. A Le Chat Pro plan is not an API key.",
        },
        {
            "id": "nebius",
            "name": "Nebius",
            "badge": "Open models",
            "tagline": "DeepSeek, Kimi, GLM, Qwen, Nemotron and other open-weight models.",
            "models": [],
            "key_label": "Nebius API Key",
            "placeholder": "your Nebius API key",
            "help_url": "https://studio.nebius.com",
            "help_text": "Create a key in Nebius AI Studio → API keys.",
        },
        {
            "id": "berget",
            "name": "Berget",
            "badge": "Sweden",
            "tagline": "Open models (Kimi, GLM, Gemma, Mistral) hosted in Sweden.",
            "models": [],
            "key_label": "Berget API Key",
            "placeholder": "your Berget API key",
            "help_url": "https://berget.ai",
            "help_text": "Create a key at berget.ai → API keys.",
        },
    ]


def _register_setup_models(app, catalogue_state, _catalogue_view):
    """GET /api/setup/models: every current text model, grouped by provider.

    Read-only, for the "see the models you can use" list on the setup page.
    Legacy rows and non-text models (voice, image, embedding) are left out, and
    a name listed twice under one provider is shown once."""
    @app.route("/api/setup/models", methods=["GET"])
    def api_setup_models():
        groups: dict[str, dict] = {}
        for m in _catalogue_view():
            if m.get("purpose") not in (None, "text") or m.get("tier") == "legacy":
                continue
            prov = m.get("provider") or ""
            if prov in ("local", "custom"):
                continue
            g = groups.setdefault(prov, {"id": prov, "name": _PROVIDER_NAMES.get(prov, prov.title()),
                                         "note": _SETUP_MODEL_NOTES.get(prov, ""), "models": []})
            name = m.get("label") or m["id"]
            if name not in g["models"]:
                g["models"].append(name)
        order = ["anthropic", "google", "gemini", "openai", "mistral", "nebius", "berget", "bedrock"]
        providers = sorted(groups.values(),
                           key=lambda g: (order.index(g["id"]) if g["id"] in order else len(order), g["id"]))
        return jsonify({"providers": providers,
                        "total": sum(len(g["models"]) for g in providers),
                        "updated_at": catalogue_state.get("updated_at"),
                        "source": catalogue_state.get("source")})


def register_setup_aedelsten(app, *, _PROVIDER_TO_REGISTRY, catalogue_state, _catalogue_view):
    """The setup catalogue."""
    _register_setup_models(app, catalogue_state, _catalogue_view)
    @app.route("/api/setup/aedelsten", methods=["GET"])
    @app.route("/api/setup/palantir", methods=["GET"])
    def api_setup_aedelsten():
        """Provide structured model intelligence and key-creation guidance for setup."""
        import httpx
        recommendations = None
        _offline = any(os.environ.get(k, "").strip().lower() in ("1", "true", "yes") for k in ("AEDELGARD_OFFLINE", "AEDELGARD_NO_SELF_UPDATE"))
        try:
            r = None if _offline else httpx.get("https://api.aedelgard.com/v1/recommend?task=coding", timeout=4.0)
            if r is not None and r.status_code == 200:
                recommendations = r.json()
        except Exception:
            pass

        providers = _setup_providers()
        rows = _catalogue_view()
        # THE AEDELSTEN RECOMMENDATION IS THE DEFAULT (2026-09-23). The endpoint
        # already fetches /v1/recommend?task=coding above — it was returned in
        # the payload but never used to pick anything, so the wizard's default
        # was arbitrary. Now the default brain per provider is the highest-
        # ranked model Aedelsten actually recommends for that provider (coding
        # is the closest match to "what a general agent does all day"). Falls
        # back to tier order when the recommendation is unavailable.
        _rec_default = {}
        try:
            for _r in (recommendations or {}).get("ranked", []):
                _p = (_r.get("provider") or "").lower()
                if _p and _p not in _rec_default:
                    _rec_default[_p] = _r.get("id") or _r.get("model_id")
        except Exception:
            _rec_default = {}

        # THE TEXT-PRODUCER GUARD, mirrored from Aedelsten's own /v1/recommend
        # (the service's read handler, 2026-09-23). A status=active model can be a
        # full-duplex voice model (gpt-live-1) or an image generator
        # (gpt-image-*) — neither can serve a text-completion turn, and neither
        # belongs in the brain dropdown. Marry the model to the TEXT task: drop
        # anything whose declared profile is purely another modality. A model
        # with no profile at all is KEPT (don't guess).
        _NON_TEXT = {"realtime", "voice", "audio", "image_generation",
                     "image_editing", "transcription", "embedding"}
        _TEXT_CAPS = {"tool_use", "reasoning", "long_context", "speed",
                      "structured_output", "vision", "multimodal"}

        def _is_text_model(m):
            caps = set(m.get("capability_profile") or [])
            if not caps:
                return True
            return bool(caps & _TEXT_CAPS) and not caps <= _NON_TEXT

        # Recommended default: the first text-capable, non-legacy flagship-ish
        # model per provider. Aedelsten lists rows flagship→micro→legacy, so the
        # first surviving row is the best default we can name without being
        # smarter than the catalogue.
        def _rank_tier(m):
            order = ["flagship", "fast-flagship", "fast", "reasoning", "micro", "unclassified", "legacy"]
            t = m.get("tier", "unclassified")
            return order.index(t) if t in order else 99

        for provider in providers:
            prov_rows = [m for m in rows
                         if _PROVIDER_TO_REGISTRY.get(m.get("provider")) == provider["id"]
                         and m["selectable"]]
            if provider.get("is_local"):
                # Local models are discovered from the endpoint, not Aedelsten —
                # keep text-producer semantics lenient (no profile = keep).
                text_rows = prov_rows
            else:
                text_rows = [m for m in prov_rows if _is_text_model(m)]
            text_rows = sorted(text_rows, key=_rank_tier)
            default_id = None
            # 1. Aedelsten's own recommendation for this provider, if it names a
            #    model we can actually offer (text-capable, present in the list).
            _rec_id = _rec_default.get(provider["id"])
            if _rec_id and any(m["id"] == _rec_id for m in text_rows):
                default_id = _rec_id
            # 2. Otherwise the best-ranked non-legacy text model.
            if default_id is None:
                for m in text_rows:
                    if m.get("tier") != "legacy":
                        default_id = m["id"]
                        break
            if default_id is None and text_rows:
                default_id = text_rows[0]["id"]

            def _model_entry(m):
                caps = list(m.get("capability_profile") or [])
                return {
                    "id": m["id"],
                    "name": m.get("label", m["id"]),
                    "default": m["id"] == default_id,
                    "tier": m.get("tier", ""),
                    "features": list(m.get("features") or []),
                    "capability_profile": caps,
                    "cost_str": m.get("cost_str"),
                    "ctx_str": m.get("ctx_str"),
                    "note": (m.get("note") or "")[:140],
                }
            provider["models"] = [_model_entry(m) for m in text_rows]
            provider["words"] = _setup_words(provider["id"])
            if not provider.get("is_local"):
                provider["cost_hint"] = "Provider charges vary by model; verify current pricing."
        return jsonify({"status": "ok", "providers": providers, "aedelsten": recommendations,
                        "palantir": recommendations,
                        "recommended_defaults": _rec_default,
                        "catalogue": dict(catalogue_state)})


def register_setup_probe(app):
    """Probe a key during setup."""
    @app.route("/api/setup/local-models", methods=["GET"])
    def api_setup_local_models():
        """The models a local server holds, so setup offers them instead of
        asking for a name. Read-only: GET <endpoint>/models, nothing stored."""
        import httpx
        base = (request.args.get("base_url") or "").strip().rstrip("/")
        if not base.startswith(("http://", "https://")):
            return jsonify({"models": [], "error": "The endpoint starts with http:// or https://."}), 400
        try:
            r = httpx.get(f"{base}/models", timeout=4.0)
            ids = [m.get("id") for m in (r.json().get("data") or [])
                   if isinstance(m, dict) and m.get("id")] if r.status_code == 200 else []
        except Exception:
            return jsonify({"models": [], "error": f"No server answered at {base}. Start Ollama, LM Studio or vLLM, then try again."})
        return jsonify({"models": sorted(ids)})

    # ── Key probe with Aedelsten capability detection ────────────────────
    @app.route("/api/setup/probe-key", methods=["POST"])
    def api_setup_probe_key():
        """Live-validate a provider key and return Aedelsten capability data.
        Pings the actual provider API — a dead key is caught here, not at
        first message."""
        data = request.json or {}
        provider = (data.get("provider") or "").strip().lower()
        key = (data.get("key") or "").strip()
        model = (data.get("model") or "").strip()
        
        if provider == "local":
            return jsonify({"status": "ok", "capabilities": {}})
        
        if not provider or not key:
            return jsonify({"error": "Provider and key are required."}), 400
        
        # ── Aedelsten capability profile — FOR THE SELECTED MODEL (2026-09-23).
        # The previous version read `prov_models[0]` — the FIRST model
        # alphabetically for the provider — so picking a different model in the
        # dropdown changed nothing. The whole point of the picker is that
        # modality is a property of the CHOSEN model: Claude Sonnet 5 sees
        # images, a Haiku may not; GPT-6 Astra reasons, GPT-4o-mini less so.
        # Resolve the selected model first, fall back to the provider's best
        # text model, and only then read its features. ──
        capabilities = {}
        model_resolved = None
        try:
            import httpx
            aedelsten_url = aedelsten.base_url()
            pr = httpx.get(f"{aedelsten_url}/models?status=active", timeout=5.0)
            if pr.status_code == 200:
                models = pr.json().get("models", [])
                prov_models = [m for m in models if (m.get("provider") or "").lower() == provider]
                chosen = None
                if model:
                    chosen = next((m for m in prov_models if m.get("id") == model), None)
                if chosen is None and prov_models:
                    # No model given (or unknown id): use the provider's first
                    # text-capable row, not merely the first row.
                    _NON_TEXT = {"realtime", "voice", "audio", "image_generation",
                                 "image_editing", "transcription", "embedding"}
                    _TEXT_CAPS = {"tool_use", "reasoning", "long_context", "speed",
                                  "structured_output", "vision", "multimodal"}
                    def _is_text(m):
                        caps = set(m.get("capability_profile") or [])
                        return True if not caps else (
                            bool(caps & _TEXT_CAPS) and not caps <= _NON_TEXT)
                    chosen = prov_models[0]
                    for m in prov_models:
                        if _is_text(m):
                            chosen = m
                            break
                if chosen is not None:
                    model_resolved = chosen.get("id")
                    feats = set(chosen.get("features", []) or []) | set(chosen.get("capability_profile", []) or [])
                    capabilities = {
                        "vision": "vision" in feats or "multimodal" in feats,
                        "image_gen": "image_generation" in feats or "image_gen" in feats,
                        "audio_in": "audio" in feats or "speech_to_text" in feats or "transcription" in feats,
                        "audio_out": "tts" in feats or "text_to_speech" in feats or "voice" in feats,
                        "reasoning": "reasoning" in feats or "extended_thinking" in feats or "thinking" in feats,
                    }
        except Exception:
            pass  # capabilities stays empty; UI shows text-only
        
        # ── Live key probe ───────────────────────────────────────────
        probe_ok = False
        probe_err = ""
        try:
            import httpx as _httpx
            if provider == "anthropic":
                import json as _json
                pr = _httpx.post("https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                    json={"model": model or "claude-sonnet-5", "max_tokens": 1, "messages": [{"role":"user","content":"."}]},
                    timeout=15.0)
                if pr.status_code == 200:
                    probe_ok = True
                elif pr.status_code == 401:
                    probe_err = "This key was rejected (401). Check that it is valid and copy-pasted exactly."
                elif pr.status_code == 429:
                    probe_err = "Rate limited (429). The key is valid but your account may be out of credits."
                elif pr.status_code == 403:
                    probe_err = "Access denied (403). The key may not have API access enabled."
                else:
                    probe_err = f"Unexpected response ({pr.status_code}). Key may be malformed."
            elif provider == "gemini":
                import json as _json
                m = model or "gemini-2.5-flash"
                pr = _httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={key}",
                    json={"contents":[{"parts":[{"text":"."}]}],"generationConfig":{"maxOutputTokens":1}},
                    timeout=15.0)
                if pr.status_code == 200:
                    probe_ok = True
                elif pr.status_code in (400, 403):
                    probe_err = "This key was rejected. Check it is valid and the Gemini API is enabled for your project."
                elif pr.status_code == 429:
                    probe_err = "Rate limited (429). The key is valid but you may have hit your quota."
                else:
                    probe_err = f"Unexpected response ({pr.status_code}). Key may be invalid."
            elif provider == "openai":
                import json as _json
                pr = _httpx.post("https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={"model": model or "gpt-4o-mini", "max_tokens": 1, "messages": [{"role":"user","content":"."}]},
                    timeout=15.0)
                if pr.status_code == 200:
                    probe_ok = True
                elif pr.status_code == 401:
                    probe_err = "This key was rejected (401). Check it is valid and copy-pasted exactly."
                elif pr.status_code == 429:
                    probe_err = "Rate limited (429). The key is valid but your account may be out of credits."
                else:
                    probe_err = f"Unexpected response ({pr.status_code}). Key may be malformed."
            else:
                # Unknown provider — skip live probe, accept capability data alone
                probe_ok = True
        except Exception as e:
            probe_err = f"Could not reach {provider}: {e}"
        
        if not probe_ok:
            return jsonify({"error": probe_err or "Key verification failed. Is it valid and funded?"}), 400
        
        return jsonify({"status": "ok", "capabilities": capabilities,
                        "model": model_resolved or model})


def register_setup_homecoming(app):
    """Homecoming: detect and adopt an existing mind."""
    @app.route("/api/setup/homecoming", methods=["GET"])
    def api_setup_homecoming():
        """Progress of the first-key-in mind download (phase, bytes, rate, eta).
        Never carries a key or any mind content."""
        from harness import homecoming as _hc
        return jsonify(_hc.status())

    @app.route("/api/setup/homecoming/adopt", methods=["POST"])
    def api_setup_homecoming_adopt():
        """The human chose, at setup, to make this body the vault's mind
        (2026-10-02). Only after a conflict was found and held by THIS
        process; requires {"confirm": true}. This body's own memories are
        rescued first (vault_rescue/), then replaced at the next start."""
        from harness import homecoming as _hc
        data = request.get_json(silent=True) or {}
        if data.get("confirm") is not True:
            return jsonify({"error": "Confirm that this body's own memories may be set aside."}), 400
        client, root = _hc.held()
        if client is None:
            return jsonify({"error": "No pending choice. Run setup again."}), 409
        started = _hc.start(client, root) or _hc.running()
        return jsonify({"homecoming": bool(started)})
