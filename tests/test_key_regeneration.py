"""Regenerate and replace the Aedelgard key from the Body.

Contract: SPEC_key_regeneration.md (section 6, K1-K17). The service is the
stand-in in tests/_key_broker.py, which follows aedelgard-service
docs/SPEC_key_rotation.md. Every key in this file is made up.
"""

import json
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

from harness import cloud_connection as cc  # noqa: E402
from harness import keyring as kr  # noqa: E402
from harness import local_keyring as lk  # noqa: E402
from harness import mind_sync as ms  # noqa: E402
from _key_broker import FakeBroker  # noqa: E402

OLD = "aedk_made_up_old_" + "o" * 24
STRANGER = "aedk_made_up_stranger_" + "s" * 20
VAULT = "aedv_made_up_vault_" + "v" * 24
DEAD_BROKER = "http://127.0.0.1:9"
TENANT = "t_made_up"
SEALED_FILES = {".env", "keyring.enc", lk.RING_NAME, lk.SECRET_NAME}


@pytest.fixture()
def kro():
    """The module under test. Imported per test so each one fails on its own."""
    from harness import key_rotation
    return key_rotation


@pytest.fixture()
def broker():
    b = FakeBroker().start()
    b.add_tenant(TENANT, OLD)
    yield b
    b.stop()


def _clean_env(monkeypatch, tmp_path, dotenv):
    for name in ("AEDELGARD_AEDK", "AEDELGARD_BROKER_URL", "AEDELGARD_VAULT_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path / "device"))


def _seed_mind(root: Path, mind_id="mind-made-up-1") -> str:
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "mind_id").write_text(mind_id + "\n", encoding="utf-8")
    (root / "memory").mkdir(parents=True, exist_ok=True)
    (root / "memory" / "MEMORY.md").write_text("# a made-up memory\n", encoding="utf-8")
    return mind_id


@pytest.fixture()
def legacy(tmp_path, monkeypatch, broker):
    """A Body set up through the key path: key in .env, ring sealed under it."""
    root = tmp_path / "body"
    root.mkdir()
    dotenv = root / ".env"
    dotenv.write_text("AGENT_PROVIDER=anthropic\n"
                      f"AEDELGARD_BROKER_URL={broker.url}\n"
                      f"AEDELGARD_AEDK={OLD}\n", encoding="utf-8")
    kr.save(dotenv, OLD, kr.set_key({}, "anthropic", "sk-ant-made-up-attached"))
    _clean_env(monkeypatch, tmp_path, dotenv)
    _seed_mind(root)
    return dotenv, root


@pytest.fixture()
def local(tmp_path, monkeypatch, broker):
    """A Body set up with a local model key, with a key connected afterwards."""
    root = tmp_path / "body"
    root.mkdir()
    dotenv = root / ".env"
    ring = {"openai": {"key": "made-up-provider-key"}, "_active": "openai"}
    lk.save(dotenv, ring)
    lk.write_config(dotenv, ring)
    _clean_env(monkeypatch, tmp_path, dotenv)
    cc.connect(dotenv, OLD, env=os.environ)
    monkeypatch.setenv("AEDELGARD_BROKER_URL", broker.url)
    _seed_mind(root)
    return dotenv, root


def _env_key(dotenv: Path) -> str:
    return kr.env_get(dotenv, "AEDELGARD_AEDK") or ""


def _journal(dotenv: Path) -> dict:
    return json.loads((dotenv.parent / "key_rotation.json").read_text(encoding="utf-8"))


def _leaks(root: Path, *secrets: str) -> list[str]:
    """Files under root (other than the sealed stores and .env) that carry a key."""
    hits = []
    for p in root.rglob("*"):
        if not p.is_file() or p.name in SEALED_FILES:
            continue
        data = p.read_bytes()
        if any(s.encode() in data for s in secrets):
            hits.append(str(p.relative_to(root)))
    return hits


# ── K1: regenerate on a legacy ring ───────────────────────────────────────

