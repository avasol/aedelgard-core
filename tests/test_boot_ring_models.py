"""Acceptance tests for boot_ring_guard model tracking & record_known() (SPEC §2.1)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import boot_ring_guard, notices  # noqa: E402


def _ring(active="nebius", models=None):
    models = models or {"nebius": "model-a", "anthropic": "claude-a"}
    out = {"_active": active}
    for slot, mid in models.items():
        out[slot] = {"key": f"{slot}-secret", "model": mid}
    return out


def _dotenv(tmp_path: Path) -> Path:
    p = tmp_path / ".env"
    p.write_text("AGENT_PROVIDER=nebius\n", encoding="utf-8")
    return p


def _records(tmp_path: Path) -> list[dict]:
    p = tmp_path / "memory" / "boot-ritual.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_boot_record_includes_models_without_secrets(tmp_path):
    d = _dotenv(tmp_path)
    boot_ring_guard.check(tmp_path, _ring(), "local", d)
    rows = _records(tmp_path)
    assert len(rows) == 1
    assert rows[0]["models"] == {"anthropic": "claude-a", "nebius": "model-a"}
    raw = json.dumps(rows[0])
    assert "nebius-secret" not in raw and "anthropic-secret" not in raw


def test_model_only_change_reports_models_not_parts_unrecorded(tmp_path):
    d = _dotenv(tmp_path)
    boot_ring_guard.check(tmp_path, _ring(models={"nebius": "model-a"}), "local", d)
    out = boot_ring_guard.check(tmp_path, _ring(models={"nebius": "model-b"}), "local", d)
    assert out["status"] == "changed"
    pend = notices.pending(tmp_path)
    assert len(pend) == 1
    body = pend[0].get("body") or pend[0].get("text") or json.dumps(pend[0])
    assert "parts unrecorded" not in body
    assert "models" in body
    assert "model-a" in body and "model-b" in body


def test_record_known_prevents_false_malfunction_after_model_switch(tmp_path):
    d = _dotenv(tmp_path)
    boot_ring_guard.check(tmp_path, _ring(models={"nebius": "model-a"}), "local", d)
    ack = boot_ring_guard.record_known(tmp_path, _ring(models={"nebius": "model-b"}), "local", d)
    assert ack["status"] == "recorded"
    assert notices.pending(tmp_path) == []

    # Next boot on the switched model must see the exact acknowledged fingerprint.
    out = boot_ring_guard.check(tmp_path, _ring(models={"nebius": "model-b"}), "local", d)
    assert out["status"] == "same"
    assert notices.pending(tmp_path) == []


def test_record_known_skips_empty_ring_and_never_raises(tmp_path):
    d = _dotenv(tmp_path)
    ack = boot_ring_guard.record_known(tmp_path, {"_active": "nebius"}, "local", d)
    assert ack["status"] == "empty"
    assert _records(tmp_path) == []

    # Unwritable path must never raise.
    blocker = tmp_path / "memory"
    blocker.write_text("file blocking dir", encoding="utf-8")
    boot_ring_guard.record_known(tmp_path, _ring(), "local", d)
