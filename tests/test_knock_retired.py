"""THE HERALD'S DOOR is retired (2026-10-10, Decision: "dead drop only for now").

A knock spawned a full turn for a visitor. Kin now write sealed letters through the
dead drop (harness/kin_drop.py); a letter is words, never an order. /api/knock stays
as a route only to say so: 410, and no turn, whoever knocks and however it is signed.
Replaces tests/test_knock_door.py and tests/test_knock_kin.py.
"""
import asyncio
import json
import threading

from tower.app import create_tower


class FakeScheduler:
    def __init__(self):
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()


class FakeAgent:
    def __init__(self):
        self.calls = []
        self.last_usage = {}

    async def respond(self, message, channel_id="default"):
        self.calls.append((channel_id, message))
        return "should never run"


def _client(tmp_path, monkeypatch, agent):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    app = create_tower(agent=agent, scheduler=FakeScheduler())
    app.config["TESTING"] = True
    return app.test_client()


def test_knock_is_gone_and_runs_no_turn(tmp_path, monkeypatch):
    agent = FakeAgent()
    c = _client(tmp_path, monkeypatch, agent)
    r = c.post("/api/knock", json={"from": "PeerA", "message": "the veil is mended"})
    assert r.status_code == 410
    body = r.get_json()
    assert "dead drop" in json.dumps(body).lower()
    assert agent.calls == []


def test_signed_looking_knock_is_gone_too(tmp_path, monkeypatch):
    agent = FakeAgent()
    c = _client(tmp_path, monkeypatch, agent)
    r = c.post("/api/knock", data=b'{"from":"Galadriel","message":"x"}',
               headers={"Content-Type": "application/json", "X-Kin-Sig": "a" * 64,
                        "X-Kin-From": "Galadriel", "X-Kin-Ts": "1759250000",
                        "X-Kin-Nonce": "n" * 16})
    assert r.status_code == 410
    assert agent.calls == []


def test_no_brain_body_also_says_gone(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    r = app.test_client().post("/api/knock", json={"from": "A", "message": "hi"})
    assert r.status_code == 410


def test_dead_drop_still_ships():
    import harness.kin_drop  # noqa: F401  the replacement must stay importable
