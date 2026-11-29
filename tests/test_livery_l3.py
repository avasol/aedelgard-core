"""Convoy 7, L3 — turn cards on a surface (docs/SPEC_convoy7.md L3.1–L3.4)."""
import asyncio
import base64
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 32
ON = {"AEDELGARD_LIVERY_DISCORD": "cards"}


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


def _ok_renderer(calls=None):
    def r(env, skin, page, pages):
        if calls is not None:
            calls.append((env["text"], page, pages))
        return PNG
    return r


# ── L3.1 the setting ────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,want", [
    ("cards", "cards"), (" CARDS ", "cards"), ("native", "native"),
    ("", "native"), ("yes", "native"), ("card", "native")])
def test_mode_reads_per_surface_setting(value, want):
    from harness import livery_deliver as ld
    assert ld.mode("discord", {"AEDELGARD_LIVERY_DISCORD": value}) == want


def test_mode_defaults_native_and_is_per_surface():
    from harness import livery_deliver as ld
    assert ld.mode("discord", {}) == "native"
    assert ld.mode("telegram", ON) == "native"
    assert ld.mode("my-chan", {"AEDELGARD_LIVERY_MY_CHAN": "cards"}) == "cards"


# ── L3.2 card_delivery ──────────────────────────────────────────────────────

def test_native_mode_returns_none_and_never_renders():
    from harness import livery_deliver as ld
    calls = []
    assert ld.card_delivery("Hello.", surface="discord", renderer=_ok_renderer(calls),
                            environ={}) is None
    assert calls == []


def test_cards_one_page():
    from harness import livery_deliver as ld
    calls = []
    out = ld.card_delivery("The release is live.\n\nAll green.", surface="discord",
                           renderer=_ok_renderer(calls), environ=ON)
    assert out is not None
    assert len(out["attachments"]) == 1
    att = out["attachments"][0]
    assert att["name"] == "card-1.png"
    assert base64.b64decode(att["data_b64"]) == PNG
    assert att["description"].startswith("[MIND · COMPLETE] ")
    assert "All green." in att["description"]
    assert out["text"] == "[MIND · COMPLETE] The release is live."
    assert calls == [("The release is live.\n\nAll green.", 1, 1)]


def test_cards_paged_alt_text_names_the_page():
    from harness import livery, livery_deliver as ld
    text = "\n\n".join(("Paragraph %d. " % i) + "word " * 120 for i in range(4))
    pages = livery.paginate(text)
    assert 1 < len(pages) <= 4
    calls = []
    out = ld.card_delivery(text, surface="discord", renderer=_ok_renderer(calls), environ=ON)
    n = len(pages)
    assert [a["name"] for a in out["attachments"]] == ["card-%d.png" % i for i in range(1, n + 1)]
    assert [c[1:] for c in calls] == [(i, n) for i in range(1, n + 1)]
    assert [c[0] for c in calls] == pages
    for i, a in enumerate(out["attachments"], 1):
        assert len(a["description"]) <= 1024
        assert ("(card %d of %d)" % (i, n)) in a["description"] or a["description"].endswith("…")


def test_description_capped_at_1024():
    from harness import livery_deliver as ld
    text = "x" * 880 + " end."
    out = ld.card_delivery(text, surface="discord", renderer=_ok_renderer(), environ=ON)
    for a in out["attachments"]:
        assert len(a["description"]) <= 1024


def test_preview_is_first_line_capped_at_200():
    from harness import livery_deliver as ld
    first = "word " * 100
    out = ld.card_delivery("\n\n" + first + "\nsecond line", surface="discord",
                           renderer=_ok_renderer(), environ=ON)
    assert out["text"].startswith("[MIND · COMPLETE] word word")
    assert len(out["text"]) <= 200
    assert out["text"].endswith("…")
    assert "second line" not in out["text"]


@pytest.mark.parametrize("text", ["", None, 5, "```py\nx = 1\n```"])
def test_ineligible_text_is_native(text):
    from harness import livery_deliver as ld
    assert ld.card_delivery(text, surface="discord", renderer=_ok_renderer(), environ=ON) is None


def test_too_many_pages_is_native():
    from harness import livery_deliver as ld
    text = "\n\n".join("para " * 170 for _ in range(6))
    assert ld.card_delivery(text, surface="discord", renderer=_ok_renderer(), environ=ON) is None


@pytest.mark.parametrize("bad", [lambda *a: None, lambda *a: b"",
                                 lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))])
def test_any_failed_render_is_native(bad):
    from harness import livery_deliver as ld
    assert ld.card_delivery("Hello.", surface="discord", renderer=bad, environ=ON) is None


def test_one_failed_page_fails_all():
    from harness import livery_deliver as ld
    text = "\n\n".join("para " * 170 for _ in range(3))

    def r(env, skin, page, pages):
        return None if page == 2 else PNG
    assert ld.card_delivery(text, surface="discord", renderer=r, environ=ON) is None


