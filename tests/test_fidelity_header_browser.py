"""Convoy 9 F1 — the header looks like the mock (docs/SPEC_convoy9.md)."""
from _fidelity import MODEL, box, px, run, style


def _text(page, sel):
    return page.locator(sel).first.inner_text().strip()


# F1.1
def test_brain_chip_names_current_when_catalogue_empty():
    m = dict(MODEL, models=[])
    (txt, title), errors = run(lambda p: (_text(p, "#brainPill"), p.get_attribute("#brainPill", "title") or ""), model=m)
    assert errors == []
    assert "claude" in txt and "claude-x" in title   # the endpoint on the chip, the model in the hover
    assert "…" not in txt


def test_brain_chip_says_unknown_when_api_fails():
    def fn(p):
        return _text(p, "#brainPill"), p.get_attribute("#brainPill", "title") or ""
    (txt, title), _ = run(fn, model_status=500)
    assert "brain unknown" in txt
    assert "…" not in txt
    assert "could not be read" in title


def test_brain_chip_says_unknown_when_no_current():
    txt, _ = run(lambda p: _text(p, "#brainPill"), model={"models": [], "catalogue": {}})
    assert "brain unknown" in txt


def test_brain_chip_normal_label():
    (txt, title), _ = run(lambda p: (_text(p, "#brainPill"), p.get_attribute("#brainPill", "title") or ""))
    assert "claude" in txt and "Claude X" not in txt
    assert "Claude X" in title and "/model" in title


# F1.2
def test_chips_have_one_caret():
    def fn(p):
        return [p.locator(f"{s} span.chip-caret").count() for s in ("#brainPill", "#dronePill")]
    counts, _ = run(fn)
    assert counts == [1, 1]


def test_caret_right_of_label():
    def fn(p):
        return box(p, "#brainPill span.chip-caret"), box(p, "#brainPill")
    (c, chip), _ = run(fn)
    assert c["x"] > chip["x"] + chip["width"] / 2


# F1.3
def test_chips_equal_height_bordered_rounded():
    # the signal bar's chip family; Thinking is a setting and lives in the cog
    sels = ("#sigLead", "#brainPill", "#dronePill", "#aeGear")

    def fn(p):
        return [(box(p, s)["height"], style(p, s, "border-top-width", "border-top-style",
                                             "border-top-left-radius")) for s in sels]
    rows, _ = run(fn)
    hs = [h for h, _ in rows]
    assert max(hs) - min(hs) <= 2, hs
    for (h, (bw, bs, rad)), s in zip(rows, sels):
        assert h >= 34, s
        assert px(bw) >= 1 and bs != "none", s
        assert px(rad) >= 6, s


# F1.4
def test_gear_ends_the_bar_on_the_signal_row():
    # the signal bar: the cog is the last thing on the row, at the far right
    def fn(p):
        inside = p.evaluate("document.getElementById('brainTop').contains("
                            "document.getElementById('aeGear'))")
        return inside, box(p, "#aeGear"), box(p, "#sigLead"), box(p, "#sigVault"), p.evaluate("innerWidth")
    (inside, g, lead, vault, vw), _ = run(fn)
    assert inside is True
    assert g["x"] >= vault["x"] + vault["width"] and vw - (g["x"] + g["width"]) <= 20
    assert abs((g["y"] + g["height"] / 2) - (lead["y"] + lead["height"] / 2)) <= 6


def test_gear_is_square():
    g, _ = run(lambda p: box(p, "#aeGear"))
    assert abs(g["width"] - g["height"]) <= 2
    assert g["height"] >= 34


def test_gear_still_opens_menu():
    def fn(p):
        p.click("#aeGear")
        p.wait_for_timeout(250)
        return p.get_attribute("#aeMenu", "class") or "", p.get_attribute("#aeGear", "aria-expanded")
    (cls, exp), _ = run(fn)
    assert "show" in cls and exp == "true"


# F1.5
def test_thinking_reads_as_picker():
    def fn(p):
        return (_text(p, "#thinkToggle"), p.locator("#thinkToggle span.chip-caret").count(),
                p.locator(".keybar").inner_text(), p.locator("#thinkToggle > svg.ae-ico").count())
    (t, carets, bar, icons), _ = run(fn)
    # the chip leads with the shared hairline spark icon (was the ✨ emoji)
    assert icons == 1 and t.startswith("Thinking")
    assert "Thinking" in t and "medium" in t
    assert carets == 1
    assert "Show thinking" not in bar


def test_thinking_lives_in_the_cog():
    def fn(p):
        in_bar = p.is_visible("#thinkToggle")
        p.click("#aeGear")
        p.wait_for_timeout(250)
        return in_bar, p.evaluate("document.getElementById('aeMenu').contains(document.getElementById('thinkDrop'))"),             p.locator("#aeHarness .think-item").count(), box(p, "#aeHarness .think-item"), box(p, "#aeGear")
    (in_bar, in_menu, levels, item, gear), _ = run(fn)
    # a harness setting, not a signal: it left the bar for the cog's harness section
    assert in_bar is False and in_menu is True and levels >= 2
    assert item["y"] > gear["y"] + gear["height"] - 2


# F1.6 (restated for the signal bar)
def test_the_picker_grid_dissolved_into_one_row():
    # the two-row picker grid is gone: its children are items of the bar's single row
    def fn(p):
        return (style(p, "#brainTop", "display")[0],
                p.evaluate("getComputedStyle(document.querySelector('.keybar')).flexWrap"),
                [box(p, s) for s in ("#triadTabs", "#sigLead", "#headingField", "#aeGear")])
    (display, wrap, boxes), _ = run(fn)
    assert display == "contents" and wrap == "nowrap"
    centres = [b["y"] + b["height"] / 2 for b in boxes]
    assert max(centres) - min(centres) <= 3, centres
