"""THE RING REMEMBERS (docs/SPEC_ring_identity.md).

The ring a body boots on is chosen by a chain of DERIVED paths, never by a
stored choice — and nothing recorded which store was opened. Same defect class
as the ladder: a mechanism that is correct and never checked.

Under test:
1. identity() covers the things that make a ring THIS ring — store, _active,
   which slots hold keys, and their models.
2. identity() NEVER covers key material (a fingerprint of a secret is an oracle).
3. A re-save keeps the identity (bytes change, content does not).
4. The boot guard: first boot silent, same ring silent, CHANGED ring warns and
   raises exactly one malfunction notice.
5. The guard never raises.
"""
import json
from pathlib import Path

from harness import boot_ring_guard, notices, ring_identity


def _ring(active="nebius", keys=("nebius", "anthropic"), models=None, **extra):
    models = models or {"nebius": "deepseek-ai/DeepSeek-V4.1-Flash",
                        "anthropic": "claude-fable-5-1"}
    r = {"_active": active}
    for slot in keys:
        rec = {"key": f"{slot}-key-material"}
        if models.get(slot):
            rec["model"] = models[slot]
        r[slot] = rec
    r.update(extra)
    return r


def _dotenv(tmp_path):
    p = tmp_path / ".env"
    p.write_text("AGENT_PROVIDER=nebius\n", encoding="utf-8")
    return p


# ── 1/2. what identity covers ──────────────────────────────────────────

def test_same_ring_same_identity(tmp_path):
    d = _dotenv(tmp_path)
    a = ring_identity.identity(_ring(), "local", d)
    b = ring_identity.identity(_ring(), "local", d)
    assert a == b and isinstance(a, str) and len(a) == 16


def test_key_material_never_reaches_the_identity(tmp_path):
    d = _dotenv(tmp_path)
    one = _ring()
    two = _ring()
    two["nebius"]["key"] = "COMPLETELY-DIFFERENT-SECRET"
    two["anthropic"]["key"] = "ANOTHER-SECRET"
    assert ring_identity.identity(one, "local", d) == \
        ring_identity.identity(two, "local", d)
    # and the material must not appear anywhere in the record either
    rec = {"fp": ring_identity.identity(two, "local", d)}
    assert "SECRET" not in json.dumps(rec)


def test_changing_the_active_brain_changes_the_identity(tmp_path):
    d = _dotenv(tmp_path)
    assert ring_identity.identity(_ring(active="nebius"), "local", d) != \
        ring_identity.identity(_ring(active="openai"), "local", d)


def test_attaching_a_slot_changes_the_identity(tmp_path):
    d = _dotenv(tmp_path)
    assert ring_identity.identity(_ring(keys=("nebius",)), "local", d) != \
        ring_identity.identity(_ring(keys=("nebius", "openai")), "local", d)


def test_changing_a_model_changes_the_identity(tmp_path):
    d = _dotenv(tmp_path)
    a = _ring(models={"nebius": "model-x", "anthropic": "claude-fable-5-1"})
    b = _ring(models={"nebius": "model-y", "anthropic": "claude-fable-5-1"})
    assert ring_identity.identity(a, "local", d) != ring_identity.identity(b, "local", d)


def test_a_different_store_changes_the_identity(tmp_path):
    d = _dotenv(tmp_path)
    assert ring_identity.identity(_ring(), "local", d) != \
        ring_identity.identity(_ring(), "cloud", d)


def test_resave_keeps_the_identity_though_the_bytes_change(tmp_path):
    """seal_keyring re-seals with a fresh nonce — bytes differ, content does not."""
    from harness import local_keyring as lk
    d = _dotenv(tmp_path)
    ring = {"_active": "local", "local": {"model": "llama3.1",
                                          "base_url": "http://localhost:11434/v1"}}
    lk.save(d, ring)
    first_bytes = (tmp_path / lk.RING_NAME).read_bytes()
    fp1 = ring_identity.identity(lk.load(d), "local", d)
    lk.save(d, ring)                       # identical content, new nonce
    second_bytes = (tmp_path / lk.RING_NAME).read_bytes()
    fp2 = ring_identity.identity(lk.load(d), "local", d)
    assert first_bytes != second_bytes      # the nonce moved
    assert fp1 == fp2                       # the identity did not


# ── 3. the boot guard ──────────────────────────────────────────────────

def _lines(data_root):
    p = Path(data_root) / "memory" / "boot-ritual.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_first_boot_records_and_stays_silent(tmp_path):
    d = _dotenv(tmp_path)
    out = boot_ring_guard.check(tmp_path, _ring(), "local", d)
    assert out["status"] == "first"
    assert len(_lines(tmp_path)) == 1
    assert notices.pending(tmp_path) == []


def test_same_ring_is_silent_on_the_next_boot(tmp_path):
    d = _dotenv(tmp_path)
    boot_ring_guard.check(tmp_path, _ring(), "local", d)
    out = boot_ring_guard.check(tmp_path, _ring(), "local", d)
    assert out["status"] == "same"
    assert notices.pending(tmp_path) == []


def test_changed_ring_warns_and_raises_one_notice(tmp_path):
    d = _dotenv(tmp_path)
    boot_ring_guard.check(tmp_path, _ring(active="nebius"), "local", d)
    out = boot_ring_guard.check(tmp_path, _ring(active="openai"), "local", d)
    assert out["status"] == "changed"
    assert out["before"] != out["after"]
    pend = notices.pending(tmp_path)
    assert len(pend) == 1 and pend[0]["kind"] == "malfunction"


def test_a_changed_ring_notices_once_then_stays_quiet(tmp_path):
    d = _dotenv(tmp_path)
    boot_ring_guard.check(tmp_path, _ring(active="nebius"), "local", d)
    boot_ring_guard.check(tmp_path, _ring(active="openai"), "local", d)
    out = boot_ring_guard.check(tmp_path, _ring(active="openai"), "local", d)
    assert out["status"] == "same"
    assert len(notices.pending(tmp_path)) == 1     # no stacking


def test_the_record_names_the_parts_not_just_a_hash(tmp_path):
    d = _dotenv(tmp_path)
    boot_ring_guard.check(tmp_path, _ring(), "local", d)
    row = _lines(tmp_path)[0]
    assert row["store"] == "local"
    assert row["active"] == "nebius"
    assert "nebius" in row["slots"]
    assert "key" not in json.dumps(row).lower() or "key-material" not in json.dumps(row)


def test_guard_never_raises(tmp_path):
    d = _dotenv(tmp_path)
    boot_ring_guard.check(tmp_path, None, "local", d)          # no ring at all
    boot_ring_guard.check(tmp_path, {"_active": 7}, "local", d)  # junk ring
    blocker = tmp_path / "memory"
    blocker.write_text("a FILE where a directory must be", encoding="utf-8")
    boot_ring_guard.check(tmp_path, _ring(), "local", d)       # unwritable record
