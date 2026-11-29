/**
 * The time scrubber — the palace as it stood at the end of a chosen month (/palace).
 *
 * "Corrections supersede, never erase": pull the slider back and the drawers that
 * had not been filed yet leave the view, the facts that were not yet true leave
 * the knowledge graph, and an unopened room's cloud thins to the share of its
 * history the chosen month holds. At the last month nothing is filtered, so the
 * palace is exactly the one drawn without this plug-in.
 * History comes from GET /api/palace/timeline (harness/palace_map.py): every
 * YYYY-MM from the earliest to the latest drawer, with one count per month for
 * each room. No dependency, and nothing fetched from anywhere but this body's own API.
 */
(function () {
  "use strict";

  var P = window.AedelgardPalace;
  if (!P) return;

  var STEP_MS = 600;
  var AMBER = "#e8b878";

  var CSS = [
    ".pl-time{display:flex;align-items:center;gap:9px;height:34px;padding:0 10px;background:rgba(16,14,11,.82);border:1px solid var(--line);border-radius:var(--radius-sm)}",
    ".pl-time:focus-within{border-color:rgba(232,184,120,.45)}",
    ".pl-time button{height:22px;padding:0 9px;background:none;border:1px solid var(--line);border-radius:5px;font:500 11px var(--sans);color:var(--ink-dim);cursor:pointer;letter-spacing:.03em}",
    ".pl-time button:hover{color:var(--ink-strong);border-color:rgba(232,184,120,.45)}",
    ".pl-time button[aria-pressed=\"true\"]{background:rgba(232,184,120,.1);border-color:rgba(232,184,120,.5);color:" + AMBER + "}",
    ".pl-time input[type=range]{width:118px;margin:0;accent-color:" + AMBER + ";cursor:pointer}",
    ".pl-time span{min-width:56px;font:11px var(--mono);color:var(--ink-strong);letter-spacing:.03em}",
  ].join("");

  // ── the month we stand in ────────────────────────────────────────────────────
  var months = [], counts = {}, at = -1, timer = null;
  var slider = null, label = null, play = null;

  function roomKey(wing, room) { return String(wing) + "\u0000" + String(room); }
  function first7(s) { return String(s == null ? "" : s).slice(0, 7); }
  // the chosen month, or null while there is no history to scrub through
  function chosen() { return at >= 0 && at < months.length ? months[at] : null; }
  function atNow() { return months.length > 0 && at === months.length - 1; }
  // is this date (its first 7 characters) later than the chosen month?
  function after(when) {
    var m = first7(when);
    var month = chosen();
    return !!m && !!month && m > month;
  }

  // ── the filters, registered once at load (inert until a month is chosen) ─────
  P.filters.push(function (node) {
    if (!chosen() || atNow()) return;              // the last month: nothing hidden
    if (after(node && node.date)) return false;
    return;
  });

  P.tripleFilters.push(function (triple) {
    if (!chosen() || atNow()) return;              // the last month: nothing hidden
    if (after(triple && triple.from)) return false;
    return;
  });

  P.ghostScale.push(function (room) {
    if (!chosen() || atNow()) return 1;
    var all = counts[roomKey(room && room.wing, room && room.room)];
    if (!all) return 1;                            // a room the timeline never saw
    var total = 0, upto = 0;
    for (var i = 0; i < all.length; i++) {
      var n = Number(all[i]) || 0;
      total += n;
      if (i <= at) upto += n;
    }
    return total > 0 ? upto / total : 1;
  });

  // ── the control ─────────────────────────────────────────────────────────────
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function build() {
    var style = el("style", null, CSS);
    (document.head || document.body).appendChild(style);

    var wrap = el("div", "pl-time");
    play = el("button", null, "Play");
    play.type = "button";
    play.id = "palaceTimePlay";
    play.setAttribute("aria-pressed", "false");
    play.setAttribute("aria-label", "Play the palace through its months");

    slider = el("input");
    slider.type = "range";
    slider.id = "palaceTime";
    slider.min = "0";
    slider.max = String(months.length - 1);
    slider.step = "1";
    slider.setAttribute("aria-label", "The palace as it stood at the end of this month");

    label = el("span", null, "");
    label.id = "palaceTimeLabel";

    wrap.appendChild(play);
    wrap.appendChild(slider);
    wrap.appendChild(label);
    P.addTool(wrap);

    at = months.length - 1;
    paint();

    slider.addEventListener("input", function () {
      at = Math.max(0, Math.min(months.length - 1, parseInt(slider.value, 10) || 0));
      paint();
    });

    play.addEventListener("click", function () {
      if (timer) { stop(); return; }
      start();
    });
  }

  // show the month we stand in, and ask the map to rebuild itself
  function paint() {
    slider.value = String(at);
    label.textContent = months[at] || "";
    P.invalidate();
  }

  function stop() {
    if (timer) { clearInterval(timer); timer = null; }
    play.setAttribute("aria-pressed", "false");
  }

  // One month every 600 ms from where the slider stands (from the first month if
  // it is already at the end) until the last month, then it stops itself.
  function start() {
    if (atNow()) { at = 0; paint(); }
    play.setAttribute("aria-pressed", "true");
    timer = setInterval(function () {
      if (atNow()) { stop(); return; }
      at += 1;
      paint();
      if (atNow()) stop();
    }, STEP_MS);
  }

  // ── history, then the control ───────────────────────────────────────────────
  P.whenReady(function () {
    P.getJSON("/api/palace/timeline").then(function (data) {
      months = (data && data.months) || [];
      (data && data.rooms || []).forEach(function (r) {
        counts[roomKey(r.wing, r.room)] = r.counts || [];
      });
      if (!months.length) return;                 // no history: add nothing at all
      build();
    }).catch(function () {});
  });
})();
