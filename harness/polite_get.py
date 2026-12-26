"""POLITE GET: how the body asks GitHub and Azure DevOps, without wearing them out.

Every request of the wake polls (github_wake, azure_wake) and of the chat page's
record (pr_life, azure_life) goes through ``get_json``. It does two things:

    asks for changes   the last ETag goes along; "not modified" gives back the
                       answer we hold, and GitHub does not count it against the
                       hourly limit. A host that sends no ETag is asked plainly.
    waits when told    Retry-After (Azure DevOps sends it on good answers too),
                       or no requests left until the stated reset, or a refusal
                       for asking too much with no time given (a minute, doubled
                       each time it happens again). Until then nothing is sent
                       to that host: ``get_json`` raises Paused at once.

A wait lasts an hour at most, in memory. Nothing is lost by it: the polls ask
for everything since the watch began and drop what they have already seen.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

log = logging.getLogger("aedelgard.polite_get")

GITHUB, AZURE = "api.github.com", "dev.azure.com"
FIRST_WAIT = 60.0
LONGEST_WAIT = 3600.0

_LOCK = threading.Lock()
_ETAGS: dict = {}         # url -> (etag, answer)
_until: dict = {}         # host -> time.time() when it may be asked again
_refused: dict = {}       # host -> refusals in a row that named no time


class Paused(Exception):
    """The host asked us to wait, so nothing was sent."""


def paused(host: str) -> bool:
    return time.time() < _until.get(host, 0.0)


def forget() -> None:
    """Drop every held answer and wait (tests)."""
    for held in (_ETAGS, _until, _refused):
        held.clear()


def _number(headers, name: str) -> float | None:
    try:
        return float(headers.get(name))
    except (TypeError, ValueError):
        return None


def _heed(host: str, headers, refused: bool) -> None:
    """Set the host's wait from what it answered; ``refused``: it was for asking too much."""
    now, wait = time.time(), _number(headers, "Retry-After")
    if wait is None and _number(headers, "X-RateLimit-Remaining") == 0:
        reset = _number(headers, "X-RateLimit-Reset")
        wait = reset - now if reset is not None else None
    with _LOCK:
        if wait is None and refused:
            wait = FIRST_WAIT * 2 ** min(_refused.get(host, 0), 6)
            _refused[host] = _refused.get(host, 0) + 1
        elif not refused:
            _refused.pop(host, None)
        if wait is None or wait <= 0:
            return
        wait = min(wait, LONGEST_WAIT)
        _until[host] = max(_until.get(host, 0.0), now + wait)
    log.warning(f"{host} asked us to slow down: waiting {wait:.0f} s")


def _too_much(e: urllib.error.HTTPError) -> bool:
    """A refusal for asking too much, not for lacking permission."""
    if e.code == 429 or (e.code == 403 and (e.headers.get("Retry-After") or e.headers.get("X-RateLimit-Remaining") == "0")):
        return True
    if e.code != 403:
        return False
    try:
        return b"rate limit" in e.read(4096).lower()
    except Exception:  # noqa: BLE001 - a body that cannot be read says nothing
        return False


def get_json(url: str, headers: dict):
    host = urlsplit(url).netloc
    if paused(host):
        raise Paused(f"{host} asked us to wait")
    etag, answer = _ETAGS.get(url, ("", None))
    if etag:
        headers = {**headers, "If-None-Match": etag}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as resp:
            answer = json.loads(resp.read().decode("utf-8"))
            _heed(host, resp.headers, refused=False)
            etag = resp.headers.get("ETag") or ""
        if etag:
            if len(_ETAGS) > 500:
                _ETAGS.clear()
            _ETAGS[url] = (etag, answer)
    except urllib.error.HTTPError as e:
        _heed(host, e.headers, refused=_too_much(e))
        if e.code != 304:
            raise
    return answer
