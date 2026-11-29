"""Browser acceptance: text in a chat message can never become markup that runs.

The chat renderer (md() in tower/templates/chat.html) turns a reply's text into
HTML. Whatever a reply says, in real Chromium:
  - no element drawn from it carries an event-handler attribute;
  - hovering or clicking what it drew runs no script;
  - a link's href is the URL that was written and nothing more.

The first payload is the reported one: a URL followed at once by a code span.
The code span's placeholder is swallowed into the URL, then expanded inside
href="…" with its quotes intact.
"""
from __future__ import annotations

import pytest

from _fidelity import DRONE, LEVEL, MODEL, STATUS, TS
from _tower_page import open_page

PAYLOADS = {
    "url_then_code_span": 'See https://example.test/`" onmouseover="window.__pwn=1" x="` for more.',
    "code_span_url_with_quote": 'Open `https://example.test/"onmouseover="window.__pwn=1` now.',
    "markdown_link_url_then_code_span": '[x](https://example.test/`"onmouseover="window.__pwn=1"x="`)',
    "markdown_link_text":'[x" onmouseover="window.__pwn=1](https://example.test/)',
    "url_inside_quotes": 'He wrote "https://example.test/" and \'https://example.test/\' today.',
    "bare_quote_in_url":'https://example.test/?q="onmouseover="window.__pwn=1',
    # the renderer's own placeholder bytes, written by hand: must not break the message or index a link
    "raw_placeholders": 'before \x00L7\x00 and \x00C7\x00 after https://example.test/',
}


def _api(text):
    text = text + " renderer-marker"            # something to wait for, whatever the payload draws
    reply = {"role": "assistant", "origin": "mind", "text": text, "display_body": text, "ts": TS,
             "id": "j2", "turn": "t-1", "status": STATUS}
    return {
        "/api/history": {"history": [{"role": "user", "origin": "user", "text": "hello", "ts": TS, "id": "j1"}, reply]},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": {"brain_busy": False, "next_action": {"state": "ready", "owner": "user"}},
    }


@pytest.mark.parametrize("name", sorted(PAYLOADS))
def test_a_reply_cannot_plant_an_event_handler(name):
    def fn(page):
        page.wait_for_function("document.body.innerText.includes('renderer-marker')")
        handlers = page.evaluate(
            "[...document.querySelectorAll('*')].flatMap(e => [...e.attributes]"
            ".filter(a => /^on/i.test(a.name)).map(a => e.tagName + ' ' + a.name + '=' + a.value))"
            ".filter(s => s.includes('__pwn'))")
        for link in page.locator("a[href*='example.test']").all():
            link.hover()
        hrefs = page.evaluate("[...document.querySelectorAll(\"a[href*='example.test']\")].map(a => a.getAttribute('href'))")
        return handlers, page.evaluate("window.__pwn === 1"), hrefs

    (handlers, ran, hrefs), errors, _ = open_page(fn, api=_api(PAYLOADS[name]), viewport=(1280, 900))
    assert (handlers, ran) == ([], False), f"the reply planted a handler {handlers}; it ran on hover: {ran}"
    for href in hrefs:
        assert "<" not in href and '"' not in href and "'" not in href, f"markup or a quote leaked into an href: {href!r}"
