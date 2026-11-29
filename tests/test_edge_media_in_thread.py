"""THE PICTURE REACHES THE THREAD — Edge media, end to end (I-040, I-041).

Field wound 2026-11-08. The operator was shown an architecture schematic and a
consent card, and said of the first: "Jag kan faktiskt inte se bilden." Both had
been made, registered, served with a matching sha256, and journaled. Neither
reached the screen.

THE WOUND, measured at source, is one class in two places — the right value in
the shape the destination does not read (buddy of scar S001):

  (1) `tower/edge.py` stream: the reply travels twice, `v` (raw) and `display_v`
      (`present(text, agent)`). The widget renders `display_v` whenever it is
      truthy and only falls back to `v`. The `[IMG]:<url>` line was appended to
      `v` ALONE, so the field the widget reads never carried it. The event's
      `done["media"]` array was correct and read by no one: the vendored widget
      has zero reads of `evt.media`.

  (2) `tower/edge.py` history: every assistant journal item carries `meta.media`
      — `/api/edge/history` ignores it and returns text alone, so the thread
      loses its pictures on the next reload and never recovers an older one.

THE WIDGET IS CORRECT AND MUST NOT BE TOUCHED. `tower/edge_widget/` is a
byte-verified copy of avasol/xeneon-edge-companion (`SOURCE` pins the commit);
it already renders `[IMG]:`/`[AUDIO]:` into `<img class="md-img">` and
`<audio class="md-audio">` (`renderMarkdown`). Editing it would break verbatim
parity and carry this body's fix into a public widget. The defect is entirely
the body's own `tower/edge.py`.

Instruments (S006 — a green assertion through an instrument that never ran the
real path is zero):
  * the Flask routes run for real (the app's own `test_client`), and media is
    registered through the product's own store (`harness.media.register_bytes`);
  * the widget half runs the REAL vendored `index.html` in REAL chromium, fed
    the REAL output of the REAL route — no hand-written fixture response.
"""
import json
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from harness import media
from harness.channels import ChannelHub

ROOT = Path(__file__).resolve().parents[1]
WIDGET = (ROOT / "tower" / "edge_widget" / "index.html").read_bytes()
TOK = "k" * 43
H = {"X-Edge-Token": TOK}

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
MP3 = b"ID3" + b"\x00" * 64
DOC = b"# a poem\n"


# ── the fixture (modelled on the protected edge suites) ──────────────────

@pytest.fixture()
def loop():
    import asyncio
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)


@pytest.fixture()
def edge(tmp_path, monkeypatch, loop):
    """A real Tower whose Edge channel has a real media store behind it.

    Returns (client, memory_dir, make_item) — `make_item` builds a journal row
    the way `harness/agent.py` writes one (assistant rows carry `meta.media`).
    """
    from harness import ui_approval
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setattr(ui_approval, "_closed", {})

    mem = tmp_path / "memory"
    mem.mkdir()

    from tower.app import create_tower
    agent = MagicMock(conversations={})
    agent.channels = ChannelHub()
    agent.last_usage = {}
    agent.last_media = {}
    agent.memory.memory_dir = str(mem)
    agent.journal.read_day = lambda day: list(agent._items)
    agent._items = []
    sched = MagicMock()
    sched._loop = loop
    app = create_tower(agent=agent, scheduler=sched)
    app.edge.saver = lambda tok: None
    app.edge.set_token(TOK)
    app.edge.media_dirs = [mem / "media"]
    app.edge.trace_dir = tmp_path / "trace"
    (mem / "media").mkdir(exist_ok=True)

    return app.test_client(), mem, agent


def _rows(*items):
    """Turn (role, text, media_ids) tuples into journal rows."""
    out = []
    for i, it in enumerate(items):
        role, text = it[0], it[1]
        ids = it[2] if len(it) > 2 else []
        row = {"ts": f"{i:04d}", "channel": "tower", "role": role, "content": text}
        if ids:
            row["meta"] = {"media": list(ids)}
        out.append(row)
    return out


# ── (2) HISTORY: the thread keeps its pictures ───────────────────────────

def test_history_display_text_carries_the_image_marker(edge):
    """I-041: a reply whose journal row has media returns a marker to render."""
    c, mem, agent = edge
    r = media.register_bytes(mem, PNG, "image", "image/png", "a.png")
    agent._items = _rows(("user", "rita mig en bild"),
                         ("assistant", "Har.", [r["id"]]))
    msgs = c.get("/api/edge/history", headers=H).get_json()["messages"]
    gal = msgs[-1]
    assert "[IMG]:http://localhost/api/edge/file/" in gal["display_text"]
    # display_text = present(reply), so the status strip precedes the reply;
    # the contract is that the REPLY precedes its markers (sibling of the
    # unresolvable-id test below, which already pins the other end).
    assert gal["display_text"].index("Har.") < gal["display_text"].index("[IMG]:")


