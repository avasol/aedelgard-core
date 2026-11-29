"""The base law of the blind vault (2026-07-07):

  * an EMPTY vault is safe to engage either way;
  * an OCCUPIED vault holds an existing seed and is NEVER overwritten by
    default — only the same lineage may update itself;
  * a deliberate force keeps a sealed rescue copy locally first.

Pure local tests: the broker is faked, the crypto is real.
"""

import io
import json
import zipfile
from pathlib import Path

import pytest

from harness.mind_sync import (
    MindSyncClient,
    VaultOccupied,
    build_mind_zip,
    mind_identity,
    restore_mind_zip,
    seal_mind,
)

AEDK = "aedk_test_key_for_vault_guard"


def _mind(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    for area in ("config", "memory", "palace"):
        (root / area).mkdir(parents=True)
    (root / "memory" / "2026-07-07.md").write_text("- a day in the life\n")
    return root


class FakeBroker(MindSyncClient):
    """MindSyncClient with the wire replaced by an in-memory vault."""

    def __init__(self, vault_blob=None):
        # bypass parent __init__ (no env, no broker URL needed)
        self.aedk = AEDK
        self.vault_blob = vault_blob
        self.posted = None

    def meta(self):
        return {"exists": self.vault_blob is not None,
                "updated_at": "2026-07-07T12:00:00"}

    def _request(self, method, path, **kw):
        class R:
            pass

        r = R()
        if method == "GET" and path == "/v1/sync/mind":
            r.status_code = 200 if self.vault_blob is not None else 404
            r.content = self.vault_blob or b""
            r.text = ""
        elif method == "POST" and path == "/v1/sync/mind":
            self.posted = kw.get("content")
            r.status_code = 200
            r.json = lambda: {"stored": True}
            r.text = ""
        else:  # pragma: no cover
            raise AssertionError(f"unexpected {method} {path}")
        return r


def test_mind_identity_is_stable_and_travels(tmp_path):
    a = _mind(tmp_path, "a")
    mid = mind_identity(a)
    assert mid == mind_identity(a)  # stable
    # it travels inside the zip and survives restore on another device
    b = _mind(tmp_path, "b")
    restore_mind_zip(b, build_mind_zip(a))
    assert mind_identity(b) == mid


def test_empty_vault_push_engages_freely(tmp_path):
    broker = FakeBroker(vault_blob=None)
    out = broker.push(_mind(tmp_path, "a"))
    assert out["stored"] and broker.posted and not out["forced"]


def test_same_lineage_updates_its_own_seed(tmp_path):
    a = _mind(tmp_path, "a")
    broker = FakeBroker(vault_blob=seal_mind(AEDK, build_mind_zip(a)))
    (a / "memory" / "2026-07-08.md").write_text("- a newer day\n")
    out = broker.push(a)  # no force needed: it IS the mind
    assert out["stored"] and out["mind_id"] == mind_identity(a)


def test_foreign_newborn_is_refused(tmp_path):
    elder = _mind(tmp_path, "elder")
    broker = FakeBroker(vault_blob=seal_mind(AEDK, build_mind_zip(elder)))
    newborn = _mind(tmp_path, "newborn")
    with pytest.raises(VaultOccupied):
        broker.push(newborn)
    assert broker.posted is None  # nothing shipped


def test_legacy_vault_without_lineage_is_refused(tmp_path):
    # a pre-lineage blob: valid zip, manifest lacks mind_id
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("MANIFEST.json", json.dumps({"exported_at": "old"}))
        z.writestr("memory/old.md", "- history\n")
    broker = FakeBroker(vault_blob=seal_mind(AEDK, buf.getvalue()))
    with pytest.raises(VaultOccupied):
        broker.push(_mind(tmp_path, "a"))


def test_force_replaces_but_keeps_a_rescue_copy(tmp_path):
    elder = _mind(tmp_path, "elder")
    elder_blob = seal_mind(AEDK, build_mind_zip(elder))
    broker = FakeBroker(vault_blob=elder_blob)
    newborn = _mind(tmp_path, "newborn")
    out = broker.push(newborn, force=True)
    assert out["forced"] and broker.posted
    rescues = list((newborn / "vault_rescue").glob("*.sealed"))
    assert len(rescues) == 1
    assert rescues[0].read_bytes() == elder_blob  # the elder is recoverable


# ── THE MIRROR: the seam carries thinking, additively ──────────────────────

def test_anthropic_provider_passes_thinking_only_when_set():
    from harness.providers import AnthropicProvider
    import asyncio

    class FakeMessages:
        def __init__(self):
            self.kwargs = None

        async def create(self, **kw):
            self.kwargs = kw
            return "resp"

    class FakeClient:
        def __init__(self):
            self.messages = FakeMessages()

    c = FakeClient()
    p = AnthropicProvider(client=c)
    asyncio.run(p.complete(model="m", max_tokens=100, system=[], tools=[],
                           messages=[]))
    assert "thinking" not in c.messages.kwargs  # absent -> byte-identical call
    th = {"type": "enabled", "budget_tokens": 2048}
    asyncio.run(p.complete(model="m", max_tokens=100, system=[], tools=[],
                           messages=[], thinking=th))
    assert c.messages.kwargs["thinking"] == th
