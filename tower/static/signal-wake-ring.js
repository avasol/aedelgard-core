/**
 * THE WAKE RING — a countdown instrument for her own wake and for a restart.
 *
 * Fed by prompt-buffer.js, which tells every poll of GET /api/chat/buffer as an
 * 'ae:harness-clock' event ({wake, down, offline, back}; harness/wake_hold.py
 * status is ``wake``). Nothing here polls or calls a model.
 *
 *   wake due      a ring that drains to the second the wake fires (shown from
 *                 five minutes out; amber once the operator is held, the last
 *                 90 s), then spins while her turn runs.
 *   drones        a dashed ring: the wake waits on N drones to report.
 *   restart       the body does not answer: a ring that fills toward how long
 *                 this body's restarts usually take (learned on this browser,
 *                 90 s until it has seen one), then says it is taking longer.
 *                 Prompts written meanwhile are counted; they reach the buffer
 *                 the moment the body is back.
 *
 * Harness furniture docked above the composer, beside the held-thought tray;
 * never a pill in the conversation. Livery tokens only. Loaded like every other
 * signal-<name>.js (tower/next_ui.py), so chat.html is untouched. Every string
 * lands through textContent.
 */
(function () {
  "use strict";
  if (document.getElementById("wakeRing")) return;

  var SHOW_S = 300;                 // a timed wake shows from five minutes out
  var R = 15, C = 2 * Math.PI * R;
  var KEY = "ae.restartMs";
  var clock = null;                 // {wake, down, offline, at}
  var dock = null, arc = null, num = null, tag = null, sub = null, tick = null;

  function css() {
    var s = document.createElement("style");
    s.textContent =
      "#wakeRing{--wr-c:var(--amber,#e0a53a);--wr-rgb:var(--amber-rgb,224,165,58);display:flex;align-items:center;gap:12px;" +
      "box-sizing:border-box;width:calc(100% - 36px);max-width:calc(var(--col-max,1160px) - 2 * var(--col-pad,22px));" +
      "margin:0 auto 8px;padding:6px 12px;border:1px solid rgba(var(--wr-rgb),.35);border-radius:4px;" +
      "background:var(--surface-3,#171b22);font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--ink-dim,#9aa3b2)}" +
      "#wakeRing[hidden]{display:none}" +
      "#wakeRing[data-mode=far]{--wr-c:var(--ok,#7fb77e);--wr-rgb:var(--ok-rgb,127,183,126)}" +
      "#wakeRing[data-mode=restart]{--wr-c:var(--warn,#d8a24a);--wr-rgb:var(--warn-rgb,216,162,74)}" +
      "#wakeRing[data-mode=late]{--wr-c:var(--bad,#e07a6a);--wr-rgb:var(--bad-rgb,224,122,106)}" +
      "#wakeRing svg{flex:none;width:42px;height:42px;filter:drop-shadow(0 0 6px rgba(var(--wr-rgb),.45))}" +
      "#wakeRing .wr-bed{fill:none;stroke:rgba(var(--wr-rgb),.16);stroke-width:3.5}" +
      "#wakeRing .wr-arc{fill:none;stroke:var(--wr-c);stroke-width:3.5;stroke-linecap:round;" +
      "transform:rotate(-90deg);transform-origin:50% 50%;transition:stroke-dashoffset .25s linear}" +
      "#wakeRing[data-mode=turn] .wr-arc{animation:wrSpin 1.1s linear infinite;transform-origin:50% 50%}" +
      "#wakeRing[data-mode=drones] .wr-arc{stroke-dasharray:3 4 !important;animation:wrSpin 6s linear infinite}" +
      "@keyframes wrSpin{from{transform:rotate(-90deg)}to{transform:rotate(270deg)}}" +
      "#wakeRing .wr-num{fill:var(--ink-strong,#eee);font:600 9.5px 'JetBrains Mono',monospace;text-anchor:middle;dominant-baseline:central}" +
      "#wakeRing .wr-txt{display:flex;flex-direction:column;gap:2px;min-width:0}" +
      "#wakeRing .wr-tag{color:var(--wr-c);text-transform:uppercase;letter-spacing:.08em;font-weight:500}" +
      "@media (prefers-reduced-motion:reduce){#wakeRing .wr-arc{animation:none!important;transition:none}}";
    document.head.appendChild(s);
  }

  function svg(tagName, attrs) {
    var e = document.createElementNS("http://www.w3.org/2000/svg", tagName);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    return e;
  }

  function mount() {
    if (dock) return dock;
    var composer = document.querySelector(".chatcol .composer");
    if (!composer) return null;
    css();
    dock = document.createElement("section");
    dock.id = "wakeRing";
    dock.hidden = true;
    dock.setAttribute("role", "timer");
    dock.setAttribute("aria-label", "Harness: wake and restart countdown");
    var ring = svg("svg", { viewBox: "0 0 40 40", "aria-hidden": "true" });
    ring.appendChild(svg("circle", { "class": "wr-bed", cx: 20, cy: 20, r: R }));
    arc = svg("circle", { "class": "wr-arc", cx: 20, cy: 20, r: R, "stroke-dasharray": C.toFixed(2) });
    ring.appendChild(arc);
    num = svg("text", { "class": "wr-num", x: 20, y: 20 });
    ring.appendChild(num);
    dock.appendChild(ring);
    var txt = document.createElement("div");
    txt.className = "wr-txt";
    tag = document.createElement("span"); tag.className = "wr-tag";
    sub = document.createElement("span"); sub.className = "wr-sub";
    txt.appendChild(tag); txt.appendChild(sub);
    dock.appendChild(txt);
    var tray = document.getElementById("heldTray");
    var before = tray && tray.parentNode === composer.parentNode ? tray : composer;
    composer.parentNode.insertBefore(dock, before);
    return dock;
  }

  function mmss(s) {
    s = Math.max(0, Math.ceil(s));   // rounded up, like every other countdown in the Tower
    return s < 60 ? s + "s" : Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
  }
  function usual() {
    var v = Number(localStorage.getItem(KEY));
    return v > 5000 && v < 900000 ? v : 90000;
  }
  function learn(ms) {
    if (!(ms > 3000 && ms < 900000)) return;
    try { localStorage.setItem(KEY, String(Math.round((usual() + ms) / 2))); } catch (e) {}
  }
  function plural(n, w) { return n + " " + w + (n === 1 ? "" : "s"); }

  function paint(mode, frac, center, label, line) {
    if (!mount()) return;
    dock.hidden = false;
    dock.setAttribute("data-mode", mode);
    var f = Math.max(0, Math.min(1, frac));
    arc.setAttribute("stroke-dashoffset", (C * (1 - f)).toFixed(2));
    num.textContent = center;
    tag.textContent = label;
    sub.textContent = line;
  }

  function draw() {
    if (!clock) return;
    var now = Date.now();
    if (clock.down) {
      var gone = (now - clock.down) / 1000, want = usual() / 1000;
      var late = gone > want;
      var held = clock.offline ? " · " + plural(clock.offline, "message") + " kept here, sent when it is back" : "";
      paint(late ? "late" : "restart", late ? 1 : gone / want, mmss(gone), "Restart",
            (late ? "Taking longer than its usual " + mmss(want) : "Back in about " + mmss(want - gone)) + held);
      return;
    }
    var w = clock.wake || {};
    var kind = w.kind || "Wake";
    if (w.phase === "turn" || w.phase === "firing") {
      paint("turn", 0.28, "…", kind + (w.phase === "firing" ? " starting" : " turn"),
            "Your messages are held and sent as one when it ends.");
      return;
    }
    if (w.phase === "idle_wait") {
      paint("drones", 1, "…", kind + " waits for the current turn",
            "It fires once that turn ends. Your messages go through meanwhile.");
      return;
    }
    if (w.phase === "drones") {
      paint("drones", 1, String(w.drones || 0), kind + " waits on drones",
            plural(w.drones || 0, "drone") + " still out. It fires once they report.");
      return;
    }
    var left = w.phase === "due" ? w.seconds : w.next_s;
    if (left == null || left > SHOW_S) { if (dock) dock.hidden = true; return; }
    left = Math.max(0, left - (now - clock.at) / 1000);
    var win = w.window_s || 90, holding = left <= win;
    paint(holding ? "due" : "far", holding ? left / win : left / SHOW_S, mmss(left), kind + " in " + mmss(left),
          holding ? "Holding your messages until her turn ends." : "Messages go straight through until the last " + mmss(win) + ".");
  }

  document.addEventListener("ae:harness-clock", function (e) {
    var d = e.detail || {};
    if (d.back) learn(d.back);
    clock = { wake: d.wake, down: d.down, offline: d.offline || 0, at: Date.now() };
    draw();
    if (!tick) tick = setInterval(draw, 250);
  });
})();
