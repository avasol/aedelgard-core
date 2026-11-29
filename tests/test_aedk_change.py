"""THE TURNED KEY — view + change the aedk on /keys (2026-07-11).

The one key IS the account. It shows scrambled at the top of /keys, the eye
reveals it (browser -> localhost, no further), and it may be CHANGED there —
the only place. The hard contract: changing the aedk RE-SEALS keyring.enc
under the new key in the same gesture, or every attachment is orphaned
(the ring is HKDF-sealed under the aedk).

Broker in these tests points at a dead local port: live validation follows
the honest-door discipline (fail-open on network silence), and the keyring
push is best-effort by design.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from harness import keyring as kr  # noqa: E402
from tower.app import create_tower  # noqa: E402

OLD = "aedk_oldkey_0123456789abcdef"
NEW = "aedk_newkey_fedcba9876543210"
DEAD_BROKER = "http://127.0.0.1:9"  # nothing listens: fail-open, push skipped


@pytest.fixture()
def body(tmp_path, monkeypatch):
    """A set-up body: .env with the OLD aedk + a ring holding one attachment."""
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "AGENT_PROVIDER=aedelgard\n"
        f"AEDELGARD_BROKER_URL={DEAD_BROKER}\n"
        f"AEDELGARD_AEDK={OLD}\n",
        encoding="utf-8",
    )
    kr.save(dotenv, OLD, kr.set_key({}, "anthropic", "sk-ant-attached"))
    # _aedk_and_broker prefers process env — make the .env the only truth.
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.delenv("AEDELGARD_BROKER_URL", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), dotenv


def test_reveal_returns_the_production_key(body):
    c, _ = body
    hdr = {"X-Aedelgard-Reveal-Token": c.application.config["REVEAL_TOKEN"]}
    j = c.get("/api/aedk", headers=hdr).get_json()
    assert j["present"] is True
    assert j["key"] == OLD


def test_keys_state_carries_masked_tail_never_the_key(body):
    c, _ = body
    j = c.get("/api/keys").get_json()
    assert j["aedk_present"] is True
    assert j["aedk_tail"] == OLD[-4:]
    assert j["aedk_prefix"] == "aedk_"
    assert OLD not in str(j)  # the full key never rides the state payload


def test_change_reseals_the_ring_under_the_new_key(body):
    c, dotenv = body
    r = c.post("/api/aedk", json={"key": NEW})
    assert r.status_code == 200
    assert r.get_json()["relaunch"] is True
    # .env carries the new key, verified by substance
    env = dotenv.read_text(encoding="utf-8")
    assert f"AEDELGARD_AEDK={NEW}" in env
    assert OLD not in env
    # the ring unseals under the NEW key with its attachment intact…
    ring = kr.load(dotenv, NEW)
    assert ring["anthropic"]["key"] == "sk-ant-attached"
    # …and the OLD key no longer opens it
    with pytest.raises(ValueError):
        kr.load(dotenv, OLD)


def test_change_rejects_provider_key_with_signpost(body):
    c, dotenv = body
    r = c.post("/api/aedk", json={"key": "sk-ant-not-an-aedk"})
    assert r.status_code == 400
    assert "Aedelgard key" in r.get_json()["error"]
    assert f"AEDELGARD_AEDK={OLD}" in dotenv.read_text(encoding="utf-8")


def test_change_rejects_garbage_prefix(body):
    c, _ = body
    r = c.post("/api/aedk", json={"key": "hunter2"})
    assert r.status_code == 400
    assert "aedk_" in r.get_json()["error"]


def test_change_rejects_the_same_key(body):
    c, _ = body
    r = c.post("/api/aedk", json={"key": OLD})
    assert r.status_code == 400
    assert "already" in r.get_json()["error"]


def test_change_rejects_empty(body):
    c, _ = body
    r = c.post("/api/aedk", json={})
    assert r.status_code == 400


def test_grk_admin_keys_pass_the_gate(body):
    c, dotenv = body
    r = c.post("/api/aedk", json={"key": "grk_admin_0123456789abcdef"})
    assert r.status_code == 200
    assert "AEDELGARD_AEDK=grk_admin_0123456789abcdef" in dotenv.read_text(encoding="utf-8")


def test_keyless_body_cannot_turn_what_it_lacks(tmp_path, monkeypatch):
    dotenv = tmp_path / ".env"
    dotenv.write_text("AGENT_PROVIDER=anthropic\nANTHROPIC_API_KEY=sk-x\n", encoding="utf-8")
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    c = app.test_client()
    hdr = {"X-Aedelgard-Reveal-Token": app.config["REVEAL_TOKEN"]}
    assert c.get("/api/aedk", headers=hdr).get_json()["present"] is False
    assert c.post("/api/aedk", json={"key": NEW}).status_code == 403


def test_change_strips_surrounding_quotes_and_spaces(body):
    c, dotenv = body
    quoted = f'  "{NEW}"  '
    r = c.post("/api/aedk", json={"key": quoted})
    assert r.status_code == 200
    env = dotenv.read_text(encoding="utf-8")
    assert f"AEDELGARD_AEDK={NEW}" in env
