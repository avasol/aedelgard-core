"""THE ONE PEN (2026-10-02): two bodies of one lineage must not overwrite each
other silently. The body that is behind the vault does not push."""
import json

import pytest

from harness import mind_sync as ms


def _receipts(root, *recs):
    with (root / "sync_receipts.jsonl").open("w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")


META = {"exists": True, "sha256": "aaa", "mind_id": "M", "uploaded_at": 1790958471}


def test_the_writer_of_record_is_current(tmp_path):
    _receipts(tmp_path, {"event": "push", "sha256": "aaa"})
    assert ms.vault_is_ahead(tmp_path, META) is False


def test_another_body_pushed_since(tmp_path):
    _receipts(tmp_path, {"event": "push", "sha256": "old"})
    assert ms.vault_is_ahead(tmp_path, META) is True


def test_adopted_body_is_current_until_the_vault_moves(tmp_path):
    _receipts(tmp_path, {"event": "adopt", "vault_sha256": "aaa"})
    assert ms.vault_is_ahead(tmp_path, META) is False
    assert ms.vault_is_ahead(tmp_path, {**META, "sha256": "bbb"}) is True


def test_adopted_without_a_digest_cannot_prove_it_is_current(tmp_path):
    # Field Mac: adopted under 1.27.28, whose receipt carries no digest.
    _receipts(tmp_path, {"event": "adopt", "staged": True, "sealed_bytes": 1})
    assert ms.vault_is_ahead(tmp_path, META) is True


def test_legacy_pusher_without_digest_continues(tmp_path):
    _receipts(tmp_path, {"event": "push"})
    assert ms.vault_is_ahead(tmp_path, META) is False


def test_newest_lineage_receipt_wins_and_refusals_do_not_count(tmp_path):
    _receipts(tmp_path, {"event": "push", "sha256": "old"},
              {"event": "pull", "vault_sha256": "aaa"},
              {"event": "push_refused", "vault_sha256": "zzz"})
    assert ms.vault_is_ahead(tmp_path, META) is False


def test_empty_vault_or_no_digest_never_blocks(tmp_path):
    _receipts(tmp_path, {"event": "adopt"})
    assert ms.vault_is_ahead(tmp_path, {"exists": False}) is False
    assert ms.vault_is_ahead(tmp_path, {"exists": True, "mind_id": "M"}) is False


def test_push_refuses_before_sealing_anything(tmp_path, monkeypatch):
    _receipts(tmp_path, {"event": "adopt", "vault_sha256": "older"})
    monkeypatch.setattr(ms, "mind_identity", lambda root: "M")
    c = ms.MindSyncClient.__new__(ms.MindSyncClient)
    monkeypatch.setattr(c, "meta", lambda: dict(META), raising=False)

    def no_network(*a, **k):
        raise AssertionError("must not seal or POST when the vault is ahead")
    monkeypatch.setattr(c, "_request", no_network, raising=False)
    monkeypatch.setattr(ms, "build_mind_zip", no_network)
    with pytest.raises(ms.VaultAhead) as ei:
        c.push(tmp_path)
    assert isinstance(ei.value, ms.VaultOccupied)  # the Living Shadow pauses, never retries
    assert "NEWER copy of this same mind" in str(ei.value)
    last = json.loads((tmp_path / "sync_receipts.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert last["event"] == "push_refused" and last["vault_sha256"] == "aaa"


def test_pull_and_adopt_receipts_carry_the_digest():
    import inspect
    from harness import homecoming
    assert '"vault_sha256": hashlib.sha256(sealed).hexdigest()' in inspect.getsource(ms.MindSyncClient.pull_from_blob)
    assert '"vault_sha256": _hl.sha256(blob).hexdigest()' in inspect.getsource(homecoming)
