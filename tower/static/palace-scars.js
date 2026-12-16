/**
 * Scars on the map — a palace plug-in (docs/SPEC_palace_convoy.md §0 seam).
 *
 * Every scar stands as a red pin over the drawer where it was earned (the
 * drawer that names it first on or after its promotion, as a rule the decision
 * drawer the mind files then). Its crossings, the later days its predicate
 * fired, are smaller red points over what the mind had just filed that day,
 * joined to the pin by a red trail in time order. Hover a pin for the scar's
 * words; click it, or pick it in the list, to read why it was earned and every
 * crossing since. Data: GET /api/palace/scars (harness/scar_map.py), read-only.
 *
 * Dropped into tower/static/, it is loaded after palace-3d.js and edits nothing
 * else. Dependency-free (the body stays offline: nothing comes from a CDN).
 */
(function () {
  "use strict";

  var P = window.AedelgardPalace;
  if (!P) return;
  var RED = "#e5533d", DIM = 0.14;

  // ── state ────────────────────────────────────────────────────────────────
  // data: the API's answer. on: pins drawn. chosen: the scar being read ("" =
  // none), whose trail is lit while every other drawer dims.
  var data = { scars: [] }, on = true, chosen = "", lit = {};
  var button = null, note = null;

  function scarById(id) {
    for (var i = 0; i < data.scars.length; i++) if (data.scars[i].id === id) return data.scars[i];
    return null;
  }
  function placesOf(s) {
    var ids = s.place ? [s.place.id] : [];
    s.crossings.forEach(function (c) { if (c.place) ids.push(c.place.id); });
    return ids;
  }
  function lift(n) { return 0.9 + ((n.room && n.room.r) || 10) * 0.05; }
  function above(n, h) { return [n.pos[0], n.pos[1] + h, n.pos[2]]; }

  // ── the seam: registered once, at load (they draw nothing while off) ─────
  P.filters.push(function (node) {
    if (!on || !chosen) return;
    return lit[node.id] ? undefined : DIM;
  });
  P.overlays.push(function (draw) {
    if (!on) return;
    data.scars.forEach(function (s) {
      var mine = !chosen || chosen === s.id, a = mine ? 1 : 0.25;
      var origin = s.place && P.state.nodes[s.place.id], prev = null;
      if (origin) {
        var head = above(origin, lift(origin));
        draw.line(origin.pos, head, RED, 0.8 * a);
        draw.point(head, RED, 0.6 * a, chosen === s.id ? 16 : 12, 3, null);     // the glow round it
        draw.point(head, RED, a, chosen === s.id ? 3.4 : 2.6, 0,
          { tip: s.id + " · " + (s.text || "a retired scar"), onPick: function () { choose(s.id); } });
        draw.point(head, RED, 0.6 * a, chosen === s.id ? 5 : 3.8, 1, null);
        prev = head;
      }
      s.crossings.forEach(function (c) {
        var n = c.place && P.state.nodes[c.place.id];
        if (!n) return;
        var at = above(n, lift(n) * 0.35);
        if (prev) draw.line(prev, at, RED, (chosen === s.id ? 0.6 : 0.3) * a);
        draw.point(at, RED, 0.3 * a, 5, 3, null);
        draw.point(at, RED, 0.9 * a, 1.8, c.denied ? 0 : 1,
          { tip: s.id + " crossed " + c.day + (c.corridor ? " · " + c.corridor : "") + " · fired " + c.fires + "×",
            onPick: function () { choose(s.id); } });
        prev = at;
      });
    });
  });

  // ── the address: #s=<id> names the scar being read ───────────────────────
  function setHash(hash) {
    var url = location.pathname + location.search + hash;
    try { history.replaceState(null, "", url); } catch (e) { location.hash = hash; }
  }

  // ── reading one scar ─────────────────────────────────────────────────────
  var esc = P.esc;
  function drawerButton(d, label) {
    return '<li><button type="button" data-go="' + esc(d.id) + '"><span class="pl-hit-top">' +
      '<span class="pl-where">' + esc(d.wing) + " › " + esc(d.room) + "</span>" +
      (d.date ? "<span>" + esc(d.date) + "</span>" : "") +
      (label ? '<span class="pl-dist">' + esc(label) + "</span>" : "") +
      '</span><span class="pl-prev">' + esc(d.preview || d.source || d.id) + "</span></button></li>";
  }
  function crossingItem(c) {
    var what = "fired " + c.fires + "×" + (c.denied ? " · blocked " + c.denied : "") +
      (c.would_deny ? " · would have blocked " + c.would_deny : "");
    return '<li class="pl-scar-x"><div class="pl-hit-top"><span>' + esc(c.day) + "</span>" +
      '<span class="pl-where">' + esc(c.corridor || "no heading open") + "</span>" +
      '<span class="pl-dist">' + esc(what) + "</span></div>" +
      (c.reason ? '<p class="pl-prev">' + esc(c.reason) + "</p>" : "") +
      (c.command ? '<code class="pl-scar-cmd">' + esc(c.command) + "</code>" : "") +
      (c.place ? '<button type="button" class="pl-link" data-go="' + esc(c.place.id) + '">what the mind had just filed → ' +
        esc(c.place.room) + "</button>" : '<p class="pl-dim">Nothing was filed that day to pin it to.</p>') + "</li>";
  }
  function render(s) {
    var h = '<p class="pl-eyebrow pl-scar-eye">Scar ' + esc(s.id) + (s.standing ? "" : " · retired") + "</p>" +
      '<h2 class="pl-title">' + esc(s.text || "This scar no longer stands; its crossings remain.") + "</h2>" +
      '<div class="pl-meta">' + (s.promoted ? "<span>promoted " + esc(s.promoted) + "</span>" : "") +
      (s.corridor ? '<span class="pl-where">earned under ' + esc(s.corridor) + "</span>" : "") + "</div>" +
      '<p class="pl-eyebrow pl-scar-eye">Where it was earned</p>';
    if (s.place) {
      h += '<ol class="pl-hits">' + drawerButton(s.place, "") + "</ol>" +
        '<p class="pl-dim pl-scar-how">' + (s.place_how === "names_it"
          ? "The first drawer that names " + esc(s.id) + " on or after the day it was promoted."
          : "No drawer names " + esc(s.id) + "; this is the last drawer filed on the day it was promoted.") + "</p>";
    } else {
      h += '<p class="pl-dim">No drawer names ' + esc(s.id) + " and nothing was filed the day it was promoted, so it has no place on the map.</p>";
    }
    if (s.evidence.length) {
      h += '<p class="pl-eyebrow pl-scar-eye">Why: drawers that name it</p><ol class="pl-hits">' +
        s.evidence.map(function (d) { return drawerButton(d, d.hall); }).join("") + "</ol>";
    }
    h += '<p class="pl-eyebrow pl-scar-eye">Crossings since · ' + s.crossings.length + "</p>";
    h += s.crossings.length ? '<ol class="pl-hits pl-scar-xs">' + s.crossings.slice().reverse().map(crossingItem).join("") + "</ol>"
      : '<p class="pl-dim">Its predicate has not fired. A scar with no machine predicate leaves no trail, and a predicate that passes is not recorded.</p>';
    h += '<button type="button" class="pl-back" data-scars="all">← All scars</button>';
    P.panel.innerHTML = h;
    P.panel.scrollTop = 0;
    document.body.classList.add("pl-has-detail");
  }
  function renderAll() {
    var rooms = {}, heads = {};
    data.scars.forEach(function (s) {
      [s.place].concat(s.crossings.map(function (c) { return c.place; })).forEach(function (d) {
        if (d) rooms[d.wing + " › " + d.room] = 1;
      });
      s.crossings.forEach(function (c) { heads[c.corridor || "—"] = 1; });
    });
    var nRooms = Object.keys(rooms).length, nHeads = Object.keys(heads).length;
    var h = '<p class="pl-eyebrow pl-scar-eye">Scars</p><h2 class="pl-title">' + data.scars.length +
      (data.scars.length === 1 ? " scar" : " scars") + " on the map</h2>" +
      '<p class="pl-dim">A red pin is where a scar was earned. The smaller red points after it are its crossings: days its predicate fired again, over what the mind had just filed. Hollow means it would have blocked; solid means it did.</p>';
    if (nRooms <= 1 && nHeads > 1) {
      h += '<p class="pl-dim pl-scar-how">Every pin lands in one room, so place says little here: read the crossings by heading and day.</p>';
    }
    h += '<ol class="pl-hits">' + data.scars.map(function (s) {
      return '<li><button type="button" data-scar="' + esc(s.id) + '"><span class="pl-hit-top">' +
        '<span class="pl-scar-id">' + esc(s.id) + "</span>" + (s.promoted ? "<span>" + esc(s.promoted) + "</span>" : "") +
        '<span class="pl-dist">' + s.crossings.length + (s.crossings.length === 1 ? " crossing" : " crossings") + "</span>" +
        '</span><span class="pl-prev">' + esc(s.text || "retired") + "</span></button></li>";
    }).join("") + "</ol>";
    P.panel.innerHTML = h;
    P.panel.scrollTop = 0;
    document.body.classList.add("pl-has-detail");
  }

  // ── choosing ─────────────────────────────────────────────────────────────
  function clear() {
    chosen = ""; lit = {};
    setHash("");
    P.invalidate();
  }
  function choose(id) {
    var s = scarById(id);
    if (!s) { clear(); return; }
    if (!on) toggle(true);
    var ids = placesOf(s);
    P.reveal(ids).then(function (nodes) {
      chosen = id; lit = {};
      ids.forEach(function (x) { lit[x] = 1; });
      render(s);
      setHash("#s=" + encodeURIComponent(id));
      P.invalidate();
      if (nodes.length) P.frame(nodes.map(function (n) { return n.pos; }));
    }).catch(function (e) { P.say("That scar could not be placed: " + e.message); });
  }
  function toggle(want) {
    on = want;
    if (button) button.setAttribute("aria-pressed", on ? "true" : "false");
    if (!on) chosen = "";
    P.invalidate();
  }

  P.panel.addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.scar) choose(b.dataset.scar);
    else if (b.dataset.scars) { clear(); renderAll(); }
  });

  // ── the tool: one toggle that also opens the list ────────────────────────
  function build() {
    var wrap = document.createElement("div");
    wrap.className = "pl-layers pl-scars";
    button = document.createElement("button");
    button.type = "button";
    button.id = "palaceScars";
    button.setAttribute("aria-pressed", "true");
    button.setAttribute("aria-label", "Scars: red pins where each scar was earned, and its crossings since");
    button.innerHTML = '<i aria-hidden="true"></i>Scars · ' + data.scars.length;
    button.addEventListener("click", function () {
      if (on && !chosen && document.body.classList.contains("pl-has-detail") && P.panel.querySelector("[data-scar]")) {
        toggle(false);
      } else {
        toggle(true); clear(); renderAll();
      }
    });
    note = document.createElement("span");
    note.id = "palaceScarsNote";
    note.className = "pl-scars-note";
    note.textContent = data.placed + (data.placed === 1 ? " crossing" : " crossings") + " pinned" +
      (data.unplaced ? " · " + data.unplaced + " with no drawer that day" : "");
    wrap.appendChild(button);
    wrap.appendChild(note);
    P.addTool(wrap);
  }

  var style = document.createElement("style");
  style.textContent =
    ".pl-scars{align-items:center}.pl-scars button{display:inline-flex;align-items:center;gap:7px}" +
    ".pl-scars button i{width:8px;height:8px;border-radius:50%;background:" + RED + ";box-shadow:0 0 6px " + RED + "}" +
    ".pl-scars button[aria-pressed=\"false\"] i{background:none;border:1px solid " + RED + ";box-shadow:none}" +
    ".pl-scars-note{font:11px var(--mono);color:var(--faint);white-space:nowrap;padding:0 8px 0 2px}" +
    ".pl-scar-eye{color:" + RED + "}.pl-scar-id{color:" + RED + ";font-weight:600}" +
    ".pl-scar-how{margin-top:8px;font-size:12.5px}" +
    ".pl-scar-x{padding:10px 4px;border-top:1px solid var(--line)}.pl-scar-x .pl-hit-top{flex-wrap:wrap;gap:4px 10px}" +
    ".pl-scar-x .pl-hit-top span{white-space:nowrap}.pl-scar-x .pl-dist{margin-left:0}.pl-scar-x .pl-prev{-webkit-line-clamp:3}" +
    ".pl-scar-cmd{display:block;margin:6px 0;padding:6px 8px;font:11px/1.5 var(--mono);color:var(--ink-dim);" +
    "background:rgba(229,83,61,.06);border:1px solid rgba(229,83,61,.25);border-radius:6px;white-space:pre-wrap;overflow-wrap:anywhere}";
  document.head.appendChild(style);

  // ── boot: the scars, every place they touch, then the address ────────────
  P.whenReady(function () {
    P.getJSON("/api/palace/scars").then(function (got) {
      data = got && Array.isArray(got.scars) ? got : { scars: [] };
      data.scars.forEach(function (s) { s.crossings = s.crossings || []; s.evidence = s.evidence || []; });
      if (!data.scars.length) return;
      build();
      var all = [];
      data.scars.forEach(function (s) { all = all.concat(placesOf(s)); });
      // reveal fetches at most 60 ids a call: put every place on the map in turns
      var turns = Promise.resolve();
      for (var i = 0; i < all.length; i += 60) {
        (function (part) { turns = turns.then(function () { return P.reveal(part); }); })(all.slice(i, i + 60));
      }
      turns.then(function () {
        P.invalidate();
        var m = /^#s=(.+)$/.exec(location.hash);
        if (m) { try { choose(decodeURIComponent(m[1])); } catch (e) { choose(m[1]); } }
      });
    }).catch(function () {});
  });
})();