def test_history_marker_url_is_signed_and_carries_no_token(edge):
    """The same signed-link discipline the stream uses — token never on the wire."""
    c, mem, agent = edge
    r = media.register_bytes(mem, PNG, "image", "image/png", "a.png")
    agent._items = _rows(("assistant", "se", [r["id"]]))
    j = c.get("/api/edge/history", headers=H).get_json()
    body = json.dumps(j)
    assert TOK not in body
    url = j["messages"][-1]["display_text"].split("[IMG]:")[1].strip()
    assert url.startswith("http://localhost/api/edge/file/")
    got = c.get(url.replace("http://localhost", ""))
    assert got.status_code == 200 and got.data == PNG


def test_history_surfaces_audio_with_its_own_marker(edge):
    c, mem, agent = edge
    r = media.register_bytes(mem, MP3, "audio", "audio/mpeg", "c.mp3")
    agent._items = _rows(("assistant", "listen", [r["id"]]))
    gal = c.get("/api/edge/history", headers=H).get_json()["messages"][-1]
    assert "[AUDIO]:http://localhost/api/edge/file/" in gal["display_text"]
    assert "[IMG]:" not in gal["display_text"]


def test_history_keeps_markers_in_journal_order(edge):
    c, mem, agent = edge
    a = media.register_bytes(mem, PNG, "image", "image/png", "a.png")
    b = media.register_bytes(mem, MP3, "audio", "audio/mpeg", "b.mp3")
    agent._items = _rows(("assistant", "both", [a["id"], b["id"]]))
    txt = c.get("/api/edge/history", headers=H).get_json()["messages"][-1]["display_text"]
    assert txt.index("[IMG]:") < txt.index("[AUDIO]:")


def test_history_skips_an_unresolvable_id_without_failing(edge):
    """S5: a media id the store no longer knows must not blank the reply."""
    c, mem, agent = edge
    ghost = "0" * 64
    agent._items = _rows(("assistant", "survives", [ghost]))
    msgs = c.get("/api/edge/history", headers=H).get_json()["messages"]
    assert len(msgs) == 1
    # display_text carries `present()`'s status header, so it ENDS with the
    # reply rather than equalling it (my first draft asserted equality — a
    # wrong instrument that would fail on correct code too).
    assert msgs[0]["display_text"].endswith("survives")
    assert "[IMG]:" not in msgs[0]["display_text"]


def test_history_does_not_render_a_document_inline(edge):
    """S6: documents have no inline widget element — no marker, no broken img."""
    c, mem, agent = edge
    r = media.register_bytes(mem, DOC, "document", "text/markdown", "poem.md")
    agent._items = _rows(("assistant", "wrote it", [r["id"]]))
    txt = c.get("/api/edge/history", headers=H).get_json()["messages"][-1]["display_text"]
    assert "[IMG]:" not in txt and "[AUDIO]:" not in txt


def test_history_leaves_the_raw_text_alone(edge):
    """S7: the marker rides display_text; `text` stays the journal's own words."""
    c, mem, agent = edge
    r = media.register_bytes(mem, PNG, "image", "image/png", "a.png")
    agent._items = _rows(("assistant", "Har.", [r["id"]]))
    gal = c.get("/api/edge/history", headers=H).get_json()["messages"][-1]
    assert gal["text"] == "Har."
    assert "[" not in gal["text"]
    assert set(gal) >= {"role", "text", "display_text", "time"}


def test_history_without_media_is_byte_identical_to_today(edge):
    """A turn that made nothing carries no marker and no empty line."""
    from harness.response_status import present
    c, mem, agent = edge
    agent._items = _rows(("assistant", "just words"))
    gal = c.get("/api/edge/history", headers=H).get_json()["messages"][-1]
    assert gal["display_text"] == present("just words", agent)


# ── (1) STREAM: the marker is in the field the widget reads ──────────────

def _stream(c, agent, reply="here it is", media_records=()):
    """Drive the real /api/edge/stream once and return its done event."""
    async def respond(content, channel_id=None, progress=None, turn_id=None, **kw):
        agent.last_media[channel_id] = list(media_records)
        return reply
    agent.respond = respond
    resp = c.post("/api/edge/stream", headers=H, json={"message": "draw"})
    events = [json.loads(l[6:]) for l in resp.get_data(as_text=True).splitlines()
              if l.startswith("data: ")]
    done = events[-1]
    assert done["t"] == "done"
    return done


