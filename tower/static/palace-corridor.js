/**
 * Headings as lit corridors — a palace plug-in (docs/SPEC_palace_convoy.md §7).
 *
 * Pick a heading (a drawer's corridor metadata, /api/palace/corridors) and its
 * drawers light up as one path through the rooms, in the order they were filed:
 * every other drawer dims, and an amber line joins each consecutive pair.
 *
 * Dropped into tower/static/, it is loaded after palace-3d.js and edits nothing
 * else. Dependency-free (the body stays offline: nothing comes from a CDN).
 */
(function () {
  "use strict";

  var P = window.AedelgardPalace;
  if (!P) return;
  var AMBER = "#e8b878", DIM = 0.12;

  // ── state ────────────────────────────────────────────────────────────────
  // The corridor in force: its name ("" = none chosen) and its drawers' ids in
  // filing order. `lit` is the same ids as a lookup for the filter.
  var chosen = { name: "", ids: [] }, lit = {};
  var select = null, note = null;

  function show(name, ids) {
    chosen = { name: name || "", ids: (ids || []).slice() };
    lit = {};
    chosen.ids.forEach(function (id) { lit[id] = 1; });
    if (select) select.value = chosen.name;
    window.AedelgardPalaceCorridor = { name: chosen.name, ids: chosen.ids };
  }

  // ── the seam: registered once, at load (they draw nothing while off) ─────
  P.filters.push(function (node) {
    if (!chosen.name) return;
    return lit[node.id] ? undefined : DIM;
  });
  P.overlays.push(function (draw) {
    if (chosen.ids.length < 2) return;
    var prev = null;
    chosen.ids.forEach(function (id) {
      var n = P.state.nodes[id];
      if (!n) { prev = null; return; }
      if (prev) draw.line(prev, n.pos, AMBER, 0.5);
      prev = n.pos;
    });
  });

  // ── the address: #c=<name> names the heading, as it is chosen ────────────
  function setHash(hash) {
    var url = location.pathname + location.search + hash;
    try { history.replaceState(null, "", url); } catch (e) { location.hash = hash; }
  }

  // ── choosing ─────────────────────────────────────────────────────────────
  function clear() {
    show("", []);
    if (note) note.textContent = "";
    setHash("");
    P.invalidate();
  }

  function choose(name) {
    if (!name) { clear(); return; }
    P.getJSON("/api/palace/corridor?name=" + encodeURIComponent(name)).then(function (corridor) {
      var drawers = (corridor && corridor.drawers) || [];
      var ids = drawers.map(function (d) { return d.id; });
      return P.reveal(ids).then(function (nodes) {
        // the state first, then one rebuild, then the camera: no half-lit frame
        show(name, ids);
        var count = corridor && corridor.count != null ? corridor.count : ids.length;
        if (note) note.textContent = count + (count === 1 ? " drawer" : " drawers") +
          " along " + name;
        setHash("#c=" + encodeURIComponent(name));
        P.invalidate();
        P.frame(nodes.map(function (n) { return n.pos; }));
      });
    }).catch(function (e) { P.say("That corridor could not be read: " + e.message); });
  }

  // ── the tool: one picker, one note ───────────────────────────────────────
  function build(list) {
    var wrap = document.createElement("div");
    wrap.className = "pl-corridor";
    select = document.createElement("select");
    select.id = "palaceCorridor";
    select.setAttribute("aria-label", "Heading: light one corridor's drawers as a path");
    var all = document.createElement("option");
    all.value = "";
    all.textContent = "All headings";
    select.appendChild(all);
    list.forEach(function (c) {
      var o = document.createElement("option");
      o.value = c.name;
      o.textContent = c.name + " · " + c.count;
      select.appendChild(o);
    });
    select.addEventListener("change", function () { choose(select.value); });
    note = document.createElement("span");
    note.id = "palaceCorridorNote";
    note.className = "pl-corridor-note";
    wrap.appendChild(select);
    wrap.appendChild(note);
    P.addTool(wrap);
  }

  var style = document.createElement("style");
  style.textContent = ".pl-corridor{display:flex;align-items:center;gap:8px;height:34px;padding:0 10px;" +
    "background:rgba(16,14,11,.82);border:1px solid var(--line);border-radius:var(--radius-sm)}" +
    ".pl-corridor:focus-within{border-color:rgba(232,184,120,.45)}" +
    ".pl-corridor select{background:none;border:0;outline:0;color:var(--ink-strong);" +
    "font:13px var(--sans);max-width:180px;cursor:pointer}" +
    ".pl-corridor select option{background:#14110d;color:#f1ece2}" +
    ".pl-corridor-note{font:11px var(--mono);color:var(--faint);white-space:nowrap}";
  document.head.appendChild(style);

  // ── boot: the headings, then the address ─────────────────────────────────
  P.whenReady(function () {
    P.getJSON("/api/palace/corridors").then(function (list) {
      list = Array.isArray(list) ? list : [];
      if (!list.length) return;
      build(list);
      var m = /^#c=(.+)$/.exec(location.hash), name = "";
      if (m) { try { name = decodeURIComponent(m[1]); } catch (e) { name = m[1]; } }
      if (!name) return;
      for (var i = 0; i < list.length; i++) {
        if (list[i].name === name) { choose(name); return; }
      }
    }).catch(function () {});
  });
})();