def test_regenerate_on_a_legacy_ring(kro, legacy, broker):
    dotenv, root = legacy
    out = kro.regenerate(dotenv, root)
    assert out["status"] == "rotated"
    assert out["generation"] == 2
    assert out["old_key_off_at"] > 0
    new = _env_key(dotenv)
    assert new.startswith("aedkp_") and new != OLD      # made on this machine
    assert out["private"] is True
    assert os.environ["AEDELGARD_AEDK"] == new
    assert OLD not in dotenv.read_text(encoding="utf-8")
    assert broker.accepts(new) and not broker.accepts(OLD)
    ring = kr.load(dotenv, new)
    assert ring["anthropic"]["key"] == "sk-ant-made-up-attached"
    assert ring["_aedk_retired"]["secret"] == OLD
    assert "_aedk_pending" not in ring
    with pytest.raises(ValueError):
        kr.load(dotenv, OLD)
    assert new not in json.dumps(out) and OLD not in json.dumps(out)
    assert kro.status(dotenv)["state"] == "confirmed"
    # rotate came before confirm, and the keyring went up under the new key
    posts = broker.paths("POST")
    assert posts.index("/v1/key/rotate") < posts.index("/v1/key/rotate/confirm")
    assert out["keyring_uploaded"] is True
    stored = broker.tenants[TENANT]["keyring"]["blob"]
    assert kr.unseal_keyring(new, stored)["anthropic"]["key"] == "sk-ant-made-up-attached"
    with pytest.raises(ValueError):
        kr.unseal_keyring(OLD, stored)


# ── K2: regenerate on a local-keyring Body ────────────────────────────────

def test_regenerate_on_a_local_keyring_body(kro, local, broker):
    dotenv, root = local
    ring_before = lk.load(dotenv)
    out = kro.regenerate(dotenv, root)
    assert out["status"] == "rotated"
    assert out["keyring_uploaded"] is None          # no key-sealed ring on this Body
    new = _env_key(dotenv)
    assert new != OLD and broker.accepts(new) and not broker.accepts(OLD)
    assert os.environ["AEDELGARD_AEDK"] == new
    ring = lk.load(dotenv)
    assert ring["openai"] == ring_before["openai"] and ring["_active"] == "openai"
    assert ring["_aedk_retired"]["secret"] == OLD
    assert "key" not in ring["_aedk_retired"]        # never exported as a capability
    assert "aedelgard" not in ring                    # no new home for the key was added
    from harness import capabilities
    assert OLD not in capabilities.ring_env(ring).values()
    assert "_aedk_retired" not in kr.masked(ring)


# ── K3: the reply carrying the new key is lost ────────────────────────────

def test_a_lost_rotate_reply_changes_nothing(kro, legacy, broker):
    dotenv, root = legacy
    broker.faults.add("rotate_reply_lost")
    with pytest.raises(kro.RotationError) as e:
        kro.regenerate(dotenv, root)
    assert e.value.stage == "rotate"
    assert _env_key(dotenv) == OLD
    assert broker.accepts(OLD)
    assert "_aedk_pending" not in kr.load(dotenv, OLD)
    assert kro.status(dotenv)["state"] == "idle"
    broker.faults.clear()
    assert kro.regenerate(dotenv, root)["status"] == "rotated"   # and it can be tried again


# ── K4: confirm cannot be reached ─────────────────────────────────────────

def test_confirm_unreachable_keeps_the_pending_key_and_resume_finishes(kro, legacy, broker):
    dotenv, root = legacy
    broker.faults.add("confirm_down")
    with pytest.raises(kro.RotationError) as e:
        kro.regenerate(dotenv, root)
    assert e.value.stage == "confirm"
    assert _env_key(dotenv) == OLD and broker.accepts(OLD)
    ring = kr.load(dotenv, OLD)
    pending = ring["_aedk_pending"]["secret"]
    from harness.device_key import wire
    assert wire(pending) in broker.pending_keys()
    assert kro.status(dotenv)["state"] == "pending"
    assert kro.resume(dotenv, root)["action"] == "waiting"       # still down
    with pytest.raises(kro.RotationError) as again:
        kro.regenerate(dotenv, root)                              # not while one is open
    assert again.value.stage == "preflight"
    broker.faults.clear()
    assert kro.resume(dotenv, root)["action"] == "confirmed"
    assert _env_key(dotenv) == pending
    assert broker.accepts(pending) and not broker.accepts(OLD)
    assert kr.load(dotenv, pending)["_aedk_retired"]["secret"] == OLD


