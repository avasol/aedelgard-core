"""Wave 4 F10 acceptance tests: mind_sync preserves headers on 401 retry and supports push backoff."""
from __future__ import annotations

from unittest.mock import patch

from harness import mind_sync


def test_request_401_retry_preserves_caller_headers():
    client = mind_sync.MindSyncClient.__new__(mind_sync.MindSyncClient)
    client.broker_url = "https://broker.example.test"
    client._token = "stale-token"
    client.device_id = "dev-1"
    client.device_fingerprint = "fp-1"

    seen_headers: list[dict] = []

    class FakeResp:
        def __init__(self, status_code: int):
            self.status_code = status_code
            self.text = ""

        def json(self):
            return {"device_token": "fresh-token"}

    class FakeHttpxClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def request(self, method, url, headers=None, **kw):
            seen_headers.append(dict(headers or {}))
            if len(seen_headers) == 1:
                return FakeResp(401)
            return FakeResp(200)

    def fake_mint(_http_client):
        client._token = "fresh-token"

    with patch.object(client, "_mint", side_effect=fake_mint), \
         patch("httpx.Client", FakeHttpxClient):
        resp = client._request(
            "PUT",
            "/v1/vault",
            headers={"X-Mind-SHA256": "abc123", "X-Mind-Id": "mind-42"},
            content=b"blob",
        )

    assert resp.status_code == 200
    assert len(seen_headers) == 2
    assert seen_headers[0].get("X-Mind-SHA256") == "abc123"
    assert seen_headers[1].get("X-Mind-SHA256") == "abc123"
    assert seen_headers[1].get("X-Mind-Id") == "mind-42"


def test_push_backoff_helpers_and_should_push():
    state = {"continuous": True, "last_push_at": 0.0, "last_ok_at": 0.0, "last_result": ""}
    now = 1_700_000_000.0

    mind_sync.record_push_failure(state, now, "timeout 1")
    assert state["consecutive_failures"] == 1
    first_wait = state["next_push_after"] - now
    assert first_wait >= 60.0
    assert mind_sync.should_push(now - 600.0, 0.0, now + 30.0, next_push_after=state["next_push_after"]) is False
    assert mind_sync.should_push(now - 600.0, 0.0, state["next_push_after"] + 1.0, next_push_after=state["next_push_after"]) is True

    mind_sync.record_push_failure(state, now + 200.0, "timeout 2")
    assert state["consecutive_failures"] == 2
    second_wait = state["next_push_after"] - (now + 200.0)
    assert second_wait > first_wait

    mind_sync.record_push_success(state, now + 1000.0, {"sha256": "abcdef1234567890"})
    assert state["consecutive_failures"] == 0
    assert state["next_push_after"] == 0.0
    assert "ok sha256:abcdef123456" in state["last_result"]
