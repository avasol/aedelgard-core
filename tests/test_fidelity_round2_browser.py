"""Convoy 9 F4 — the header, second pass against the mock (docs/SPEC_convoy9.md F4)."""
import re

from _fidelity import DRONE, box, run, style

LONG = dict(DRONE, selected={"id": "flash", "model": "org-name/Some-Very-Long-Model-Name-V4.1-Flash"})
TIDE = {"at_work": 1, "stalled": 0, "stall_s": 900, "deadline_s": 2700, "groups": [
    {"convoy": "c", "elapsed_s": 60, "started_at": "2026-10-26T13:00:00+00:00",
     "hold_ends_at": None, "summary": "Convoy c · 0 of 1 finished",
     "lanes": [{"id": "j1", "state": "running", "steps": 3, "max_steps": 10}]}]}


def _centre(b):
    return b["y"] + b["height"] / 2


# F4.1
def test_icons_lead_their_chips():
    # the signal bar drops the words "Brain" and "Drone": each chip leads with its icon
    def fn(p):
        return [(box(p, f"#{c} > svg.ae-ico"), box(p, f"#{lab}"), box(p, f"#{c}"), p.is_visible(f"#{f} .kf-label"))
                for f, c, lab in (("brainField", "brainPill", "brainLabel"), ("droneField", "dronePill", "droneLabel"))]
    rows, _ = run(fn)
    for ico, lab, chip, word_shown in rows:
        assert word_shown is False
        assert ico["x"] + ico["width"] <= lab["x"] + 1, (ico, lab)
        assert abs(_centre(ico) - _centre(chip)) <= 4, (ico, chip)


# F4.2
def test_brain_and_drone_keep_their_place_even_with_drones_at_work():
    # the engine block stacks them at the foot of the sidebar; the drone-progress chip
    # speaks from the bar and moves neither
    def fn(p):
        p.wait_for_timeout(600)
        return (box(p, "#brainPill"), box(p, "#dronePill"), p.is_visible("#tideChip"),
                p.evaluate("document.querySelector('.keybar').contains(document.getElementById('tideChip'))"))
    (b, d, tide_on, tide_in_bar), _ = run(fn, tide=TIDE)
    assert tide_on and tide_in_bar
    assert d["y"] >= b["y"] + b["height"], (b, d)
    assert abs(b["x"] - d["x"]) <= 2 and abs(b["width"] - d["width"]) <= 2, (b, d)


# F4.3
def test_long_drone_name_is_cut_on_the_right_not_the_left():
    def fn(p):
        return (box(p, "#dronePill"), box(p, "#droneLabel"), box(p, "#aeGear"),
                style(p, "#droneLabel", "text-overflow", "overflow-x"))
    (chip, lab, gear, (tov, ov)), _ = run(fn, drone=LONG)
    assert lab["x"] >= chip["x"] - 1, (lab, chip)
    assert chip["x"] + chip["width"] <= gear["x"], (chip, gear)
    assert tov == "ellipsis" and ov == "hidden"


# F4.4 — a flex chip drops whitespace-only text, so "Thinking" and the level render
# glued ("Thinkingauto") unless the level is spaced by margin or gap.
def test_thinking_word_and_level_are_visibly_apart():
    # in the cog's harness section: the word, then the levels, with air between
    def fn(p):
        p.click("#aeGear")
        p.wait_for_timeout(400)
        return p.evaluate("""() => {
            const word = document.querySelector('#aeHarnessThinking .ae-hlabel').getBoundingClientRect();
            const first = document.querySelector('#aeHarness .think-item').getBoundingClientRect();
            const on = document.querySelector('#aeHarness .think-item[aria-checked="true"]');
            return [on ? on.dataset.level : null, first.left - word.right];
        }""")
    (level, gap), _ = run(fn)
    assert level == "medium"
    assert gap >= 4, gap


# F4.5 — the tide chip, out of flow, must land on empty ground: it may not cover
# the Heading label/picker, the Thinking chip, or any row-1 chip.
def _overlap(a, b):
    return not (a["x"] + a["width"] <= b["x"] or b["x"] + b["width"] <= a["x"]
                or a["y"] + a["height"] <= b["y"] or b["y"] + b["height"] <= a["y"])


def test_tide_chip_covers_nothing_in_the_header():
    # Measured at two widths and with a long drone id: a position tuned to one
    # layout (a magic offset) must fail here. The chip's box is the union of its
    # own box and every descendant's (a hair bar may overflow the button).
    def fn(p):
        out = []
        for w in (1280, 1024):
            p.set_viewport_size({"width": w, "height": 900})
            p.wait_for_timeout(500)
            tide = p.evaluate("""() => {
                const els = [document.getElementById('tideChip'),
                             ...document.querySelectorAll('#tideChip *')];
                const rs = els.map(e => e.getBoundingClientRect()).filter(r => r.width && r.height);
                const x = Math.min(...rs.map(r => r.left)), y = Math.min(...rs.map(r => r.top));
                const r2 = Math.max(...rs.map(r => r.right)), b = Math.max(...rs.map(r => r.bottom));
                return {x, y, width: r2 - x, height: b - y};
            }""")
            others = {s: box(p, s) for s in
                      ("#brainPill", "#dronePill", "#aeGear", "#thinkToggle",
                       "#headingField .kf-label", "#hbPill", "#compassDial")
                      if p.query_selector(s) and p.is_visible(s)}
            out.append((w, tide, others))
        return out
    wide_brain = {"provider": "anthropic", "current": "claude-opus-5-5", "catalogue": {},
                  "models": [{"id": "claude-opus-5-5", "label": "Claude Opus 5.5",
                              "provider": "anthropic"}]}
    for model, drone in ((None, None), (wide_brain, LONG)):
        kw = {"model": model} if model else {}
        res, _ = run(fn, tide=TIDE, drone=drone, **kw)
        for w, tide, others in res:
            assert tide["width"] > 0, (w, tide)
            for sel, b in others.items():
                assert not _overlap(tide, b), (w, sel, tide, b)
