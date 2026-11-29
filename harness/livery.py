"""THE LIVERY — L1 pure turn-card builder (docs/SPEC_livery.md).

A surface-neutral turn *envelope* plus a self-contained HTML renderer in the
canon look (docs/livery/canon_card.html). Pure: no I/O, no browser, no network.
All envelope text is HTML-escaped before a minimal inline markdown is applied.
"""
from __future__ import annotations

import html
import re

# ── the fixed vocabulary ─────────────────────────────────────────────────────
ORIGINS = ("mind", "system", "user", "tool")
STATUSES = ("complete", "pending", "review_pending", "failed", "interrupted")
MOVES = (None, "yours", "mine")

# Honesty floor: these strings are drawn by the renderer and are never
# overridable by a skin (any skin "labels" key is ignored on purpose).
ORIGIN_LABELS = {"mind": "MIND", "system": "SYSTEM", "user": "YOU", "tool": "TOOL"}
STATUS_LABELS = {
    "complete": "COMPLETE",
    "pending": "PENDING",
    "review_pending": "REVIEW PENDING",
    "failed": "FAILED",
    "interrupted": "INTERRUPTED",
}
STATUS_ICONS = {
    "complete": "✓",
    "pending": "⏳",
    "review_pending": "⏳",
    "failed": "✕",
    "interrupted": "⏸",
}

NOT_WRITTEN_BY_THE_MIND = "not written by the mind"

# ── palette ──────────────────────────────────────────────────────────────────
PALETTE_KEYS = ("bg", "panel", "pri", "text", "text-dim", "ok")

DEFAULT_PALETTE = {
    "bg": "#1e1f22",
    "panel": "#191512",
    "pri": "#e8b878",
    "text": "#efe6da",
    "text-dim": "#9b8b78",
    "ok": "#9ccf9a",
}

_HEX_RE = r"\#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3}(?:[0-9a-fA-F]{2})?)?"
_NUM = r"\d+(?:\.\d+)?"
_RGB_RE = r"rgba?\(\s*" + _NUM + r"(?:\s*,\s*" + _NUM + r"){2,3}\s*\)"
_SAFE_COLOUR_RE = re.compile(r"^(?:%s|%s)$" % (_HEX_RE, _RGB_RE))


def _is_safe_colour(value) -> bool:
    return isinstance(value, str) and bool(_SAFE_COLOUR_RE.match(value.strip()))


