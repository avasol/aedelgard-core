/**
 * The brain-swap strip — one unbroken line of memory, coloured by brain.
 * Mounted by the Brain & Drone door (aedelgard-nav.js, door "connections").
 *
 * The mind is one line; the brain underneath it is rented and swaps. This strip
 * draws the journal as a single segmented line (GET /api/brain/timeline,
 * harness/brain_timeline.py): one stretch per model that carried the
 * conversation, wide in proportion to how many replies it gave, and a neutral
 * stretch for the replies journaled before the body recorded its model — said
 * plainly as "not recorded", never guessed.
 *
 * No dependency, and nothing fetched from anywhere but this body's own API.
 */
(function () {
  "use strict";

  var TIMELINE_URL = "/api/brain/timeline";

  // A small fixed palette, cycled by a model's first appearance: the same brain
  // always wears the same colour, and different brains never share one.
  var PALETTE = ["#5b7f9e", "#9e6f5b", "#6f9e5b", "#7a5b9e", "#b39a4f"];

  // Replies nobody wrote a model down for stay a quiet neutral — deliberately
  // unlike every palette colour, so "not recorded" never reads as a brain.
  var NEUTRAL = "#3a362f";

  // The smallest stretch that still stays visible, in pixels.
  var MIN_PX = 6;

  var CSS = [
    "#brainStrip{margin:0 0 18px}",
    "#brainStrip .bs-row{display:flex;width:100%;height:16px;border-radius:8px;overflow:hidden}",
    "#brainStrip .bs-seg{display:block;height:100%;min-width:" + MIN_PX + "px}",
    "#brainStrip .bs-keys{display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:8px}",
    "#brainStrip .bs-key{font-family:var(--mono);font-size:10px;letter-spacing:.04em;color:var(--ink);border-left:3px solid var(--ink);padding-left:6px;line-height:1.3;white-space:nowrap}",
    "#brainStrip .bs-empty{font-family:var(--mono);font-size:11px;color:var(--ink);opacity:.55;margin:0}",
  ].join("");

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function style() {
    if (document.getElementById("bsStyle")) return;
    var st = el("style", null, CSS); st.id = "bsStyle"; document.head.appendChild(st);
  }

  /** YYYY-MM-DD of a timestamp, or "" when the segment carries none. */
  function dateOf(ts) {
    return ts ? String(ts).slice(0, 10) : "";
  }

  /** "6 replies" — the count, in words a human reads without decoding. */
  function replies(n) {
    n = Number(n) || 0;
    return n + (n === 1 ? " reply" : " replies");
  }

  /** The hover line: which brain, how many replies, from when. */
  function titleFor(seg) {
    var parts = [seg.model == null ? "not recorded" : String(seg.model), replies(seg.turns)];
    var from = dateOf(seg.from);
    if (from) parts.push("from " + from);
    return parts.join(" · ");
  }

  /** Draw the strip into `root` (it must carry id="brainStrip") and read the timeline. */
  function mount(root) {
  style();
  // model -> colour, in first-appearance order (the legend's order too).
  var legend = [];

  function colourFor(model) {
    for (var i = 0; i < legend.length; i++) {
      if (legend[i].model === model) return legend[i].colour;
    }
    var colour = PALETTE[legend.length % PALETTE.length];
    legend.push({ model: model, colour: colour });
    return colour;
  }

  function render(data) {
    root.textContent = "";
    legend = [];
    var segments = (data && data.segments) || [];
    if (!segments.length) {
      root.appendChild(el("p", "bs-empty", "No replies recorded yet."));
      return;
    }

    var row = el("div", "bs-row");
    for (var i = 0; i < segments.length; i++) {
      var seg = segments[i] || {};
      var turns = Number(seg.turns) || 0;
      var cell = el("div", "bs-seg");
      cell.title = titleFor(seg);
      // Widths ride on the turn count (the 6 px floor keeps a one-reply stretch
      // visible); no gaps, so the row spans the strip edge to edge.
      cell.style.flexGrow = String(turns);
      cell.style.flexShrink = "1";
      cell.style.flexBasis = "0px";
      if (seg.model == null) {
        cell.classList.add("bs-unknown");
        cell.style.backgroundColor = NEUTRAL;
      } else {
        var model = String(seg.model);
        cell.dataset.model = model;
        cell.style.backgroundColor = colourFor(model);
      }
      row.appendChild(cell);
    }
    root.appendChild(row);

    // Below the line: one entry per brain, in the order it first appears.
    if (legend.length) {
      var keys = el("div", "bs-keys");
      for (var j = 0; j < legend.length; j++) {
        var key = el("span", "bs-key", legend[j].model);
        key.style.borderLeftColor = legend[j].colour;
        keys.appendChild(key);
      }
      root.appendChild(keys);
    }
  }

  /** GET the timeline and draw it; a failed fetch leaves the strip empty. */
  function refresh() {
    return fetch(TIMELINE_URL, { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("timeline " + res.status);
        return res.json();
      })
      .then(render)
      .catch(function () {});
  }

  return refresh();
  }

  window.AeBrainStrip = { mount: mount };
  var here = document.getElementById("brainStrip");   // a page that carries the strip in its own markup
  if (here) mount(here);
})();
