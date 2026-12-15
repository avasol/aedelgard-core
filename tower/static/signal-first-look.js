/* THE FIRST LOOK — first-run bubbles that point at the chat page's controls.
 *
 * On a new mind, once the first-run questions (signal-welcome.js) are closed,
 * every tip shows at once, each one pointing at its control: the Heading, the
 * Brain, the Drone, the cog (keys and repos) and feedback to the maintainer.
 * Each closes on its own with its ×; "Close all tips" at the bottom right
 * closes the rest. Nothing to click through.
 *
 *   GET  /api/first-run/tips   {armed, dismissed}
 *   POST /api/first-run/tips   {dismiss: id} | {dismiss_all: true}
 *
 * The body decides whether the tips are armed (a mind nobody has spoken to
 * yet) and keeps the closed ones (tower/first_run_routes.py). A tip whose
 * control is not on screen is not drawn and stays for next time.
 *
 * A signal script (docs/SPEC_signal_convoy.md section 0): one IIFE, no
 * dependencies, its own CSS on the livery tokens, nothing fetched from another
 * host. Every word is written as text.
 */
(function () {
  "use strict";

  var TIPS = [
    { id: "heading", anchor: "#headingField",
      title: "Heading",
      text: "Set what you're working on: a project, a thesis, an audit. Memory recall, notes and the mission follow " +
            "the heading, so you can switch projects without explaining yourself again." },
    { id: "brain", anchor: "#brainPill",
      title: "Brain",
      text: "The model that thinks. Switch whenever you like: your memory and this conversation stay. " +
            "A 🔑 next to a model means it needs a key first." },
    { id: "drone", anchor: "#dronePill",
      title: "Drone",
      text: "A cheaper model for legwork: it reads code and makes changes in a sandbox while the Brain plans and " +
            "reviews. Leave it on none and the Brain does everything." },
    { id: "keys", anchor: "#aeGear",
      title: "Keys, repos and settings",
      text: "The cog opens Keys & Repos: add more provider keys, a local model or any other API, and GitHub repo " +
            "tokens. Look and body status are under Settings & help.",
      action: ["Open Keys & Repos", function () { var k = document.getElementById("aspKeys"); if (k) k.click(); }] },
    { id: "discord", anchor: "#aeGear",
      title: "Talk to the maintainer",
      text: "Send feedback (the cog, then Settings & help) goes straight to the maintainer on the Aedelgard " +
            "Discord. Leave your Discord handle if you want a reply. To talk to your own mind from Discord, type /coms.",
      action: ["Send feedback", function () { var f = document.getElementById("aspFeedback"); if (f) f.click(); }] }
  ];

  var CSS = [
    "#aeFirstLook{position:fixed;inset:0;z-index:3100;pointer-events:none}",
    ".fl{position:fixed;width:260px;box-sizing:border-box;pointer-events:auto;background:var(--surface-2,#161310);" +
      "color:var(--ink,#cdc4b5);border:1px solid rgba(var(--amber-rgb,232,184,120),.55);border-radius:10px;" +
      "padding:10px 30px 10px 12px;font-size:12.5px;line-height:1.45;box-shadow:0 10px 30px rgba(0,0,0,.45)}",
    ".fl b{display:block;color:var(--amber,#e8b878);font-size:12px;letter-spacing:.04em;margin-bottom:3px}",
    ".fl p{margin:0}",
    ".fl-x{position:absolute;top:4px;right:6px;background:none;border:0;color:var(--muted,#8a8170);font-size:16px;" +
      "line-height:1;padding:4px;cursor:pointer}",
    ".fl-x:hover,.fl-x:focus-visible{color:var(--ink-strong,#f1ece2)}",
    ".fl-act{margin-top:7px;background:none;border:1px solid var(--line,rgba(245,235,220,.12));color:var(--ink,#cdc4b5);" +
      "border-radius:7px;padding:3px 9px;font:inherit;font-size:12px;cursor:pointer}",
    ".fl-act:hover{border-color:var(--amber,#e8b878);color:var(--amber,#e8b878)}",
    ".fl-line{position:fixed;height:1px;background:rgba(var(--amber-rgb,232,184,120),.6);transform-origin:0 0;pointer-events:none}",
    ".fl-line::before{content:'';position:absolute;left:-3px;top:-3px;width:7px;height:7px;border-radius:50%;" +
      "background:var(--amber,#e8b878)}",
    ".fl-all{position:fixed;right:16px;bottom:16px;pointer-events:auto;background:var(--surface-2,#161310);" +
      "color:var(--ink,#cdc4b5);border:1px solid var(--line,rgba(245,235,220,.12));border-radius:999px;" +
      "padding:6px 14px;font:inherit;font-size:12px;cursor:pointer;box-shadow:0 6px 18px rgba(0,0,0,.4)}",
    ".fl-all:hover{border-color:var(--amber,#e8b878);color:var(--amber,#e8b878)}"
  ].join("\n");

  function h(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function send(body) {
    return fetch("/api/first-run/tips", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
    }).catch(function () {});
  }

  function visible(el) {
    if (!el) return null;
    var r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0) ? r : null;
  }

  function mount(dismissed) {
    var open = TIPS.filter(function (t) { return dismissed.indexOf(t.id) === -1; });
    if (!open.length || document.getElementById("aeFirstLook")) return;
    if (!document.getElementById("aeFirstLookCss")) {
      var st = h("style"); st.id = "aeFirstLookCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    var layer = h("div"); layer.id = "aeFirstLook";
    layer.setAttribute("role", "region"); layer.setAttribute("aria-label", "Tips");
    document.body.appendChild(layer);
    var all = h("button", "fl-all", "Close all tips"); all.type = "button"; all.id = "flCloseAll";
    var shown = [];

    function closeAll() {
      layer.remove();
      window.removeEventListener("resize", place);
      send({ dismiss_all: true });
    }

    function close(item) {
      item.box.remove(); item.line.remove();
      shown = shown.filter(function (s) { return s !== item; });
      send({ dismiss: item.tip.id });
      if (!shown.length) { layer.remove(); window.removeEventListener("resize", place); return; }
      place();
    }

    open.forEach(function (tip) {
      var box = h("div", "fl"); box.id = "fl-" + tip.id; box.setAttribute("role", "note");
      box.appendChild(h("b", "", tip.title));
      box.appendChild(h("p", "", tip.text));
      var x = h("button", "fl-x", "×"); x.type = "button";
      x.setAttribute("aria-label", "Close the " + tip.title + " tip");
      box.appendChild(x);
      var item = { tip: tip, box: box, line: h("div", "fl-line") };
      if (tip.action) {
        var act = h("button", "fl-act", tip.action[0]); act.type = "button";
        act.addEventListener("click", tip.action[1]);
        box.appendChild(act);
      }
      x.addEventListener("click", function () { close(item); });
      layer.appendChild(item.line); layer.appendChild(box);
      shown.push(item);
    });
    layer.appendChild(all);
    all.addEventListener("click", closeAll);

    // Each tip sits beside its control: below it when there is room, else to
    // its right, else above. A tip that would cover one already placed moves
    // on (down when below, up otherwise). Lowest controls are placed first so
    // tips for stacked controls keep their order. A thin line joins tip and
    // control.
    function place() {
      var placed = [], W = window.innerWidth, H = window.innerHeight;
      var rows = shown.map(function (item) {
        return { item: item, r: visible(document.querySelector(item.tip.anchor)) };
      });
      rows.forEach(function (row) { row.item.box.style.display = row.item.line.style.display = row.r ? "" : "none"; });
      rows = rows.filter(function (row) { return row.r; });
      rows.sort(function (a, b) { return b.r.top - a.r.top; });
      rows.forEach(function (row) {
        var item = row.item, r = row.r;
        var w = item.box.offsetWidth, hgt = item.box.offsetHeight;
        var cx = r.left + r.width / 2, cy = r.top + r.height / 2;
        var mode = (H - r.bottom >= hgt + 24) ? "below" : (W - r.right >= w + 24) ? "right" : "above";
        var left, top;
        if (mode === "right") {
          left = r.right + 14;
          top = Math.max(8, Math.min(H - hgt - 8, cy - hgt / 2));
        } else {
          left = Math.max(8, Math.min(W - w - 8, cx - w / 2));
          top = mode === "below" ? r.bottom + 14 : r.top - 14 - hgt;
        }
        var moved = true;
        while (moved) {
          moved = false;
          placed.forEach(function (p) {
            if (left < p.left + p.w + 8 && p.left < left + w + 8 && top < p.top + p.h + 8 && p.top < top + hgt + 8) {
              top = mode === "below" ? p.top + p.h + 10 : p.top - hgt - 10;
              moved = true;
            }
          });
        }
        placed.push({ left: left, top: top, w: w, h: hgt });
        item.box.style.left = left + "px"; item.box.style.top = top + "px";
        var ax, ay, bx, by;
        if (mode === "right") {
          ax = r.right; ay = cy; bx = left; by = Math.max(top + 12, Math.min(top + hgt - 12, cy));
        } else {
          ax = cx; ay = mode === "below" ? r.bottom : r.top;
          bx = Math.max(left + 12, Math.min(left + w - 12, cx)); by = mode === "below" ? top : top + hgt;
        }
        var len = Math.sqrt((bx - ax) * (bx - ax) + (by - ay) * (by - ay));
        item.line.style.left = ax + "px"; item.line.style.top = ay + "px";
        item.line.style.width = len + "px";
        item.line.style.transform = "rotate(" + Math.atan2(by - ay, bx - ax) + "rad)";
      });
    }
    place();
    window.addEventListener("resize", place);
    // Controls fill in as the page loads (the Heading dial, the brain label).
    setTimeout(place, 600); setTimeout(place, 2000);
  }

  // After the first-run questions: wait until their overlay has come and gone.
  function afterWelcome(go) {
    fetch("/api/first-run", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (s) {
        if (!s || s.due !== true) return go();
        var seen = false, waited = 0;
        var t = setInterval(function () {
          waited += 400;
          var w = document.getElementById("aeWelcome");
          if (w) seen = true;
          if ((seen && !w) || (!seen && waited > 15000)) { clearInterval(t); go(); }
        }, 400);
      }, go);
  }

  function start() {
    fetch("/api/first-run/tips", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (s) {
        if (!s || s.armed !== true) return;
        afterWelcome(function () { mount(s.dismissed || []); });
      }).catch(function () {});
  }

  window.AeFirstLookMount = mount;
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