# ── K5: confirm took effect, its reply was lost ───────────────────────────

def test_a_lost_confirm_reply_is_recovered_by_resume(kro, legacy, broker):
    dotenv, root = legacy
    broker.faults.add("confirm_reply_lost")
    with pytest.raises(kro.RotationError) as e:
        kro.regenerate(dotenv, root)
    assert e.value.stage == "confirm"
    assert not broker.accepts(OLD)                   # the service already cut it
    assert _env_key(dotenv) == OLD                   # the Body does not know yet
    assert kro.resume(dotenv, root)["action"] == "confirmed"
    new = _env_key(dotenv)
    assert broker.accepts(new)
    assert kro.status(dotenv)["generation"] == 2


# ── K6: the pending key expired ───────────────────────────────────────────

def test_an_expired_pending_key_is_discarded(kro, legacy, broker):
    dotenv, root = legacy
    broker.faults.add("confirm_down")
    with pytest.raises(kro.RotationError):
        kro.regenerate(dotenv, root)
    broker.faults.clear()
    broker.expire_pending()
    assert kro.resume(dotenv, root)["action"] == "discarded"
    assert _env_key(dotenv) == OLD and broker.accepts(OLD)
    assert "_aedk_pending" not in kr.load(dotenv, OLD)
    assert kro.status(dotenv)["state"] == "idle"
    assert kro.resume(dotenv, root)["action"] == "none"


# ── K7: the backup is re-sealed under the new key ─────────────────────────

def test_finish_backup_reseals_and_drops_the_retired_key(kro, legacy, broker):
    dotenv, root = legacy
    kro.regenerate(dotenv, root)
    new = _env_key(dotenv)
    out = kro.finish_backup(dotenv, root)
    assert out["mind_uploaded"] is True
    mind = broker.tenants[TENANT]["mind"]
    assert mind["gen"] == 2
    assert ms.unseal_mind(new, mind["blob"])
    with pytest.raises(ValueError):
        ms.unseal_mind(OLD, mind["blob"])
    assert "_aedk_retired" not in kr.load(dotenv, new)
    st = kro.status(dotenv)
    assert st["state"] == "done" and st["mind_uploaded"] is True
    assert kro.resume(dotenv, root)["action"] == "none"


# ── K8: an upload fails ───────────────────────────────────────────────────

def test_a_failed_upload_keeps_the_retired_key_until_resume(kro, legacy, broker):
    dotenv, root = legacy
    kro.regenerate(dotenv, root)
    new = _env_key(dotenv)
    broker.faults.add("mind_upload_down")
    out = kro.finish_backup(dotenv, root)
    assert out["mind_uploaded"] is False and out["reason"]
    assert kr.load(dotenv, new)["_aedk_retired"]["secret"] == OLD
    assert kro.status(dotenv)["state"] == "confirmed"
    broker.faults.clear()
    res = kro.resume(dotenv, root)
    assert res["action"] == "uploads_resumed"
    assert kro.status(dotenv)["state"] == "done"
    assert "_aedk_retired" not in kr.load(dotenv, new)


def test_a_failed_keyring_upload_is_recorded_not_raised(kro, legacy, broker):
    dotenv, root = legacy
    broker.faults.add("keyring_upload_down")
    out = kro.regenerate(dotenv, root)
    assert out["status"] == "rotated" and out["keyring_uploaded"] is False
    broker.faults.clear()
    assert kro.finish_backup(dotenv, root)["keyring_uploaded"] is True
    assert broker.tenants[TENANT]["keyring"] is not None


