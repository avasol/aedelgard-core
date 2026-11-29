"""The anthropic client must get a Timeout of the SDK's OWN transport class.

anthropic 1.x swapped httpx for httpx2 and raises TypeError at construction when
handed an httpx.Timeout. That crashed the Mac body on every boot (2026-10-02).
"""
import sys
import types

import harness.providers as P


def test_sdk_timeout_is_the_sdks_own_class():
    import anthropic
    t = P._sdk_timeout()
    assert isinstance(t, anthropic.Timeout)
    assert t.read == P._DEFAULT_READ_TIMEOUT and t.connect == 10.0


def test_provider_constructs_with_installed_sdk():
    prov = P.AnthropicProvider(api_key="sk-ant-test-key")
    assert prov.client is not None


def test_provider_survives_an_sdk_whose_transport_is_not_httpx(monkeypatch):
    """Simulate anthropic 1.x: its Timeout is a foreign class, and the client
    rejects anything else, exactly as _reject_httpx_object does."""
    class ForeignTimeout:
        def __init__(self, read, connect=None):
            self.read, self.connect = read, connect

    seen = {}

    class StrictClient:
        def __init__(self, *, api_key, timeout, max_retries):
            if not isinstance(timeout, ForeignTimeout):
                raise TypeError("Invalid `timeout` argument; this SDK uses httpx2")
            seen["timeout"] = timeout

    fake = types.ModuleType("anthropic")
    fake.Timeout = ForeignTimeout
    fake.AsyncAnthropic = StrictClient
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    P.AnthropicProvider(api_key="sk-ant-test-key")
    assert seen["timeout"].read == P._DEFAULT_READ_TIMEOUT


def test_requirements_pin_the_sdk_major():
    from pathlib import Path
    req = (Path(__file__).resolve().parents[1] / "requirements.txt").read_text()
    line = next(l for l in req.splitlines() if l.startswith("anthropic"))
    assert "<1" in line, "an open upper bound lets each shell bundle a different SDK"
    assert any(l.startswith("httpx") for l in req.splitlines())
