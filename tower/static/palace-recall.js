/**
 * The memories a reply recalled — a palace plug-in (docs/SPEC_palace_convoy.md §4).
 *
 * Arriving at /palace#t=<turn> asks the Tower which drawers that turn's searches
 * returned (/api/recall?turn=...), puts every one of them on the map, threads each
 * recall in the order it was recalled, and lists the drawers in the panel — click
 * one to read it, exactly as if you had found it there yourself.
 *
 * Without a #t= in the address it fetches nothing and renders nothing. Dropped into
 * tower/static/, it is loaded after palace-3d.js and edits nothing else.
 * Dependency-free (the body stays offline: nothing comes from a CDN).
 */
(function () {
  "use strict";

  var P = window.AedelgardPalace;
  if (!P) return;
  var AMBER = "#e8b878";

  // ── state ────────────────────────────────────────────────────────────────
  // The turn in the address; its drawers' ids in first-seen order (no repeats),
  // and one list of ids per recall, kept in recall order for the threads.
  var turn = "", ids = [], threads = [];

  function hitIds(recall) {
    return ((recall && recall.hits) || []).map(function (h) { return h && h.id; }).filter(Boolean);
  }

  // ── the seam: registered once, at load (it draws nothing until a turn is shown)
  P.overlays.push(function (draw) {
    if (!threads.length) return;
    threads.forEach(function (hits) {
      var nodes = hits.map(function (id) { return P.state.nodes[id]; });
      for (var i = 1; i < nodes.length; i++) {
        if (nodes[i - 1] && nodes[i]) draw.line(nodes[i - 1].pos, nodes[i].pos, AMBER, 0.5);
      }
    });
  });

  // ── the panel: the count, then one button per drawer, in recall order ────
  function renderPanel() {
    var box = document.createElement("div");
    box.className = "pl-recall";
    var eyebrow = document.createElement("p");
    eyebrow.className = "pl-eyebrow";
    eyebrow.textContent = "Recalled for this reply";
    box.appendChild(eyebrow);
    if (!ids.length) {
      var none = document.createElement("p");
      none.className = "pl-dim";
      none.textContent = "No memories were recalled for this reply.";
      box.appendChild(none);
    } else {
      var title = document.createElement("h2");
      title.className = "pl-title";
      title.textContent = ids.length + (ids.length === 1 ? " memory recalled" : " memories recalled");
      box.appendChild(title);
      var lede = document.createElement("p");
      lede.className = "pl-dim";
      lede.textContent = "Every drawer this reply found in the palace, in the order it was " +
        "recalled. The amber threads join them the way the mind walked; click one to read it.";
      box.appendChild(lede);
      var list = document.createElement("ol");
      list.className = "pl-hits";
      ids.forEach(function (id, i) {
        var li = document.createElement("li");
        var button = document.createElement("button");
        button.type = "button";
        button.setAttribute("data-go", id);
        var top = document.createElement("span");
        top.className = "pl-hit-top";
        var kbd = document.createElement("kbd");
        kbd.textContent = String(i + 1);
        var where = document.createElement("span");
        where.className = "pl-where";
        where.textContent = id;
        top.appendChild(kbd);
        top.appendChild(where);
        button.appendChild(top);
        li.appendChild(button);
        list.appendChild(li);
      });
      box.appendChild(list);
    }
    while (P.panel.firstChild) P.panel.removeChild(P.panel.firstChild);
    P.panel.appendChild(box);
    P.panel.scrollTop = 0;
  }

  // ── one turn's recalls: the drawers, the threads, the panel, the camera ──
  function adopt(body) {
    var recalls = (body && body.recalls) || [];
    threads = recalls.map(hitIds);
    ids = [];
    var seen = {};
    threads.forEach(function (hits) {
      hits.forEach(function (id) { if (!seen[id]) { seen[id] = 1; ids.push(id); } });
    });
    window.AedelgardPalaceRecall = { turn: turn, ids: ids };
    return P.reveal(ids).then(function (nodes) {
      // the state first, then one rebuild, then the camera: no half-lit frame
      renderPanel();
      P.invalidate();
      P.frame((nodes || []).map(function (n) { return n.pos; }));
    });
  }

  // ── boot: only a #t=<turn> in the address asks anything of the Tower ─────
  var m = /^#t=(.+)$/.exec(location.hash);
  if (!m) return;
  try { turn = decodeURIComponent(m[1]); } catch (e) { turn = m[1]; }
  if (!turn) return;
  P.whenReady(function () {
    P.getJSON("/api/recall?turn=" + encodeURIComponent(turn)).then(adopt)
      .catch(function (e) { P.say("That reply's recall could not be read: " + e.message); });
  });
})();