# ── K9: replace, same mind, on a local-keyring Body ───────────────────────

def test_replace_with_the_same_mind_moves_no_memory(kro, local, broker):
    dotenv, root = local
    broker.store_mind(TENANT, b"AEDMIND2" + b"\x00" * 64, mind_id="mind-made-up-1")
    ms.set_continuous(root, True)
    new = broker.rotate_elsewhere(OLD)
    with pytest.raises(RuntimeError):
        ms.MindSyncClient(broker_url=broker.url, aedk=OLD).meta()
    assert kro.status(dotenv)["key_refused"] is True
    broker.log.clear()
    out = kro.replace(dotenv, root, new)
    assert out == {"status": "replaced", "same_mind": True}
    assert _env_key(dotenv) == new and os.environ["AEDELGARD_AEDK"] == new
    assert lk.load(dotenv)["_aedk_retired"]["secret"] == OLD
    assert kro.status(dotenv)["key_refused"] is False
    assert ms.load_sync_state(root)["continuous"] is True
    assert "/v1/sync/mind" not in broker.paths()             # meta only: nothing moved
    assert "/v1/sync/keyring" not in broker.paths()
    assert lk.load(dotenv)["openai"]["key"] == "made-up-provider-key"


def test_replace_works_on_a_legacy_ring_too(kro, legacy, broker):
    dotenv, root = legacy
    new = broker.rotate_elsewhere(OLD)
    assert kro.replace(dotenv, root, new)["status"] == "replaced"
    assert _env_key(dotenv) == new
    assert kr.load(dotenv, new)["anthropic"]["key"] == "sk-ant-made-up-attached"
    with pytest.raises(ValueError):
        kr.load(dotenv, OLD)


# ── K10: replace with a different mind ────────────────────────────────────

def test_replace_refuses_a_different_mind(kro, local, broker):
    dotenv, root = local
    broker.add_tenant("t_other", STRANGER)
    broker.store_mind("t_other", b"AEDMIND2" + b"\x00" * 64, mind_id="someone-elses-mind")
    before = dotenv.read_bytes()
    with pytest.raises(kro.DifferentMind):
        kro.replace(dotenv, root, STRANGER)
    assert dotenv.read_bytes() == before
    assert os.environ["AEDELGARD_AEDK"] == OLD
    assert "_aedk_retired" not in lk.load(dotenv)


# ── K11: replace with a key the service refuses ───────────────────────────

def test_replace_refuses_a_key_the_service_refuses(kro, local, broker, monkeypatch):
    dotenv, root = local
    before = dotenv.read_bytes()
    with pytest.raises(kro.KeyNotAccepted):
        kro.replace(dotenv, root, "aedk_made_up_unknown_" + "u" * 20)
    with pytest.raises(kro.KeyNotAccepted):
        kro.replace(dotenv, root, "sk-ant-not-an-aedelgard-key")
    assert dotenv.read_bytes() == before
    monkeypatch.setenv("AEDELGARD_BROKER_URL", DEAD_BROKER)
    with pytest.raises(kro.RotationError) as e:
        kro.replace(dotenv, root, STRANGER)       # silence is not acceptance
    assert e.value.stage == "preflight"
    assert dotenv.read_bytes() == before


# ── K12: the "key not accepted" state ─────────────────────────────────────

def test_refused_state_is_set_persisted_and_cleared(kro, legacy, broker):
    dotenv, root = legacy
    assert kro.status(dotenv)["key_refused"] is False
    new = broker.rotate_elsewhere(OLD)
    with pytest.raises(RuntimeError):
        ms.MindSyncClient(broker_url=broker.url, aedk=OLD).meta()
    assert kro.status(dotenv)["key_refused"] is True
    assert _journal(dotenv)["key_refused"] is True               # on disk, survives a restart
    assert _journal(dotenv)["refused_at"] > 0
    assert (root / "memory" / "MEMORY.md").exists()              # local memory untouched
    ms.MindSyncClient(broker_url=broker.url, aedk=new).meta()    # another key says nothing about ours
    assert kro.status(dotenv)["key_refused"] is True
    kro.replace(dotenv, root, new)
    kro.note_refused(dotenv)                                      # as if a stale refusal lingered
    ms.MindSyncClient(broker_url=broker.url, aedk=new).meta()    # the stored key is accepted
    assert kro.status(dotenv)["key_refused"] is False