def test_done_display_v_carries_the_image_marker(edge):
    """I-040: the widget renders display_v. The marker must be THERE."""
    c, mem, agent = edge
    r = media.register_bytes(mem, PNG, "image", "image/png", "a.png")
    done = _stream(c, agent, media_records=[media.get(mem, r["id"])])
    assert "[IMG]:http://localhost/api/edge/file/" in done["display_v"]


def test_done_v_still_carries_the_marker(edge):
    """S2: the raw field is not stripped to compensate — both fields agree."""
    c, mem, agent = edge
    r = media.register_bytes(mem, PNG, "image", "image/png", "a.png")
    done = _stream(c, agent, media_records=[media.get(mem, r["id"])])
    assert "[IMG]:http://localhost/api/edge/file/" in done["v"]


def test_both_done_fields_carry_the_same_marker(edge):
    """S3: identical signed url, identical order; only the header differs."""
    c, mem, agent = edge
    r = media.register_bytes(mem, PNG, "image", "image/png", "a.png")
    done = _stream(c, agent, media_records=[media.get(mem, r["id"])])
    raw = done["v"].split("[IMG]:")[1].strip()
    disp = done["display_v"].split("[IMG]:")[1].strip()
    assert raw == disp
    assert done["v"].startswith("here it is")
    assert TOK not in json.dumps(done)
    # S3 means the SAME lines, not merely the same last line: one image must
    # produce exactly one marker in each field. A second, accidental append to
    # display_v satisfies everything above and still renders the image twice.
    assert done["v"].count("[IMG]:") == 1
    assert done["display_v"].count("[IMG]:") == 1


def test_done_carries_audio_into_both_fields(edge):
    c, mem, agent = edge
    r = media.register_bytes(mem, MP3, "audio", "audio/mpeg", "c.mp3")
    done = _stream(c, agent, media_records=[media.get(mem, r["id"])])
    assert "[AUDIO]:http://localhost/api/edge/file/" in done["v"]
    assert "[AUDIO]:http://localhost/api/edge/file/" in done["display_v"]


def test_done_without_media_is_unchanged(edge):
    c, mem, agent = edge
    done = _stream(c, agent, media_records=[])
    assert "media" not in done or not done.get("media")
    assert done["v"] == "here it is"
    # Same instrument lesson: display_v is present(reply), so it ends with the
    # reply. Equality would be a wrong instrument, not a stricter one.
    assert done["display_v"].endswith(done["v"])


# ── the whole chain: real route output, real widget, real chromium ───────

def test_the_real_widget_shows_the_picture_the_real_route_returns(edge):
    """S006: neither half alone would have caught this.

    The route's own output drives the vendored widget in chromium. A fix that
    put the marker in the wrong field passes every string test above and still
    renders nothing here — this is the assertion that matches the operator's
    eyes.
    """
    pw = pytest.importorskip("playwright.sync_api")
    c, mem, agent = edge
    r = media.register_bytes(mem, PNG, "image", "image/png", "a.png")
    agent._items = _rows(("user", "rita mig en bild"),
                         ("assistant", "Har.", [r["id"]]))
    payload = c.get("/api/edge/history", headers=H).get_json()

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            def route(rt):
                path = rt.request.url.split("http://body.test")[-1].split("?")[0]
                if path in ("/", "/index.html"):
                    return rt.fulfill(content_type="text/html", body=WIDGET)
                if path == "/api/edge/history":
                    return rt.fulfill(content_type="application/json",
                                      body=json.dumps(payload))
                if path.startswith("/api/edge/file/"):
                    return rt.fulfill(content_type="image/png", body=PNG)
                if path == "/api/edge/poll":
                    return rt.fulfill(status=204, body="")
                return rt.fulfill(content_type="application/json", body="{}")

            page.route("**/*", route)
            page.add_init_script(
                "window.towerUrl='http://body.test';window.edgeToken='%s';" % TOK)
            page.goto("http://body.test/")
            page.wait_for_timeout(2500)
            seen = page.evaluate(
                "() => Array.from(document.querySelectorAll('img.md-img'))"
                ".map(i => i.getAttribute('src'))")
            text = page.inner_text("body")
        finally:
            browser.close()

    assert not errors, errors
    assert seen, (
        "the widget rendered no picture. The marker did not reach the field it "
        "reads (display_v), so the reply came back as bare words.")
    assert "api/edge/file/" in seen[0]
    assert "[IMG]:" not in text, "a raw marker leaked into the visible reply"
