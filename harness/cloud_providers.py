"""Brains opened by the machine's cloud identity instead of a pasted key:
Azure OpenAI / AI Foundry deployments and Gemini on Vertex AI, both through
their OpenAI-compatible endpoints (docs/SPEC_ground.md, Phase 2). Importing
this module registers them with harness.providers."""
from __future__ import annotations

import os
import time

from harness import providers
from harness.providers import OpenAIProvider, ProviderAuthError


class _TokenAuthMixin:
    """Bearer auth from a short-lived cloud token, refreshed five minutes
    before it expires. ``_fetch_token`` returns (token, expires_at) or None."""

    _token: tuple[str, float] | None = None

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.api_key and self.api_key != "ambient":
            h["Authorization"] = "Bearer " + self.api_key
            return h
        if self._token is None or self._token[1] - time.time() < 300:
            self._token = self._fetch_token()
        if self._token is None:
            raise ProviderAuthError(self.name + ": no cloud identity token could be obtained "
                                    "on this host (the machine's identity is gone or lacks access).")
        h["Authorization"] = "Bearer " + self._token[0]
        return h


class AzureOpenAIProvider(_TokenAuthMixin, OpenAIProvider):
    """Azure OpenAI / AI Foundry deployments through the v1 OpenAI-compatible
    API (<resource>/openai/v1). Opened by the machine's managed identity, or
    by AZURE_API_KEY when one is set. Model ids are "<account>/<deployment>"
    as discovery lists them; the API wants the bare deployment name."""

    name = "azure"

    def __init__(self, *, api_key=None, base_url=None, model=None):
        base = base_url or os.environ.get("AZURE_BASE_URL") or ""
        if not base:
            raise RuntimeError("AzureOpenAIProvider needs AZURE_BASE_URL "
                               "(pick an Azure deployment with /model).")
        super().__init__(api_key=api_key or os.environ.get("AZURE_API_KEY") or "ambient",
                         base_url=base, model=model or os.environ.get("AZURE_MODEL"))

    def _fetch_token(self):
        from harness import model_discovery
        return model_discovery.azure_token(model_discovery.AZURE_INFERENCE_RESOURCE)

    def _max_tokens_param(self):
        return "max_completion_tokens"

    def _pick_model(self, requested):
        picked = super()._pick_model(requested)
        return picked.split("/", 1)[1] if picked and "/" in picked else picked


class VertexProvider(_TokenAuthMixin, OpenAIProvider):
    """Gemini on Google Cloud Vertex AI through its OpenAI-compatible endpoint
    (.../endpoints/openapi), opened by the host's Google Cloud credentials.
    Model ids are "google/<model>"."""

    name = "vertex"

    def __init__(self, *, api_key=None, base_url=None, model=None):
        base = base_url or os.environ.get("VERTEX_BASE_URL") or ""
        if not base:
            raise RuntimeError("VertexProvider needs VERTEX_BASE_URL "
                               "(pick a Vertex model with /model).")
        super().__init__(api_key=api_key or "ambient", base_url=base,
                         model=model or os.environ.get("VERTEX_MODEL"))

    def _fetch_token(self):
        from harness import model_discovery
        creds = model_discovery.gcp_credentials()
        return (creds[0], creds[1]) if creds else None


providers._REGISTRY.update(azure=AzureOpenAIProvider, vertex=VertexProvider)
providers._PROVIDER_REQUIREMENTS.update(
    azure=((), "an Azure managed identity that may use the AI deployment."),
    vertex=((), "Google Cloud credentials for a Vertex AI project."),
)
