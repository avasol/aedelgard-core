"""POLITE GET (harness/polite_get.py): the wake polls and the chat page's record
ask GitHub and Azure DevOps for changes only, and stop asking when told to wait."""
from __future__ import annotations

import asyncio
import io
import json
import urllib.error

import pytest

from harness import azure_wake as aw, github_wake as gw, polite_get as pg, pr_life

GH, AZ = "https://api.github.com/repos/octo/alpha/pulls/7", "https://dev.azure.com/org/proj/_apis/x"


class Host:
    """Answers in turn, each (code, headers, body); keeps the clock too."""
    def __init__(self, monkeypatch):
        self.answers, self.asked, self.now = [], [], 1_000_000.0
        monkeypatch.setattr(pg.urllib.request, "urlopen", self.open)
        monkeypatch.setattr(pg.time, "time", lambda: self.now)

    def open(self, req, timeout):
        self.asked.append((req.full_url, req.get_header("If-none-match")))
        code, headers, body = self.answers.pop(0) if self.answers else (200, {}, {})
        raw = json.dumps(body).encode()
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "no", headers, io.BytesIO(raw))
        resp = io.BytesIO(raw)
        resp.headers = headers
        return resp


@pytest.fixture
def host(monkeypatch):
    pg.forget()
    yield Host(monkeypatch)
    pg.forget()


def _waits(host, url, seconds):
    """Nothing is sent to that host before ``seconds`` have passed, then it is asked again."""
    sent = len(host.asked)
    host.now += seconds - 1
    with pytest.raises(pg.Paused):
        pg.get_json(url, {})
    assert len(host.asked) == sent
    host.now += 2
    pg.get_json(url, {})
    assert len(host.asked) == sent + 1


def test_not_modified_gives_back_the_answer_we_hold(host):
    host.answers = [(200, {"ETag": '"v1"'}, {"n": 1}), (304, {}, None)]
    assert pg.get_json(GH, {}) == pg.get_json(GH, {}) == {"n": 1}
    assert [tag for _, tag in host.asked] == [None, '"v1"']


@pytest.mark.parametrize("code", [403, 429])
def test_retry_after_is_kept_to_and_only_for_that_host(host, code):
    host.answers = [(code, {"Retry-After": "90"}, {})]
    with pytest.raises(urllib.error.HTTPError):
        pg.get_json(GH, {})
    pg.get_json(AZ, {})
    _waits(host, GH, 90)


def test_azures_retry_after_on_a_good_answer_counts_too(host):
    host.answers = [(200, {"Retry-After": "30"}, {"ok": 1})]
    assert pg.get_json(AZ, {}) == {"ok": 1}
    _waits(host, AZ, 30)


def test_no_requests_left_waits_for_the_reset(host):
    host.answers = [(200, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(host.now + 600))}, {})]
    pg.get_json(GH, {})
    _waits(host, GH, 600)


def test_a_refusal_without_a_time_waits_a_minute_then_two(host):
    limited = (403, {}, {"message": "You have exceeded a secondary rate limit."})
    host.answers = [limited, limited]
    for wait in (60, 120):
        with pytest.raises(urllib.error.HTTPError):
            pg.get_json(GH, {})
        assert pg._until[pg.GITHUB] - host.now == wait
        host.now += wait + 1
    pg.get_json(GH, {})
    assert pg._refused == {}


@pytest.mark.parametrize("code", [403, 404, 502])
def test_a_missing_permission_or_a_fault_is_not_a_request_to_wait(host, code):
    host.answers = [(code, {"X-RateLimit-Remaining": "4000"}, {"message": "Resource not accessible"})]
    with pytest.raises(urllib.error.HTTPError):
        pg.get_json(GH, {})
    assert not pg.paused(pg.GITHUB)


@pytest.mark.parametrize("mod,poll,name", [(gw, "poll_once", pg.GITHUB), (aw, "poll_and_offer", pg.AZURE)])
def test_the_wake_polls_ask_every_minute_and_rest_while_told_to_wait(host, monkeypatch, mod, poll, name):
    polls = []
    monkeypatch.setattr(mod, poll, lambda: polls.append(1) or ([], []))
    monkeypatch.setattr(mod, "ready", lambda: True)
    monkeypatch.setattr(mod, "mode", lambda: "poll")
    monkeypatch.setattr(mod, "offer", lambda *a: 0)

    async def nothing(*_a):
        return None
    monkeypatch.setattr(mod, "drain", nothing)
    monkeypatch.setattr(mod.asyncio, "sleep", nothing)
    five_minutes = int(300 / mod.DRAIN_SEC)
    asyncio.run(mod.loop(None, max_ticks=five_minutes))
    assert len(polls) == 5
    pg._until[name] = host.now + 60
    asyncio.run(mod.loop(None, max_ticks=five_minutes))
    assert len(polls) == 5


def test_both_hosts_requests_go_through_here(host, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic")
    monkeypatch.setenv("AZURE_DEVOPS_PAT", "synthetic")
    pg._until.update({pg.GITHUB: host.now + 9, pg.AZURE: host.now + 9})
    for get, url in ((gw._get, GH), (aw._get, AZ)):
        with pytest.raises(pg.Paused):
            get(url)
    assert host.asked == [] and pr_life.look.__defaults__[0] is gw._get
