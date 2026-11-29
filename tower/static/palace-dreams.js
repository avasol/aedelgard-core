/**
 * Dream arcs — a palace plug-in (docs/SPEC_palace_convoy.md §8).
 *
 * A reflection runs on the channel `reflection`; the recall ledger files which
 * drawers it touched, and GET /api/recall/dreams serves those ids per turn
 * (never a word of the dream). The Dreams toggle lights their drawers and joins
 * each consecutive pair of one dream with an amber arc, so a dream of k memories
 * is k - 1 curves across the palace.
 *
 * Dropped into tower/static/, it is loaded after palace-3d.js and edits nothing
 * else. Dependency-free (the body stays offline: nothing comes from a CDN).
 */
(function () {
  "use strict";

  var P = window.AedelgardPalace;
  if (!P) return;
  var AMBER = "#e8b878", ALPHA = 0.45, SEGMENTS = 12;

  // ── state ────────────────────────────────────────────────────────────────
  // The dreams as the API gave them, in its order. `on` is the toggle; while it
  // is off the overlay draws nothing, though it stays registered.
  var dreams = [], on = false, loading = false;
  var button = null, note = null;

  // The consecutive pairs of one dream; an id repeated in a row is one memory,
  // not a step, so it makes no arc.
  function steps(dream) {
    var ids = (dream && dream.ids) || [], out = [];
    for (var i = 1; i < ids.length; i++) {
      if (ids[i] !== ids[i - 1]) out.push([ids[i - 1], ids[i]]);
    }
    return out;
  }

  // Every arc whose two drawers are on the map, in the API's order of dreams.
  function arcs() {
    var out = [];
    dreams.forEach(function (dream) {
      steps(dream).forEach(function (pair) {
        var a = P.state.nodes[pair[0]], b = P.state.nodes[pair[1]];
        if (a && b) out.push([a.pos, b.pos]);
      });
    });
    return out;
  }

  // One arc: 12 straight segments along a parabola from `a` to `b`, its apex
  // lifted in +y by max(2, a quarter of the distance between the ends).
  function arc(draw, a, b) {
    var lift = Math.max(2, 0.25 * Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]));
    var prev = [a[0], a[1], a[2]];
    for (var i = 1; i <= SEGMENTS; i++) {
      var t = i / SEGMENTS;
      var p = i === SEGMENTS ? [b[0], b[1], b[2]] : [
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t + lift * 4 * t * (1 - t),
        a[2] + (b[2] - a[2]) * t,
      ];
      draw.line(prev, p, AMBER, ALPHA);
      prev = p;
    }
  }

  // ── the seam: registered once, at load (inert until the toggle is on) ─────
  P.overlays.push(function (draw) {
    if (!on) return;
    arcs().forEach(function (pair) { arc(draw, pair[0], pair[1]); });
  });

  // ── the toggle ───────────────────────────────────────────────────────────
  function switchOff() {
    on = false;
    if (button) button.setAttribute("aria-pressed", "false");
    if (note) note.textContent = "";
    P.invalidate();
  }

  function switchOn() {
    if (loading) return;
    loading = true;                                 // nothing is fetched until now
    P.getJSON("/api/recall/dreams").then(function (data) {
      dreams = (data && data.dreams) || [];
      var ids = [];
      dreams.forEach(function (dream) {
        ((dream && dream.ids) || []).forEach(function (id) { ids.push(id); });
      });
      return P.reveal(ids).then(function () {
        loading = false;
        on = true;
        if (button) button.setAttribute("aria-pressed", "true");
        window.AedelgardPalaceDreams = { arcs: arcs().length };
        if (note) note.textContent = dreams.length
          ? dreams.length + (dreams.length === 1 ? " dream" : " dreams")
          : "No dreams recorded yet.";
        P.invalidate();
      });
    }).catch(function (e) {
      loading = false;
      P.say("The dreams could not be read: " + e.message);
    });
  }

  // ── the tool: one toggle, one note ────────────────────────────────────────
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  var style = el("style", null,
    ".pl-dreams{display:flex;align-items:center;gap:9px;height:34px;padding:0 10px;" +
    "background:rgba(16,14,11,.82);border:1px solid var(--line);border-radius:var(--radius-sm)}" +
    ".pl-dreams:focus-within{border-color:rgba(232,184,120,.45)}" +
    ".pl-dreams button{height:22px;padding:0 9px;background:none;border:1px solid var(--line);" +
    "border-radius:5px;font:500 11px var(--sans);color:var(--ink-dim);cursor:pointer;letter-spacing:.03em}" +
    ".pl-dreams button:hover{color:var(--ink-strong);border-color:rgba(232,184,120,.45)}" +
    ".pl-dreams button[aria-pressed=\"true\"]{background:rgba(232,184,120,.1);" +
    "border-color:rgba(232,184,120,.5);color:" + AMBER + "}" +
    ".pl-dreams-note{font:11px var(--mono);color:var(--faint);white-space:nowrap}");
  (document.head || document.body).appendChild(style);

  var wrap = el("div", "pl-dreams");
  button = el("button", null, "Dreams");
  button.type = "button";
  button.id = "palaceDreams";
  button.setAttribute("aria-pressed", "false");
  button.setAttribute("aria-label", "Show the memories each reflection touched, joined as arcs");
  button.addEventListener("click", function () { if (on) switchOff(); else switchOn(); });

  note = el("span", "pl-dreams-note", "");
  note.id = "palaceDreamsNote";

  wrap.appendChild(button);
  wrap.appendChild(note);
  P.addTool(wrap);
})();