def test_a_refused_candidate_key_does_not_mark_the_stored_key(kro, legacy, broker):
    dotenv, _root = legacy
    with pytest.raises(RuntimeError):
        ms.MindSyncClient(broker_url=broker.url,
                          aedk="aedk_made_up_unknown_" + "u" * 20).meta()
    assert kro.status(dotenv)["key_refused"] is False


# ── K13: no key outside the sealed stores ─────────────────────────────────

def test_no_key_in_journal_ledger_or_log(kro, legacy, broker, caplog):
    dotenv, root = legacy
    with caplog.at_level(logging.DEBUG):
        kro.regenerate(dotenv, root)
        new = _env_key(dotenv)
        kro.finish_backup(dotenv, root)
    assert OLD not in caplog.text and new not in caplog.text
    assert _leaks(root, OLD, new) == []
    assert set(_journal(dotenv)) >= {"state", "generation", "old_key_off_at",
                                     "keyring_uploaded", "mind_uploaded", "key_refused"}
    st = json.dumps(kro.status(dotenv))
    assert OLD not in st and new not in st


# ── K14: the routes ───────────────────────────────────────────────────────

@pytest.fixture()
def tower(legacy):
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    c = app.test_client()
    return c, {"X-Aedelgard-Reveal-Token": app.config["REVEAL_TOKEN"]}