# ── WCAG 2.x contrast (guarded text colours) ─────────────────────────────────
_HEX_PARSE_RE = re.compile(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RGB_PARSE_RE = re.compile(
    r"rgba?\(\s*(" + _NUM + r")\s*,\s*(" + _NUM + r")\s*,\s*(" + _NUM + r")"
    r"(?:\s*,\s*" + _NUM + r")?\s*\)$")


def _parse_colour(value):
    """Return (r, g, b) ints 0..255 for #rgb/#rrggbb/#rrggbbaa or rgb()/rgba().

    Alpha is ignored. Unknown strings (or non-strings) return None.
    """
    if not isinstance(value, str):
        return None
    s = value.strip()
    m = _HEX_PARSE_RE.match(s)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = _RGB_PARSE_RE.match(s)
    if m:
        return tuple(max(0, min(255, int(float(m.group(i))))) for i in (1, 2, 3))
    return None


def _channel_lin(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(rgb):
    r, g, b = (_channel_lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(rgb_a, rgb_b):
    la, lb = sorted((_luminance(rgb_a), _luminance(rgb_b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _mix(rgb, target, t):
    return tuple(int(round(c * (1.0 - t) + target[i] * t)) for i, c in enumerate(rgb))


def _guard_colour(value, panel_rgb):
    """Ensure value meets WCAG AA (>= 4.5) against panel_rgb.

    A passing colour is returned exactly as written; a failing one is mixed
    toward white (dark panel) or black (light panel) in 0.05 steps and returned
    as a lowercase '#rrggbb'.
    """
    rgb = _parse_colour(value)
    if rgb is None or panel_rgb is None:
        return value
    if _contrast_ratio(rgb, panel_rgb) >= 4.5:
        return value
    target = (255, 255, 255) if _luminance(panel_rgb) < 0.5 else (0, 0, 0)
    for step in range(1, 21):
        candidate = _mix(rgb, target, step * 0.05)
        if _contrast_ratio(candidate, panel_rgb) >= 4.5:
            return "#%02x%02x%02x" % candidate
    # The extreme mix is just white or black; fall back to whichever of the two
    # contrasts more strongly against the panel.
    white, black = (255, 255, 255), (0, 0, 0)
    best = white if _contrast_ratio(white, panel_rgb) >= _contrast_ratio(black, panel_rgb) else black
    return "#%02x%02x%02x" % best


def palette(skin) -> dict:
    """Read the widget skin palette, replacing any unsafe value with the default."""
    out = dict(DEFAULT_PALETTE)
    pal = None
    if isinstance(skin, dict):
        pal = skin.get("palette")
    if isinstance(pal, dict):
        for key in PALETTE_KEYS:
            value = pal.get(key)
            if _is_safe_colour(value):
                out[key] = value.strip()
    # WCAG AA guard for the readable text colours, against the resolved panel.
    panel_rgb = _parse_colour(out["panel"])
    if panel_rgb is not None:
        for key in ("text", "text-dim"):
            out[key] = _guard_colour(out[key], panel_rgb)
    return out


# ── envelope ─────────────────────────────────────────────────────────────────
def envelope(text, origin, status, *, move=None, move_text="", actions=None,
             brain=None, ctx=None, ts=None, title=None, subtitle=None) -> dict:
    """Validate and build a surface-neutral turn envelope."""
    if origin not in ORIGINS:
        raise ValueError("unknown origin: %r" % (origin,))
    if status not in STATUSES:
        raise ValueError("unknown status: %r" % (status,))
    if move not in MOVES:
        raise ValueError("unknown move: %r" % (move,))
    return {
        "text": "" if text is None else str(text),
        "origin": origin,
        "status": status,
        "move": move,
        "move_text": "" if move_text is None else str(move_text),
        "actions": actions,
        "brain": brain,
        "ctx": ctx,
        "ts": ts,
        "title": title,
        "subtitle": subtitle,
    }


# ── pagination ───────────────────────────────────────────────────────────────
def _split_long(s, max_chars):
    """Split one over-long string into chunks, each no longer than max_chars."""
    if len(s) <= max_chars:
        return [s]
    sentences = re.split(r"(?<=[.!?])\s+", s)
    if len(sentences) > 1:
        return _pack(sentences, max_chars, " ")
    words = s.split(" ")
    if len(words) > 1:
        return _pack(words, max_chars, " ")
    return [s[i:i + max_chars] for i in range(0, len(s), max_chars)]


def _pack(units, max_chars, joiner):
    pages = []
    cur = ""
    for unit in units:
        if len(unit) > max_chars:
            if cur:
                pages.append(cur)
                cur = ""
            pages.extend(_split_long(unit, max_chars))
            continue
        if not cur:
            cur = unit
        elif len(cur) + len(joiner) + len(unit) <= max_chars:
            cur += joiner + unit
        else:
            pages.append(cur)
            cur = unit
    if cur:
        pages.append(cur)
    return pages


def paginate(text, max_chars=900):
    """Split text at paragraph boundaries, then sentence/space boundaries.

    Never returns an empty page; joining the pages with "\\n\\n" loses no
    non-whitespace character.
    """
    text = "" if text is None else str(text)
    paras = [p for p in re.split(r"\n[ \t]*\n", text) if p.strip()]
    pages = []
    cur = ""
    for para in paras:
        for chunk in _split_long(para, max_chars):
            if not cur:
                cur = chunk
            elif len(cur) + 2 + len(chunk) <= max_chars:
                cur = cur + "\n\n" + chunk
            else:
                pages.append(cur)
                cur = chunk
    if cur:
        pages.append(cur)
    return pages


def card_eligible(text, max_pages=4) -> bool:
    """Whether a card may be drawn (no fenced code, not too many pages)."""
    text = "" if text is None else str(text)
    if "```" in text:
        return False
    return len(paginate(text)) <= max_pages


# ── markdown + escaping ──────────────────────────────────────────────────────
def _escape(text) -> str:
    return html.escape("" if text is None else str(text), quote=True)


def _markdown(text) -> str:
    """HTML-escape first, then apply the minimal inline markdown."""
    s = _escape(text)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s, flags=re.S)
    s = re.sub(r"`([^`]+?)`", r"<code>\1</code>", s, flags=re.S)
    s = s.replace("\n", "<br>")
    return s


# ── the canon look ───────────────────────────────────────────────────────────
_DOC = """<!doctype html>
<html><head><meta charset="utf-8"><style>
:root{{--bg:{bg};--panel:{panel};--pri:{pri};--text:{text};--dim:{text_dim};--ok:{ok};
--sys:#9fb4c8;--sys-line:#40566b;}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);font-family:"DejaVu Sans","Segoe UI",system-ui,sans-serif;padding:24px;color:var(--text)}}
.card{{background:linear-gradient(180deg,var(--panel),var(--bg));border:1px solid {line};border-radius:16px;
padding:20px 24px 14px;margin:0 auto 22px;max-width:760px;color:var(--text);box-shadow:0 6px 24px rgba(0,0,0,.45)}}
.hd{{display:flex;align-items:center;gap:12px;border-bottom:1px solid {line2};padding-bottom:12px}}
.mark{{width:34px;height:34px;border-radius:50%;background:var(--panel);display:flex;align-items:center;justify-content:center;
border:1px solid {line};font-size:15px}}
.name{{font-family:"DejaVu Serif",Georgia,serif;font-size:19px;color:var(--pri);letter-spacing:.5px}}
.sub{{font-size:11.5px;color:var(--dim);margin-top:2px}}
.chips{{margin-left:auto;display:flex;gap:6px}}
.chip{{font-size:11px;padding:4px 9px;border-radius:999px;border:1px solid;font-weight:bold;letter-spacing:.4px;white-space:nowrap}}
.o-mind{{color:var(--pri);border-color:var(--pri);background:rgba(0,0,0,.18)}}
.o-sys{{color:var(--sys);border-color:var(--sys-line);background:rgba(0,0,0,.18)}}
.o-you{{color:var(--ok);border-color:var(--ok);background:rgba(0,0,0,.18)}}
.o-tool{{color:var(--dim);border-color:var(--dim);background:rgba(0,0,0,.18)}}
.ok{{color:var(--ok);border-color:var(--ok);background:rgba(0,0,0,.18)}}
.wait{{color:var(--pri);border-color:var(--pri);background:rgba(0,0,0,.18)}}
.bad{{color:#d98a8a;border-color:#8a5050;background:rgba(0,0,0,.18)}}
.bd{{font-size:15px;line-height:1.55;padding:14px 0 6px}}
.bd b{{color:var(--pri)}}
.bd code{{font-family:"DejaVu Sans Mono","Courier New",monospace;font-size:13px;background:rgba(0,0,0,.25);padding:1px 6px;border-radius:5px;color:var(--pri)}}
.move{{margin:10px 0 4px;padding:10px 14px;border-left:3px solid var(--pri);background:rgba(0,0,0,.15);border-radius:0 8px 8px 0;font-size:14px}}
.move.mine{{border-color:var(--sys);}}
.ft{{display:flex;gap:14px;font-size:11.5px;color:var(--dim);border-top:1px solid {line2};padding-top:10px;margin-top:10px}}
.ft .t{{margin-left:auto}}
.card.sys{{background:linear-gradient(180deg,#141820,#0f1218);border-color:var(--sys-line)}}
.card.sys .name{{color:var(--sys)}}
</style></head><body>
<div class="card{card_extra}">
 <div class="hd"><div class="mark"{mark_style}>{mark}</div>
  <div><div class="name">{title}</div><div class="sub">{subtitle}</div></div>
  <div class="chips">{chips}</div></div>
 <div class="bd">{body}</div>
{move_line}{footer}
</div>
</body></html>
"""


def _chip(text, cls) -> str:
    return '<span class="chip %s">%s</span>' % (cls, _escape(text))


def _status_chip(status) -> str:
    label = STATUS_LABELS[status]
    icon = STATUS_ICONS.get(status, "")
    cls = "ok" if status == "complete" else ("bad" if status in ("failed", "interrupted") else "wait")
    text = ("%s %s" % (icon, label)) if icon else label
    return _chip(text, cls)


def _default_title(origin) -> str:
    return {"mind": "Mind", "system": "Worker notice",
            "user": "You", "tool": "Tool"}.get(origin, "Mind")


def _default_subtitle(env) -> str:
    origin = env["origin"]
    if origin == "system":
        return "automatic · " + NOT_WRITTEN_BY_THE_MIND
    return {"mind": "reply", "user": "you", "tool": "tool"}.get(origin, "")


def _format_ctx(ctx) -> str:
    if isinstance(ctx, (list, tuple)) and len(ctx) == 2:
        used, window = ctx
        if not window:
            return "ctx {:,} / {:,}".format(used, window)
        return "ctx {:,} / {:,} · {:.1f}%".format(used, window, used / window * 100)
    if isinstance(ctx, float) and 0.0 <= ctx <= 1.0:
        return "ctx {:.1f}%".format(ctx * 100)
    return "ctx %s" % (ctx,)


def render_html(env, skin=None, page=1, pages=1) -> str:
    """Render the turn envelope as a self-contained HTML document."""
    pal = palette(skin)
    origin = env["origin"]
    status = env["status"]
    is_sys = origin == "system"

    title = env.get("title") or _default_title(origin)
    subtitle = env.get("subtitle") or _default_subtitle(env)

    chips = _chip(ORIGIN_LABELS[origin], "o-sys" if is_sys else "o-" + origin)
    chips += _status_chip(status)

    body = _markdown(env.get("text", ""))

    move_line = ""
    move = env.get("move")
    if move == "yours":
        move_line = '<div class="move">👉 <b>Your move:</b> %s</div>\n' % _markdown(env.get("move_text", ""))
    elif move == "mine":
        cls = "move mine"
        tail = _markdown(env.get("move_text", ""))
        sep = " " if tail else ""
        move_line = '<div class="%s">🧝 <b>Mine:</b>%s%s</div>\n' % (cls, sep, tail)

    spans = []
    if pages and pages > 1:
        spans.append("<span>card %d of %d</span>" % (page, pages))
    actions = env.get("actions")
    if actions:
        n = len(actions) if isinstance(actions, (list, tuple, dict, set)) else actions
        spans.append("<span>⚙️ %s actions</span>" % _escape(n))
    if env.get("brain"):
        spans.append("<span>🧠 %s</span>" % _escape(env["brain"]))
    if env.get("ctx") is not None:
        spans.append("<span>📜 %s</span>" % _escape(_format_ctx(env["ctx"])))
    spans.append('<span class="t">%s</span>' % _escape(env.get("ts") or ""))
    footer = ' <div class="ft">%s</div>' % "".join(spans)

    mark = "⏱️" if is_sys else "◆"
    if not is_sys and isinstance(skin, dict):
        skin_mark = skin.get("mark")
        if isinstance(skin_mark, str):
            skin_mark = skin_mark.strip()
            if 1 <= len(skin_mark) <= 4:
                mark = _escape(skin_mark)
    mark_style = ' style="border-color:#40566b;background:#161c24"' if is_sys else ""

    line = "#40566b" if is_sys else pal["pri"]
    return _DOC.format(
        bg=pal["bg"], panel=pal["panel"], pri=pal["pri"], text=pal["text"],
        text_dim=pal["text-dim"], ok=pal["ok"],
        line=line, line2=line,
        card_extra=" sys" if is_sys else "",
        mark=mark, mark_style=mark_style,
        title=_escape(title), subtitle=_escape(subtitle),
        chips=chips, body=body, move_line=move_line, footer=footer,
    )


# ── alt text ─────────────────────────────────────────────────────────────────
def alt_text(env, page=1, pages=1) -> str:
    """The plain text that MUST accompany the card image."""
    out = "[%s · %s] %s" % (ORIGIN_LABELS[env["origin"]],
                            STATUS_LABELS[env["status"]], env.get("text", ""))
    move = env.get("move")
    move_text = env.get("move_text", "")
    if move == "yours":
        out += " Your move: " + move_text
    elif move == "mine":
        out += " Mine: " + move_text
    if pages and pages > 1:
        out += " (card %d of %d)" % (page, pages)
    return out
