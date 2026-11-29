/**
 * THE CALL IN HAND — what the mind is doing right now, when that is a wait or
 * a walk through the palace (harness/tool_signals.py).
 *
 * The harness reads both from the tool call itself: a timer in a shell command
 * (how long, if the command line says; the shell's own kill budget always),
 * and a palace act (which act, which wing and room, and afterwards how many
 * drawers came back from where). This file draws them twice:
 *
 *   in the bar    a chip after the lead chip, with a ring that fills. A wait
 *                 counts down; an open-ended one counts up against the budget.
 *   in the chat   the running step gains a bar for a wait, and for a palace
 *                 act the rooms it touched, lit by how many drawers answered.
 *
 * It hears the chat's own events ('ae:tool') and, for a page that was not
 * listening when the call began, the pulse ('ae:pulse', key "now"). It asks
 * the body nothing and shows nothing the harness did not report.
 */
(function () {
  "use strict";
  if (document.getElementById("sigNow")) return;
  var lead = document.getElementById("sigLead");
  if (!lead) return;

  var CSS = [
    "body.maya-shell #sigNow{order:1;display:inline-flex;align-items:center;gap:7px;flex:0 1 auto;min-width:0;max-width:360px;",
    "height:34px;box-sizing:border-box;padding:0 10px;white-space:nowrap;font:500 12.5px/32px var(--sans)}",
    "body.maya-shell #sigNow[hidden]{display:none}",
    "#sigNow svg{flex:none;width:18px;height:18px;transform:rotate(-90deg)}",
    "#sigNow circle{fill:none;stroke-width:3}",
    "#sigNow .trk{stroke:rgba(var(--ink-rgb),.16)}",
    "#sigNow .arc{stroke:var(--amber);stroke-linecap:round;transition:stroke-dashoffset 1s linear}",
    "#sigNow[data-kind='palace'] .arc{animation:nowTurn 1.6s linear infinite}",
    "#sigNow[data-kind='palace'][data-done] .arc{animation:none}",
    "#sigNow .sig-text{overflow:hidden;text-overflow:ellipsis}",
    "@keyframes nowTurn{to{stroke-dashoffset:-50.3}}",
    ".now-strip{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 2px 22px;font:500 11.5px/1.3 var(--sans);color:var(--muted)}",
    ".now-strip{display:inline-flex;vertical-align:middle;align-items:center}",
    ".now-bar{flex:0 0 220px;width:220px;height:4px;border-radius:2px;background:rgba(var(--ink-rgb),.12);overflow:hidden}",
    ".now-bar i{display:block;height:100%;width:0;background:var(--amber);transition:width 1s linear}",
    ".now-room{display:inline-flex;align-items:center;gap:6px;padding:3px 8px;border:1px solid var(--line);border-radius:6px}",
    ".now-room.lit{border-color:rgba(var(--amber-rgb),.55);color:var(--ink-strong);animation:nowLit .7s ease-out}",
    ".now-room b{display:inline-flex;gap:2px}",
    ".now-room b i{width:4px;height:10px;border-radius:1px;background:var(--amber)}",
    "@keyframes nowLit{from{background:rgba(var(--amber-rgb),.28)}to{background:transparent}}",
    "@media (prefers-reduced-motion:reduce){#sigNow .arc,.now-bar i{transition:none}#sigNow[data-kind='palace'] .arc,.now-room.lit{animation:none}}",
    "@media (max-width:640px){body.maya-shell #sigNow{order:3;max-width:230px}}"
  ].join("");
  var style = document.createElement("style");
  style.textContent = CSS;
  document.head.appendChild(style);

  var C = 50.3;                                   // the ring's circumference (r = 8)
  var chip = document.createElement("button");
  chip.type = "button"; chip.id = "sigNow"; chip.className = "sig-chip"; chip.hidden = true;
  chip.setAttribute("aria-live", "polite");
  chip.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><circle class="trk" cx="10" cy="10" r="8"/>' +
    '<circle class="arc" cx="10" cy="10" r="8" stroke-dasharray="' + C + '" stroke-dashoffset="' + C + '"/></svg>' +
    '<span class="sig-text"></span>';
  lead.parentNode.insertBefore(chip, lead.nextSibling);
  var arc = chip.querySelector(".arc"), label = chip.querySelector(".sig-text");
  chip.addEventListener("click", function () {
    if (chip.dataset.kind !== "palace") return;
    var tab = document.querySelector('.triad-tab[data-pillar="memory"]'); if (tab) tab.click();
    var d = document.querySelector('#mayaSidebar [data-door="palace"]'); if (d) d.click();
  });

  var cur = null;          // {id, kind, wait|palace, t0 (page clock, ms), step, pulse}
  var tick = 0, fade = 0;

  function clock(s) {
    s = Math.max(0, Math.round(s));
    var m = Math.floor(s / 60), r = s % 60;
    return (m >= 60 ? Math.floor(m / 60) + ":" + (m % 60 < 10 ? "0" : "") + (m % 60) : String(m)) + ":" + (r < 10 ? "0" : "") + r;
  }
  function place(p) { return p.wing ? p.wing + (p.room ? " / " + p.room : "") : "the palace"; }
  var DOING = { search: "searching", add: "filing in", supersede: "replacing a drawer in", retire: "retiring a drawer in",
    link: "linking in", unlink: "unlinking in", graph: "reading the graph of", diary_write: "writing the diary of",
    diary_read: "reading the diary of", wake: "waking in", survey: "surveying" };
  var DONE = { add: "filed in", supersede: "replaced in", retire: "retired in", link: "linked in", unlink: "unlinked in",
    graph: "graph read in", diary_write: "diary written in", diary_read: "diary read in", wake: "woke in", survey: "surveyed" };

  function show(kind, text, title, fraction) {
    chip.hidden = false; chip.dataset.kind = kind; chip.dataset.text = text;
    label.textContent = text; chip.title = title || ""; chip.setAttribute("aria-label", title || text);
    if (fraction != null) arc.setAttribute("stroke-dashoffset", String(C * (1 - Math.max(0, Math.min(1, fraction)))));
  }
  function hide() {
    clearInterval(tick); clearTimeout(fade); tick = fade = 0; cur = null;
    chip.hidden = true; chip.removeAttribute("data-done");
  }

  function paintWait() {
    var w = cur.wait, el = (Date.now() - cur.t0) / 1000, text, frac;
    var stops = "The shell stops this command at " + clock(w.budget) + ".";
    if (w.kind === "exact") {
      text = el <= w.seconds ? "Waiting · " + clock(w.seconds - el) + " left" : "Waiting · " + clock(el - w.seconds) + " over";
      frac = el / w.seconds;
    } else if (w.kind === "at_least") {
      text = "Waiting · at least " + clock(w.seconds) + " · " + clock(el) + " so far";
      frac = el / w.budget;
    } else if (w.kind === "budget") {
      text = "Running · " + clock(el) + " / " + clock(w.budget);
      frac = el / w.budget;
    } else {
      text = "Waiting on a condition · " + clock(el) + " · stops at " + clock(w.budget);
      frac = el / w.budget;
    }
    show("wait", text, (w.kind === "exact" ? "A timer of " + clock(w.seconds) + ". " : "") +
      (w.kind === "budget" ? "Command running with a " + clock(w.budget) + " timeout. " : "") + stops, frac);
    if (cur.bar) cur.bar.style.width = (100 * Math.max(0, Math.min(1, frac))) + "%";
  }

  function strip(step) {
    if (!step) return null;
    var s = step.querySelector(".now-strip");
    // inside the summary: a step is closed by default, and this must be seen without opening it
    if (!s) { s = document.createElement("div"); s.className = "now-strip"; (step.querySelector("summary") || step).appendChild(s); }
    return s;
  }
  function room(parent, text, n) {
    var r = document.createElement("span"); r.className = "now-room" + (n ? " lit" : "");
    r.appendChild(document.createTextNode(text));
    if (n) {
      var b = document.createElement("b"), i;
      for (i = 0; i < Math.min(n, 12); i++) b.appendChild(document.createElement("i"));
      r.appendChild(b); r.appendChild(document.createTextNode(String(n)));
    }
    parent.appendChild(r); return r;
  }

  function begin(sig, id, elapsed, step, fromPulse) {
    hide();
    cur = { id: id, t0: Date.now() - (elapsed || 0) * 1000, step: step || null, pulse: !!fromPulse };
    var s = strip(cur.step);
    if (sig.wait) {
      cur.kind = "wait"; cur.wait = sig.wait;
      if (s) { var bar = document.createElement("div"); bar.className = "now-bar"; cur.bar = document.createElement("i"); bar.appendChild(cur.bar); s.appendChild(bar); }
      paintWait(); tick = setInterval(paintWait, 1000);
    } else {
      cur.kind = "palace"; cur.palace = sig.palace;
      arc.setAttribute("stroke-dashoffset", String(C * 0.7));
      show("palace", "Palace · " + (DOING[sig.palace.act] || "in") + " " + place(sig.palace), "The mind is in the palace.");
      if (s) cur.room = room(s, place(sig.palace), 0);
    }
  }

  function end(ev) {
    if (!cur) return;
    if (cur.kind === "wait") {
      var el = (Date.now() - cur.t0) / 1000, s = strip(cur.step);
      if (s) { s.textContent = ""; s.appendChild(document.createTextNode(
        (cur.wait && cur.wait.kind === "budget" ? "ran " : "waited ") + clock(el))); }
      return hide();
    }
    var p = (ev && ev.palace) || {}, was = cur.palace, text, st = strip(cur.step);
    if (p.ok === false) text = "Palace · " + (was.act === "search" ? "the search" : "that") + " failed";
    else if (was.act === "search" && p.hits != null) {
      text = p.hits ? "Palace · " + p.hits + (p.hits === 1 ? " drawer from " : " drawers from ") +
        p.rooms.length + (p.rooms.length === 1 ? " room" : " rooms") : "Palace · nothing found";
      if (st) { st.textContent = ""; (p.rooms || []).forEach(function (r) { room(st, r.wing + " / " + r.room, r.n); });
        if (!p.hits) st.appendChild(document.createTextNode("no drawer answered")); }
    } else {
      text = "Palace · " + (DONE[was.act] || "done in") + " " + place(was);
      if (cur.room && p.ok !== false) cur.room.classList.add("lit");
    }
    if (p.ok === false && st) { st.textContent = ""; st.appendChild(document.createTextNode("the palace did not do it")); }
    chip.setAttribute("data-done", "1");
    show("palace", text, text, 1);
    var hold = Number(window.AE_NOW_MS); clearTimeout(fade);
    fade = setTimeout(hide, isFinite(hold) && hold >= 0 ? hold : 5000);
    cur.ended = true;
  }

  window.addEventListener("ae:tool", function (e) {
    var ev = e && e.detail;
    if (!ev || typeof ev !== "object") return;
    if (ev.type === "tool_start") {
      if (!ev.wait && !ev.palace) { if (cur && !cur.ended) hide(); return; }
      setTimeout(function () {                    // the chat adds its step right after it speaks
        var steps = document.querySelectorAll("details.step"), step = steps.length ? steps[steps.length - 1] : null;
        begin(ev, ev.id || null, 0, step && step.querySelector(".spin") ? step : null, false);
      }, 0);
    } else if (ev.type === "tool_done") {
      setTimeout(function () { if (cur && !cur.ended) end(ev); }, 0);
    }
  });

  window.addEventListener("ae:pulse", function (e) {
    var d = e && e.detail;
    if (!d || !Object.prototype.hasOwnProperty.call(d, "now")) return;
    var now = d.now;
    if (now && typeof now === "object" && (now.wait || now.palace)) {
      if (cur && !cur.ended) { cur.pulse = true; return; }        // already drawn from the chat's own events
      begin(now, now.id, Math.max(0, (now.at || 0) - (now.started || 0)), null, true);
    } else if (cur && cur.pulse && !cur.ended) {
      hide();                                                     // the body says the call is over
    }
  });
})();
