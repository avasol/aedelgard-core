/**
 * THE BACKGROUND SIGNAL — the Steward and the Dreamer, apart from the conversation.
 *
 * The body runs two rhythms on its own: the Steward keeps the books and the
 * Dreamer reflects. Their turns are silent and are not chat, so they do not
 * belong in the lead chip or the brain pill. This file gives them their own
 * place in the shell:
 *
 *   - a chip that names the rhythm for as long as it runs, with its own Stop;
 *   - a toast when one starts and when one finishes, which opens Memory.
 *
 * It reads `background` from the activity signal: [{channel, name, turn_id}]
 * (harness/background_turns.py). While the pulse stream is alive it listens to
 * 'ae:pulse' and asks nothing; when the stream is down it asks /api/activity on
 * the page's own cadence. Stop posts that one turn to /api/chat/halt.
 *
 * It says that a rhythm ran, never what it thought: a dream's content is not
 * shown here. A rhythm already running when the page opens gets its chip but
 * no "started" toast, and no running time, because the page did not see it start.
 */
(function () {
  "use strict";
  if (window.AeBackgroundSignal) return;

  var POLL_MS = 2500, TOAST_MS = 7000;
  var ICONS = {
    steward: "M9 4h6v3H9zM7 5.5H5.5v15h13v-15H17M9 13l2 2 4-4",
    reflection: "M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"
  };
  var DOING = { steward: "Keeping the books in the background.", reflection: "Reflecting in the background." };
  var running = {};          // turn_id -> {b, since, node, stopped}
  var first = true, host = null;

  var css = document.createElement("style");
  css.textContent =
    "#aeBackground{position:fixed;right:16px;bottom:96px;z-index:60;display:flex;flex-direction:column;align-items:flex-end;gap:8px;max-width:min(340px,calc(100vw - 32px));pointer-events:none}" +
    "#aeBackground>*{pointer-events:auto}" +
    ".bg-chip,.bg-toast{display:flex;align-items:center;gap:10px;font:inherit;font-size:.8rem;line-height:1.3;color:inherit;border:1px solid var(--line);background:var(--surface-2);box-shadow:0 6px 20px rgba(0,0,0,.18)}" +
    ".bg-chip{border-radius:999px;padding:5px 6px 5px 12px}" +
    ".bg-toast{border-radius:12px;padding:10px 14px;text-align:left;cursor:pointer;border-color:rgba(var(--amber-rgb),.45);animation:bg-in .2s ease-out}" +
    ".bg-toast:hover{border-color:rgba(var(--amber-rgb),.8)}" +
    ".bg-toast small{display:block;color:var(--muted);font-size:.74rem}" +
    ".bg-ico{width:16px;height:16px;flex:none;fill:none;stroke:rgb(var(--amber-rgb));stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}" +
    ".bg-chip .bg-ico{animation:bg-breathe 2.4s ease-in-out infinite}" +
    ".bg-when{color:var(--muted)}" +
    ".bg-stop{font:inherit;font-size:.74rem;color:inherit;background:var(--surface-3);border:1px solid var(--line);border-radius:999px;padding:2px 10px;cursor:pointer}" +
    ".bg-stop:hover:not(:disabled){border-color:var(--bad);color:var(--bad)}" +
    ".bg-stop:disabled{opacity:.6;cursor:default}" +
    "@keyframes bg-in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}" +
    "@keyframes bg-breathe{50%{opacity:.35}}" +
    "@media (prefers-reduced-motion:reduce){.bg-toast,.bg-chip .bg-ico{animation:none}}";
  document.head.appendChild(css);

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function icon(channel) {
    var ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), p = document.createElementNS(ns, "path");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", "bg-ico");
    svg.setAttribute("aria-hidden", "true");
    p.setAttribute("d", ICONS[channel] || ICONS.steward);
    svg.appendChild(p);
    return svg;
  }

  function ran(ms) {
    var m = Math.round(ms / 60000);
    return m < 1 ? "under a minute" : m + " min";
  }

  function ensureHost() {
    if (host) return host;
    host = el("div");
    host.id = "aeBackground";
    host.setAttribute("aria-live", "polite");
    document.body.appendChild(host);
    return host;
  }

  function openMemory() {
    var tab = document.querySelector('#triadTabs [data-pillar="memory"]');
    if (tab) tab.click();
  }

  function toast(channel, title, detail) {
    var t = el("button", "bg-toast"), words = el("span");
    t.type = "button";
    t.title = "Open Memory";
    words.appendChild(el("strong", null, title));
    if (detail) words.appendChild(el("small", null, detail));
    t.appendChild(icon(channel));
    t.appendChild(words);
    t.addEventListener("click", function () { t.remove(); openMemory(); });
    ensureHost().appendChild(t);
    setTimeout(function () { t.remove(); }, TOAST_MS);
  }

  function stop(entry, btn, label) {
    btn.disabled = true;
    label.textContent = entry.b.name + " · Stopping…";
    entry.stopped = true;
    fetch("/api/chat/halt", { method: "POST", headers: { "Content-Type": "application/json" },
                              body: JSON.stringify({ turn_id: entry.b.turn_id }) })
      .then(function (r) { if (!r.ok) throw new Error("halt " + r.status); })
      .catch(function () {                       // the halt did not land: say so, and let them try again
        entry.stopped = false;
        btn.disabled = false;
        label.textContent = entry.b.name + " at work";
      });
  }

  function chip(entry) {
    var c = el("div", "bg-chip"), label = el("span", null, entry.b.name + " at work");
    var when = el("span", "bg-when"), btn = el("button", "bg-stop", "Stop");
    c.setAttribute("data-channel", entry.b.channel);
    btn.type = "button";
    btn.setAttribute("aria-label", "Stop the " + entry.b.name);
    btn.addEventListener("click", function () { stop(entry, btn, label); });
    c.appendChild(icon(entry.b.channel));
    c.appendChild(label);
    c.appendChild(when);
    c.appendChild(btn);
    entry.when = when;
    return c;
  }

  function hear(activity) {
    if (!activity) return;
    var list = activity.background || [], now = Date.now(), live = {}, i, b, id, e;
    ensureHost();
    for (i = 0; i < list.length; i++) {
      b = list[i];
      if (!b || !b.turn_id) continue;
      live[b.turn_id] = true;
      e = running[b.turn_id];
      if (!e) {
        e = running[b.turn_id] = { b: b, since: first ? null : now, stopped: false };
        e.node = chip(e);
        host.insertBefore(e.node, host.firstChild);
        if (!first) toast(b.channel, b.name + " started", DOING[b.channel] || "");
      } else if (e.since && now - e.since >= 60000) {
        e.when.textContent = "· " + ran(now - e.since);
      }
    }
    for (id in running) {
      if (!Object.prototype.hasOwnProperty.call(running, id) || live[id]) continue;
      e = running[id];
      e.node.remove();
      toast(e.b.channel, e.b.name + (e.stopped ? " stopped" : " finished"), e.since ? "Ran for " + ran(now - e.since) + "." : "");
      delete running[id];
    }
    first = false;
  }

  window.addEventListener("ae:pulse", function (ev) { hear((ev.detail || {}).activity); });
  function poll() {
    if (window.AE_PULSE_LIVE === true) return;            // the pulse already carries activity
    fetch("/api/activity").then(function (r) { return r.ok ? r.json() : null; }).then(hear).catch(function () {});
  }
  poll();
  setInterval(poll, POLL_MS);

  window.AeBackgroundSignal = { hear: hear };
})();