def test_attachment_cap_counts_existing():
    from harness import livery_deliver as ld
    assert ld.card_delivery("Hello.", surface="discord", existing=9,
                            renderer=_ok_renderer(), environ=ON) is not None
    assert ld.card_delivery("Hello.", surface="discord", existing=10,
                            renderer=_ok_renderer(), environ=ON) is None


def test_default_renderer_is_card_png(monkeypatch):
    from harness import livery_deliver as ld, livery_render
    seen = []
    monkeypatch.setattr(livery_render, "card_png",
                        lambda env, skin=None, page=1, pages=1, **kw: seen.append(page) or PNG)
    out = ld.card_delivery("Hello.", surface="discord", environ=ON)
    assert out is not None and seen == [1]


# ── L3.3 the channel host ───────────────────────────────────────────────────

def _host(sent, name="discord"):
    from harness.channel_host import ChannelHost
    h = ChannelHost.__new__(ChannelHost)
    h.name = name

    async def request(method, params):
        sent.append((method, params))
        return {"ok": True}
    h.request = request
    return h


def test_host_native_when_unset_is_byte_identical(monkeypatch):
    monkeypatch.delenv("AEDELGARD_LIVERY_DISCORD", raising=False)
    sent = []
    assert run(_host(sent)._send("c1", "plain words", reply_to="42"))
    assert sent == [("deliver", {"conv": "c1", "text": "plain words", "reply_to": "42"})]


def test_host_sends_cards_when_on(monkeypatch):
    from harness import livery_render
    monkeypatch.setenv("AEDELGARD_LIVERY_DISCORD", "cards")
    monkeypatch.setattr(livery_render, "card_png", lambda env, skin=None, page=1, pages=1, **kw: PNG)
    sent = []
    pre = [{"name": "a.txt", "data_b64": base64.b64encode(b"hi").decode()}]
    assert run(_host(sent)._send("c1", "Done.\n[[options: Release | Fix]]", attachments=pre,
                                 reply_to="7"))
    method, params = sent[0]
    assert params["text"] == "[MIND · COMPLETE] Done."
    assert params["attachments"][0] == pre[0]
    assert params["attachments"][1]["name"] == "card-1.png"
    assert params["reply_to"] == "7"
    assert [o if isinstance(o, str) else o.get("label") for o in params["options"]] == ["Release", "Fix"]
    assert "[[options:" not in params["attachments"][1]["description"]


def test_host_falls_back_on_render_failure(monkeypatch):
    from harness import livery_render
    monkeypatch.setenv("AEDELGARD_LIVERY_DISCORD", "cards")
    monkeypatch.setattr(livery_render, "card_png", lambda *a, **kw: None)
    sent = []
    run(_host(sent)._send("c1", "plain words"))
    assert sent == [("deliver", {"conv": "c1", "text": "plain words"})]


def test_host_without_a_name_stays_native(monkeypatch):
    from harness import livery_render
    monkeypatch.setenv("AEDELGARD_LIVERY_DISCORD", "cards")
    monkeypatch.setattr(livery_render, "card_png", lambda *a, **kw: PNG)
    sent = []
    run(_host(sent, name=None)._send("c1", "plain words"))
    assert sent == [("deliver", {"conv": "c1", "text": "plain words"})]


def test_host_renders_off_the_event_loop():
    src = (ROOT / "harness" / "channel_host.py").read_text(encoding="utf-8")
    assert "to_thread" in src and "card_delivery" in src


# ── L3.4 the extension ──────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def m():
    pytest.importorskip("discord")
    spec = importlib.util.spec_from_file_location("aedelgard_discord_main_l3", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _att(name, data, **kw):
    d = {"name": name, "data_b64": base64.b64encode(data).decode()}
    d.update(kw)
    return d


def test_files_default_shape_unchanged(m):
    files, notes = m.files_from_attachments([_att("a.png", b"x", description="d")], 100)
    assert files == [("a.png", b"x")] and notes == []


def test_files_with_descriptions(m):
    atts = [_att("a.png", b"x", description="  [MIND · COMPLETE] hi\x00\x07 "),
            _att("b.png", b"y"),
            _att("c.png", b"z", description=5),
            _att("d.png", b"w", description="q" * 2000)]
    files, _ = m.files_from_attachments(atts, 100, with_descriptions=True)
    assert files[0] == ("a.png", b"x", "[MIND · COMPLETE] hi")
    assert files[1] == ("b.png", b"y", None)
    assert files[2] == ("c.png", b"z", None)
    assert len(files[3][2]) == 1024


def test_deliver_passes_description_to_discord_file():
    src = SERVER.read_text(encoding="utf-8")
    assert "with_descriptions=True" in src
    assert "description=" in src[src.index("async def _deliver"):src.index("def ask_approval")]