def _wait_done(c, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        st = c.get("/api/aedk/rotation").get_json()
        if st["state"] == "done":
            return st
        time.sleep(0.2)
    raise AssertionError(f"backup did not finish: {st}")


def test_regenerate_route_is_gated_and_needs_confirm(tower, legacy, broker):
    c, hdr = tower
    dotenv, _root = legacy
    assert c.post("/api/aedk/regenerate", json={"confirm": True}).status_code == 403
    assert c.post("/api/aedk/regenerate", json={"confirm": True},
                  headers={**hdr, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/api/aedk/regenerate", json={}, headers=hdr).status_code == 400
    assert c.post("/api/aedk/replace", json={"key": STRANGER}).status_code == 403
    assert _env_key(dotenv) == OLD and broker.accepts(OLD)
    assert "/v1/key/rotate" not in broker.paths()


def test_regenerate_route_happy_path_and_status(tower, legacy, broker):
    c, hdr = tower
    dotenv, _root = legacy
    st = c.get("/api/aedk/rotation")
    assert st.status_code == 200 and st.get_json()["state"] == "idle"
    r = c.post("/api/aedk/regenerate", json={"confirm": True}, headers=hdr)
    assert r.status_code == 200, r.get_data()
    j = r.get_json()
    new = _env_key(dotenv)
    assert j["status"] == "rotated" and j["generation"] == 2 and j["backup"] == "started"
    assert new != OLD and new not in r.get_data(as_text=True)
    done = _wait_done(c)
    assert done["mind_uploaded"] is True
    assert new not in json.dumps(done) and OLD not in json.dumps(done)
    assert broker.tenants[TENANT]["mind"]["gen"] == 2
    # the new key is read through the existing reveal route, and nowhere else
    assert c.get("/api/aedk", headers=hdr).get_json()["key"] == new


def test_regenerate_route_refuses_while_one_is_in_progress(tower, legacy, broker):
    c, hdr = tower
    dotenv, _root = legacy
    (dotenv.parent / "key_rotation.json").write_text(
        json.dumps({"state": "pending", "generation": 2, "started_at": time.time()}),
        encoding="utf-8")
    r = c.post("/api/aedk/regenerate", json={"confirm": True}, headers=hdr)
    assert r.status_code == 409
    assert "/v1/key/rotate" not in broker.paths()


def test_regenerate_route_reports_the_failed_stage(tower, legacy, broker):
    c, hdr = tower
    broker.faults.add("rotate_reply_lost")
    r = c.post("/api/aedk/regenerate", json={"confirm": True}, headers=hdr)
    assert r.status_code == 502
    assert r.get_json()["stage"] == "rotate"


def test_replace_route(tower, legacy, broker):
    c, hdr = tower
    dotenv, _root = legacy
    bad = c.post("/api/aedk/replace", json={"key": "aedk_made_up_unknown_" + "u" * 20},
                 headers=hdr)
    assert bad.status_code == 400
    broker.add_tenant("t_other", STRANGER)
    broker.store_mind("t_other", b"AEDMIND2" + b"\x00" * 64, mind_id="someone-elses-mind")
    other = c.post("/api/aedk/replace", json={"key": STRANGER}, headers=hdr)
    assert other.status_code == 409 and other.get_json()["different_mind"] is True
    new = broker.rotate_elsewhere(OLD)
    ok = c.post("/api/aedk/replace", json={"key": new}, headers=hdr)
    assert ok.status_code == 200 and ok.get_json()["status"] == "replaced"
    assert new not in ok.get_data(as_text=True)
    assert _env_key(dotenv) == new


# ── K15: superseded by tests/test_aedelgard_key_panel.py (P7) ─────────────


# ── K16: a backup still sealed under the previous key ─────────────────────

def test_verify_reports_a_stale_backup(tower, legacy, broker):
    c, _hdr = tower
    _dotenv, root = legacy
    broker.store_mind(TENANT, ms.seal_mind(OLD, ms.build_mind_zip(root)),
                      mind_id="mind-made-up-1")
    r = c.post("/api/setup/verify-aedk", json={"aedk": OLD, "broker": broker.url})
    assert r.status_code == 200 and r.get_json().get("stale_backup") is False
    new = broker.rotate_elsewhere(OLD)                 # generation 2, blob still generation 1
    r = c.post("/api/setup/verify-aedk", json={"aedk": new, "broker": broker.url})
    assert r.status_code == 200 and r.get_json()["stale_backup"] is True


def test_previous_key_opens_a_stale_backup_and_is_never_sent(legacy, broker, tmp_path):
    _dotenv, root = legacy
    broker.store_mind(TENANT, ms.seal_mind(OLD, ms.build_mind_zip(root)),
                      mind_id="mind-made-up-1")
    new = broker.rotate_elsewhere(OLD)
    fresh = tmp_path / "new-machine"
    fresh.mkdir()
    with pytest.raises(ValueError):
        ms.MindSyncClient(broker_url=broker.url, aedk=new).pull(fresh)
    broker.log.clear()
    client = ms.MindSyncClient(broker_url=broker.url, aedk=new, previous_key=OLD)
    client.pull(fresh)
    assert (fresh / "config" / "mind_id").read_text(encoding="utf-8").strip() == "mind-made-up-1"
    assert client._seal_key() == new                   # it never seals with the old key
    assert not broker.sent(OLD)
    assert broker.sent(new)                            # the control: the log does see keys


# ── K17: a separate vault key keeps sealing the mind ──────────────────────

def test_with_a_vault_key_only_the_door_changes(kro, legacy, broker, monkeypatch):
    dotenv, root = legacy
    monkeypatch.setenv("AEDELGARD_VAULT_KEY", VAULT)
    kro.regenerate(dotenv, root)
    new = _env_key(dotenv)
    assert kro.finish_backup(dotenv, root)["mind_uploaded"] is True
    blob = broker.tenants[TENANT]["mind"]["blob"]
    assert ms.unseal_mind(VAULT, blob)
    with pytest.raises(ValueError):
        ms.unseal_mind(new, blob)
    assert not broker.sent(VAULT)
