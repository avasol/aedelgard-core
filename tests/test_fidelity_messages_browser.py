"""Convoy 9 F2 — messages are cards with roles; the strip is a bordered row
(docs/SPEC_convoy9.md)."""
from _fidelity import px, rgba, run

CARDS_JS = """(()=>{
  const th=document.getElementById('thread'), tw=th.getBoundingClientRect().width;
  return Array.from(th.querySelectorAll('.msg.user,.msg.assistant,.msg.system')).map(m=>{
    const c=getComputedStyle(m), r=m.getBoundingClientRect();
    const b=m.querySelectorAll('.role-badge'), bd=b[0];
    const bc=bd?getComputedStyle(bd):null, br=bd?bd.getBoundingClientRect():null;
    const t=m.querySelector('time.msg-ts'), tr=t?t.getBoundingClientRect():null;
    return {cls:m.className, tw:tw, w:r.width, top:r.top, bottom:r.bottom, left:r.left, right:r.right,
      borders:['top','right','bottom','left'].map(s=>[c.getPropertyValue('border-'+s+'-width'),
              c.getPropertyValue('border-'+s+'-style'), c.getPropertyValue('border-'+s+'-color')]),
      radius:c.borderTopLeftRadius, pl:c.paddingLeft, pr:c.paddingRight,
      nbadge:b.length, btext:bd?bd.textContent.trim():null, bsvg:bd?!!bd.querySelector('svg'):false,
      bcolor:bc?bc.color:null, bbg:bc?bc.backgroundColor:null, bradius:bc?bc.borderTopLeftRadius:null,
      bleft:br?br.left:null, btop:br?br.top:null,
      tsright:tr?tr.right:null, tstop:tr?tr.top:null,
      sw:m.scrollWidth, cw:m.clientWidth};});})()"""


def _cards():
    cards, errors = run(lambda p: p.evaluate(CARDS_JS))
    assert errors == []
    assert len(cards) >= 4, cards
    return cards


def _kind(c):
    for k in ("user", "system", "assistant"):
        if k in c["cls"].split():
            return k


# F2.1
def test_every_message_is_a_bordered_rounded_card():
    for c in _cards():
        for w, s, col in c["borders"]:
            assert px(w) >= 1 and s != "none", c["cls"]
            assert rgba(col)[3] > 0, c["cls"]
        assert px(c["radius"]) >= 8, c["cls"]
        assert px(c["pl"]) >= 12 and px(c["pr"]) >= 12, c["cls"]
        assert c["w"] >= 0.85 * c["tw"], c["cls"]


def test_cards_have_breathing_room():
    cards = sorted(_cards(), key=lambda c: c["top"])
    for a, b in zip(cards, cards[1:]):
        assert b["top"] - a["bottom"] >= 8, (a["cls"], b["cls"])


# F2.2
def test_role_badges():
    cards = _cards()
    seen = {}
    for c in cards:
        assert c["nbadge"] == 1, c["cls"]
        k = _kind(c)
        if k == "user":
            assert c["btext"] == "You"
            assert rgba(c["bbg"])[3] > 0
            assert px(c["bradius"]) >= 4
        elif k == "assistant":
            assert c["bsvg"] is True
        elif k == "system":
            assert c["btext"] == "System"
        seen[k] = (c["bcolor"], c["bbg"])
    assert set(seen) == {"user", "assistant", "system"}, seen
    vals = list(seen.values())
    assert len(set(vals)) == 3, seen


def test_badge_at_top_left():
    for c in _cards():
        assert c["bleft"] - c["left"] <= 40, c["cls"]
        assert c["btop"] - c["top"] <= 24, c["cls"]


# F2.3
def test_timestamp_top_right():
    for c in _cards():
        if c["tsright"] is None:
            continue
        assert c["right"] - c["tsright"] <= 64, c["cls"]
        assert c["tstop"] - c["top"] <= 24, c["cls"]


# F2.4
STRIP_JS = """(()=>{const s=document.querySelector('.turn-strip'); if(!s) return null;
  const c=getComputedStyle(s), r=s.getBoundingClientRect();
  const chip=s.querySelector('.ts-chip'), cc=chip?getComputedStyle(chip):null;
  const b=s.querySelector('button.ts-details').getBoundingClientRect();
  return {bw:c.borderTopWidth, bs:c.borderTopStyle, rad:c.borderTopLeftRadius, pad:c.paddingLeft,
    right:r.right, bright:b.right,
    chip: chip ? {bw:cc.borderTopWidth, bs:cc.borderTopStyle, rad:cc.borderTopLeftRadius,
      caret: !!chip.querySelector('span.chip-caret'),
      seg: chip.querySelector('.ts-seg') ? chip.querySelector('.ts-seg').textContent.trim() : null,
      first: chip === s.firstElementChild} : null};})()"""


def test_strip_is_bordered_row_with_actions_chip():
    s, errors = run(lambda p: p.evaluate(STRIP_JS))
    assert errors == []
    assert s is not None
    assert px(s["bw"]) >= 1 and s["bs"] != "none"
    assert px(s["rad"]) >= 6 and px(s["pad"]) >= 6
    ch = s["chip"]
    assert ch and ch["first"] and ch["caret"]
    assert ch["seg"] == "🛠 3 actions"
    assert px(ch["bw"]) >= 1 and ch["bs"] != "none" and px(ch["rad"]) >= 6
    assert s["right"] - s["bright"] <= 16


# F2.5
def test_long_token_wraps_inside_card():
    for c in _cards():
        assert c["sw"] <= c["cw"] + 1, c["cls"]
