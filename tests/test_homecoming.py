"""THE HOMECOMING, VISIBLE: first-key-in mind download as a background job.

Contract:
  1. A successful pull walks connecting -> downloading -> unsealing -> restoring
     -> done, and the page can read bytes_done / bytes_total throughout.
  2. An adopted mind does NOT start pushing (continuous off), same rule as
     /api/sync/pull, because a sibling body is probably still alive.
  3. A failure ends in phase=error with a plain message; never an exception.
  4. An empty vault ends in phase=skipped.
  5. The streamed download reports progress up to Content-Length.
  6. The setup page polls the endpoint and relaunches only after the job.
"""
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import homecoming as hc  # noqa: E402
from harness import mind_sync as ms  # noqa: E402
import _tower_source

ROOT = Path(__file__).resolve().parent.parent


def _wait(timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if hc.status()["phase"] in ("done", "error", "skipped"):
            return hc.status()
        time.sleep(0.02)
    raise AssertionError(f"homecoming never finished: {hc.status()}")


class _FakeClient:
    def __init__(self, exists=True, fail=None):
        self.exists, self.fail, self.seen = exists, fail, []

    def meta(self):
        return {"exists": self.exists}

    def pull(self, root, progress=None):
        if self.fail:
            raise RuntimeError(self.fail)
        for done in (0, 50, 100):
            progress("downloading", done, 100)
            self.seen.append(hc.status()["phase"])
        progress("unsealing")
        self.seen.append(hc.status()["phase"])
        progress("restoring")
        self.seen.append(hc.status()["phase"])
        return {"restored_files": 7}


def test_success_walks_the_phases_and_finishes(tmp_path):
    hc.reset()
    c = _FakeClient()
    assert hc.start(c, tmp_path)
    s = _wait()
    assert s["phase"] == "done" and s["restored_files"] == 7
    assert c.seen == ["downloading"] * 3 + ["unsealing", "restoring"]


def test_adopted_mind_does_not_start_pushing(tmp_path):
    hc.reset()
    assert ms.load_sync_state(tmp_path)["continuous"] is True  # the default
    hc.start(_FakeClient(), tmp_path)
    _wait()
    assert ms.load_sync_state(tmp_path)["continuous"] is False


def test_failure_becomes_a_readable_error(tmp_path):
    hc.reset()
    hc.start(_FakeClient(fail="HTTP 503 from the vault"), tmp_path)
    s = _wait()
    assert s["phase"] == "error"
    assert "503" in s["message"]


def test_empty_vault_is_skipped(tmp_path):
    hc.reset()
    hc.start(_FakeClient(exists=False), tmp_path)
    assert _wait()["phase"] == "skipped"


def test_eta_while_downloading():
    hc.reset()
    hc._progress("downloading", 0, 1000)
    with hc._LOCK:
        hc._STATE["download_started"] = time.time() - 10
    hc._progress("downloading", 250, 1000)
    s = hc.status()
    assert 20 < s["rate"] < 30
    assert 25 < s["eta"] < 35  # 750 bytes left at ~25 B/s


def test_streamed_download_reports_progress(monkeypatch):
    payload = b"AEDMIND2" + b"x" * (3 << 20)

    def handler(req):
        if req.url.path == "/v1/sessions":
            return httpx.Response(200, json={"device_token": "t"})
        if req.url.path == "/v1/sync/mind":
            return httpx.Response(200, content=payload,
                                  headers={"content-length": str(len(payload))})
        return httpx.Response(404)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client",
                        lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    c = ms.MindSyncClient(broker_url="https://broker.test", aedk="aedk_" + "a" * 32,
                          device_fingerprint="fp")
    calls = []
    got = c._download_sealed(lambda phase, done=0, total=0: calls.append((done, total)))
    assert got == payload
    assert calls[0] == (0, len(payload))
    assert calls[-1] == (len(payload), len(payload))
    assert len(calls) >= 3  # more than start and end: a real bar


def test_setup_page_waits_for_the_homecoming():
    html = (ROOT / "tower" / "templates" / "setup.html").read_text(encoding="utf-8")
    assert "/api/setup/homecoming" in html
    i_wait = html.find("await showHomecoming()")
    i_relaunch = html.find("fetch('/api/relaunch'")
    assert 0 < i_wait < i_relaunch, "the page must wait for the mind before relaunching"


def test_route_is_registered():
    src = _tower_source.read()
    assert '@app.route("/api/setup/homecoming"' in src
    assert "_msc.pull(_root)" not in src, "the download must not run inside /api/setup"
