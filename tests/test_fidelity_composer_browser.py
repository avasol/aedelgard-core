"""Convoy 9 F3 — the input area looks like the mock (docs/SPEC_convoy9.md)."""
from _fidelity import box, px, rgba, run, style


# F3.1
def test_attach_outside_box_on_left():
    def fn(p):
        inside = p.evaluate("document.querySelector('.cwrap').contains("
                            "document.getElementById('attachBtn'))")
        return inside, box(p, "#attachBtn"), box(p, ".cwrap")
    (inside, a, w), _ = run(fn)
    assert inside is False
    assert a["x"] + a["width"] <= w["x"]
    assert abs((a["y"] + a["height"] / 2) - (w["y"] + w["height"] / 2)) <= 6


# F3.2
def test_box_is_larger_and_rounded():
    def fn(p):
        return box(p, ".cwrap"), style(p, ".cwrap", "border-top-width", "border-top-style",
                                        "border-top-left-radius"), style(p, "#input", "font-size")
    (w, (bw, bs, rad), (fs,)), _ = run(fn)
    assert w["height"] >= 52
    assert px(bw) >= 1 and bs != "none"
    assert px(rad) >= 10
    assert px(fs) >= 15


# F3.3
def test_tools_and_send_inside_right_send_last():
    def fn(p):
        inside = p.evaluate("""['toolsBtn','send'].map(id=>document.querySelector('.cwrap')
                                 .contains(document.getElementById(id)))""")
        return inside, box(p, "#input"), box(p, "#toolsBtn"), box(p, "#send")
    (inside, i, t, s), _ = run(fn)
    assert inside == [True, True]
    assert i["x"] < t["x"] < s["x"]
    assert t["x"] >= i["x"] + i["width"] - 2


# F3.4
def test_send_is_amber_with_arrow_when_text_typed():
    def fn(p):
        p.fill("#input", "hello")
        p.wait_for_timeout(150)
        bg = style(p, "#send", "background-color")[0]
        has_arrow = p.evaluate("""(()=>{const s=document.getElementById('send');
            return s.textContent.includes('➤') || !!s.querySelector('svg');})()""")
        return bg, has_arrow, p.is_enabled("#send")
    (bg, arrow, enabled), _ = run(fn)
    r, g, b, a = rgba(bg)
    assert enabled
    assert r >= 200 and 140 <= g <= 200 and b <= 140 and a > 0.5, bg
    assert arrow


def test_send_disabled_when_empty_but_still_amber():
    def fn(p):
        return p.is_enabled("#send"), style(p, "#send", "background-color")[0]
    (enabled, bg), _ = run(fn)
    r, g, b, a = rgba(bg)
    assert not enabled
    assert r >= 200 and 140 <= g <= 200 and b <= 140, bg


# F3.5
def test_hint_centred_and_worded():
    def fn(p):
        return p.inner_text(".hint"), style(p, ".hint", "text-align")[0]
    (t, align), _ = run(fn)
    assert "Enter to send" in t and "Shift+Enter for a new line" in t
    assert "Ctrl+K for commands" in t
    assert align == "center"
