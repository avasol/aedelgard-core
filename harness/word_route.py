"""Where the user's words go: one plain line per endpoint.

The Brain and Drone chips say where each request is sent, read from the base
URL the body really calls (so an overridden ``*_BASE_URL`` is told as it is).
Pure, stdlib only, never raises.

Only what a provider documents is said. A region appears only with the page
that states it (``source``); otherwise the line says "region unknown".
Nothing here speaks of retention or training: that is the provider's policy,
not something the body can see.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

# host -> (who, region or None, source for the region)
_KNOWN = {
    "api.anthropic.com": ("Anthropic", None, None),
    "api.openai.com": ("OpenAI", None, None),
    "generativelanguage.googleapis.com": ("Google", None, None),
    # Mistral: the global endpoint "does not commit to a specific inference
    # location"; the eu/us endpoints do.
    # https://docs.mistral.ai/studio/regional-inference
    "api.mistral.ai": ("Mistral AI", None, None),
    "api.eu.mistral.ai": ("Mistral AI", "EU", "https://docs.mistral.ai/studio/regional-inference"),
    "api.us.mistral.ai": ("Mistral AI", "US", "https://docs.mistral.ai/studio/regional-inference"),
    # "All inference, storage, and processing happens on European infrastructure."
    "api.berget.ai": ("Berget AI", "Europe", "https://docs.berget.ai/what-is-berget"),
    # "Your request body and the response never leave the EU"
    "api.melious.ai": ("Melious", "EU", "https://melious.ai/docs/concepts/providers"),
    # Nebius serves some models only from US regions; no fixed place is documented.
    "api.studio.nebius.ai": ("Nebius", None, None),
    "api.tokenfactory.nebius.com": ("Nebius", None, None),
}

# Bedrock cross-Region inference profiles route within a geography (or anywhere
# for global.). https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html
_BEDROCK_SOURCE = "https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html"
_BEDROCK_GEO = {"us": "AWS regions in the US", "eu": "AWS regions in the EU",
                "apac": "AWS regions in Asia Pacific", "us-gov": "AWS GovCloud (US)",
                "ca": "AWS regions in Canada", "jp": "AWS regions in Japan",
                "au": "AWS regions in Australia", "global": "any AWS region worldwide"}

_THIS_MACHINE = {"localhost", "host.docker.internal", "0.0.0.0"}


def _reach_of(host: str) -> str:
    """local, network or remote, by the host alone."""
    if host in _THIS_MACHINE or host.endswith(".localhost"):
        return "local"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "network" if host.endswith((".local", ".lan", ".home.arpa")) or "." not in host else "remote"
    if ip.is_loopback or ip.is_unspecified:
        return "local"
    if ip.is_private or ip.is_link_local:
        return "network"
    return "remote"


def _out(reach, to=None, host=None, region=None, source=None):
    if reach == "local":
        line = "stays on this machine"
    elif reach == "network":
        line = "stays on your network (" + host + ")"
    elif reach == "remote":
        line = "sent to " + to + " · " + (("in " + region) if region else "region unknown")
    else:
        line = "destination unknown"
    return {"reach": reach, "to": to, "host": host, "region": region,
            "source": source, "line": line}


def where(base_url) -> dict:
    """Where a request to ``base_url`` goes, as a plain line and its parts."""
    try:
        host = (urlsplit(str(base_url or "")).hostname or "").lower()
    except ValueError:
        host = ""
    if not host:
        return _out("unknown")
    reach = _reach_of(host)
    if reach != "remote":
        return _out(reach, host=host)
    who, region, source = _KNOWN.get(host, (host, None, None))
    return _out("remote", who, host, region, source)


def bedrock(region, model_id="") -> dict:
    """Amazon Bedrock: the configured AWS region, or the inference profile's geography."""
    prefix = str(model_id or "").split(".", 1)[0] if "." in str(model_id or "") else ""
    geo = _BEDROCK_GEO.get(prefix)
    place = geo or (("AWS " + region) if region else None)
    return _out("remote", "Amazon Web Services", "bedrock-runtime." + (region or "?") + ".amazonaws.com",
                place, _BEDROCK_SOURCE if place else None)


def of_provider(prov, model="") -> dict:
    """Where the live brain sends words: reads the provider object the agent holds."""
    try:
        rungs = getattr(prov, "_rungs", None)
        if rungs is not None:                       # the fallback ladder: its active rung
            prov = rungs[prov._active].get()
        if prov is None:
            return _out("unknown")
        if getattr(prov, "name", "") == "bedrock-nova":
            return bedrock(getattr(prov, "region", ""), model or getattr(prov, "model_id", ""))
        base = getattr(prov, "base_url", None)
        if base is None:                            # the Anthropic SDK client keeps it
            base = getattr(getattr(prov, "client", None), "base_url", None)
        if base is None and getattr(prov, "name", "") == "gemini":
            base = "https://generativelanguage.googleapis.com"
        return where(base)
    except Exception:
        return _out("unknown")
