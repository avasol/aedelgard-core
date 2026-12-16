/* STEWARD & DREAMER — the mind's two silent rhythms, on the Memory pillar.
 *
 * Mounted by the Steward & Dreamer door (aedelgard-nav.js, door "rhythms"),
 * the first door under Memory.
 *
 *   the read    GET  /api/scheduler/rhythms   everything drawn here, one dict
 *               (harness/rhythms_panel.py): what each rhythm is and gives, what
 *               it costs, the brief it is sent, its model, its spend, and the
 *               models on offer from the Aedelsten catalogue
 *   the writes  POST /api/scheduler/rhythms   {steward_enabled|dreamer_enabled:
 *               bool} or {steward_model|dreamer_model: id|null}; every write
 *               re-reads the screen from the body's own answer
 *   heartbeat   GET  /api/scheduler           whether the heartbeat is on, its
 *               interval and the intervals on offer; no card without a scheduler
 *               POST /api/scheduler/heartbeat {enabled: bool, interval: minutes};
 *               the card is redrawn from the body's own answer
 *
 * Dream content is never drawn: the body does not send it, and the Dreamer's
 * brief is shown without its thread.
 *
 * A signal script (docs/SPEC_signal_convoy.md section 0): one IIFE, no
 * dependencies, its own CSS on the livery tokens, nothing fetched from
 * another host. The day strip and the two emblems are inline SVG.
 */
(function () {
  "use strict";

  var SVG = "http://www.w3.org/2000/svg";
  var HUE = { steward: "var(--amber)", dreamer: "var(--ok, #9fd29a)" };
  var TAG = { steward: "The bookkeeper", dreamer: "Time of its own" };
  // Hairline emblems, 24x24: a balance for the Steward, a crescent and a thread for the Dreamer.
  var EMBLEM = {
    steward: ["M12 4v16", "M7 20h10", "M5 8h14", "M5 8l-2.5 6a2.5 2.5 0 0 0 5 0L5 8", "M19 8l-2.5 6a2.5 2.5 0 0 0 5 0L19 8"],
    dreamer: ["M15.5 4.5a7.5 7.5 0 1 0 4 12.5A6.5 6.5 0 0 1 15.5 4.5", "M3 20c3-2 5 1 8-1s4-1 6 0"]
  };
  var DAY_FROM = 8, DAY_TO = 22;   // the hours the day strip spans

  var CSS = [
    ".rh{display:flex;flex-direction:column;gap:16px;min-width:0}",
    ".rh p{margin:0 0 8px;color:var(--muted);font-size:13px;line-height:1.55}",
    ".rh-lede{max-width:72ch}",
    ".rh-two{display:grid;grid-template-columns:1fr 1fr;gap:14px;align-items:start}",
    ".rh-card{border-top:2px solid var(--rh-hue)}",
    ".rh-card.off{opacity:.72}",
    ".rh-head{display:flex;align-items:center;gap:12px;margin-bottom:12px}",
    ".rh-emblem{flex:none;width:40px;height:40px;border-radius:10px;border:1px solid var(--rh-hue);display:grid;place-items:center}",
    ".rh-emblem svg{width:24px;height:24px;fill:none;stroke:var(--rh-hue);stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}",
    ".rh-name{font-size:17px;font-weight:600;color:var(--ink-strong);line-height:1.2}",
    ".rh-tag{font-size:12px;color:var(--muted)}",
    ".rh-switch{margin-left:auto;font:inherit;cursor:pointer;height:32px;min-width:64px;padding:0 14px;border-radius:16px;background:transparent;border:1px solid rgba(var(--ink-rgb),.3);color:var(--muted)}",
    ".rh-switch[aria-checked='true']{border-color:var(--rh-hue);color:var(--rh-hue)}",
    ".rh-switch[disabled],.rh-select[disabled]{opacity:.5;cursor:default}",
    ".rh-when{font-size:12px;color:var(--muted);margin:0 0 12px;font-variant-numeric:tabular-nums}",
    ".rh h4{margin:12px 0 4px;font-size:10.5px;font-weight:500;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}",
    ".rh-card p{color:var(--ink)}",
    ".rh-select{font:inherit;font-size:13px;width:100%;height:34px;padding:0 8px;border-radius:8px;background:var(--surface-2);color:var(--ink-strong);border:1px solid var(--line)}",
    ".rh-select option{background:var(--surface-2);color:var(--ink)}",
    ".rh-runs{font-size:12px;color:var(--muted);margin:6px 0 0}",
    ".rh-tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:4px}",
    ".rh-big{font-size:20px;font-weight:600;color:var(--ink-strong);font-variant-numeric:tabular-nums}",
    ".rh-sub{font-size:12px;line-height:1.45;color:var(--muted)}",
    ".rh details{margin-top:12px}",
    ".rh summary{cursor:pointer;font-size:12.5px;color:var(--muted)}",
    ".rh pre{margin:8px 0 0;padding:10px 12px;border-radius:8px;border:1px solid rgba(var(--ink-rgb),.14);white-space:pre-wrap;font-family:var(--mono,ui-monospace,monospace);font-size:12px;line-height:1.5;color:var(--ink);max-height:320px;overflow:auto}",
    ".rh-day{width:100%;height:auto;display:block}",
    ".rh-axis{fill:var(--muted);font-size:10px;font-variant-numeric:tabular-nums}",
    ".rh-rail{stroke:rgba(var(--ink-rgb),.16);stroke-width:1}",
    ".rh-lane{fill:var(--muted);font-size:11px}",
    ".rh-foot{font-size:12px;line-height:1.55;color:var(--muted)}",
    "@media (max-width:900px){.rh-two{grid-template-columns:1fr}}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function s(tag, attrs, text) {
    var e = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function usd(v) {
    var n = Number(v) || 0;
    return "$" + n.toFixed(n !== 0 && n < 10 ? 2 : 0);
  }
  function price(m) {
    return "$" + m.input_per_1m + " in / $" + m.output_per_1m + " out per 1M";
  }
  function slots(times) {            // "10:00/16:00 CET (...)" -> [10, 16] in hours
    return (String(times || "").match(/\d\d:\d\d/g) || []).map(function (t) {
      return Number(t.slice(0, 2)) + Number(t.slice(3)) / 60;
    });
  }
  function when(iso) {               // "2026-11-26T10:00:00+01:00" -> "26 Nov 10:00", as the body wrote it
    var m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d:\d\d)/.exec(String(iso || ""));
    if (!m) return "";
    var mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][Number(m[2]) - 1];
    return Number(m[3]) + " " + mon + " " + m[4];
  }

  // One strip for the working day: a lane per rhythm, a mark per tick.
  function dayStrip(rhythms) {
    var W = 720, L = 86, R = 16, top = 22, lane = 30, H = top + lane * rhythms.length + 8;
    var svg = s("svg", { viewBox: "0 0 " + W + " " + H, "class": "rh-day", role: "img",
                         "aria-label": "When each rhythm ticks during a workday" });
    function x(hour) { return L + (W - L - R) * (hour - DAY_FROM) / (DAY_TO - DAY_FROM); }
    for (var hr = DAY_FROM; hr <= DAY_TO; hr += 2) {
      svg.appendChild(s("line", { x1: x(hr), x2: x(hr), y1: top - 4, y2: H - 6, "class": "rh-rail" }));
      svg.appendChild(s("text", { x: x(hr), y: 11, "text-anchor": "middle", "class": "rh-axis" },
                        (hr < 10 ? "0" : "") + hr + ":00"));
    }
    rhythms.forEach(function (r, i) {
      var y = top + lane * i + lane / 2, hue = HUE[r.key] || "var(--amber)";
      svg.appendChild(s("text", { x: 0, y: y + 4, "class": "rh-lane" }, r.name));
      svg.appendChild(s("line", { x1: L, x2: W - R, y1: y, y2: y, "class": "rh-rail" }));
      slots(r.times).forEach(function (hour) {
        var mark = r.key === "steward"
          ? s("rect", { x: x(hour) - 6, y: y - 6, width: 12, height: 12, rx: 2 })
          : s("circle", { cx: x(hour), cy: y, r: 6.5 });
        mark.setAttribute("style", "fill:" + hue + ";opacity:" + (r.enabled ? ".9" : ".25"));
        svg.appendChild(mark);
      });
    });
    return svg;
  }

  function emblem(key) {
    var box = h("div", "rh-emblem"), svg = s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" });
    (EMBLEM[key] || []).forEach(function (d) { svg.appendChild(s("path", { d: d })); });
    box.appendChild(svg);
    return box;
  }

  function post(body, host) {
    return fetch("/api/scheduler/rhythms", { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify(body) })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function () { return load(host); });
  }

  function rhythmCard(r, d, host) {
    var c = h("div", "mwc-card rh-card" + (r.enabled ? "" : " off"));
    c.id = "rh-" + r.key;
    c.style.setProperty("--rh-hue", HUE[r.key] || "var(--amber)");

    var head = h("div", "rh-head"), names = h("div");
    names.appendChild(h("div", "rh-name", r.name));
    names.appendChild(h("div", "rh-tag", TAG[r.key] || ""));
    var sw = h("button", "rh-switch", r.enabled ? "On" : "Off");
    sw.type = "button"; sw.id = "rhToggle-" + r.key;
    sw.setAttribute("role", "switch");
    sw.setAttribute("aria-checked", r.enabled ? "true" : "false");
    sw.setAttribute("aria-label", r.name + (r.enabled ? " is on" : " is off"));
    sw.addEventListener("click", function () {
      var body = {}; body[r.key + "_enabled"] = !r.enabled;
      sw.disabled = true;
      post(body, host).catch(function () { sw.disabled = false; });
    });
    head.appendChild(emblem(r.key)); head.appendChild(names); head.appendChild(sw);
    c.appendChild(head);

    var at = "workdays at " + (String(r.times || "").match(/\d\d:\d\d/g) || []).join(", ");
    c.appendChild(h("p", "rh-when", r.enabled
      ? (r.next_at ? "Next tick " + when(r.next_at) + " · " : "") + at
      : "Paused · " + at));

    var ex = r.explain || {};
    [["What it does", ex.what], ["What keeping it on gives you", ex.gives], ["What it costs", ex.costs]]
      .forEach(function (row) {
        if (!row[1]) return;
        c.appendChild(h("h4", "", row[0]));
        c.appendChild(h("p", "", row[1]));
      });

    var sent = r.sent;
    if (sent) {
      c.appendChild(h("h4", "", "What it is sent"));
      c.appendChild(h("p", "", "Persona: " + sent.persona + ". Carries: " + (sent.included || []).join(", ") + "." +
        ((sent.left_out || []).length ? " Left out: " + sent.left_out.join(", ") + "." : " Nothing is left out.")));
    }

    c.appendChild(h("h4", "", "Model"));
    var sel = h("select", "rh-select"); sel.id = "rhModel-" + r.key;
    sel.setAttribute("aria-label", "Model for the " + r.name);
    var own = h("option", "", "The brain's own" + (d.brain && d.brain.model ? " (" + d.brain.model + ")" : ""));
    own.value = ""; sel.appendChild(own);
    (d.models || []).forEach(function (m) {
      var o = h("option", "", m.label + " · " + price(m)); o.value = m.id; sel.appendChild(o);
    });
    sel.value = r.model || "";
    sel.addEventListener("change", function () {
      var body = {}; body[r.key + "_model"] = sel.value || null;
      sel.disabled = true;
      post(body, host).catch(function () { sel.disabled = false; sel.value = r.model || ""; });
    });
    c.appendChild(sel);
    c.appendChild(h("p", "rh-runs", "Its ticks run on " + (r.effective_model || "the brain's model") + "."));

    var sp = r.spend || {};
    c.appendChild(h("h4", "", "Spend so far, estimated"));
    var tiles = h("div", "rh-tiles");
    [[usd(sp.usd), "all recorded ticks"], [usd(sp.usd_this_month), "this month"],
     [String(sp.calls || 0), "model calls" + (sp.last ? " · last " + sp.last : "")]]
      .forEach(function (t) {
        var tile = h("div");
        tile.appendChild(h("div", "rh-big", t[0]));
        tile.appendChild(h("div", "rh-sub", t[1]));
        tiles.appendChild(tile);
      });
    c.appendChild(tiles);

    if (r.prompt) {
      var det = h("details"); det.appendChild(h("summary", "", "The brief it is sent at each tick"));
      det.appendChild(h("pre", "", r.prompt));
      c.appendChild(det);
    }
    if (r.key === "dreamer") {         // the dream state and "ask the mind": count and schedule, never content
      var ask = h("button", "tb-btn", "Ask about its dreams"); ask.type = "button";
      ask.setAttribute("data-open-view", "dreams"); ask.style.marginTop = "12px";
      c.appendChild(ask);
    }
    return c;
  }

  // The heartbeat: a check-in the mind starts by itself. One switch, one interval.
  function heartbeatCard(slot, st) {
    slot.textContent = "";
    if (!st || typeof st.heartbeat_enabled !== "boolean") return;
    var on = st.heartbeat_enabled, c = h("div", "mwc-card"), head = h("div", "rh-head"), names = h("div");
    c.id = "rh-heartbeat"; c.style.setProperty("--rh-hue", "var(--amber)");
    names.appendChild(h("div", "rh-name", "Heartbeat"));
    names.appendChild(h("div", "rh-tag", on ? "Every " + st.heartbeat_interval + " minutes" : "Off"));
    var sw = h("button", "rh-switch", on ? "On" : "Off"); sw.type = "button"; sw.id = "rhHeartbeatSwitch";
    sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", on ? "true" : "false");
    sw.setAttribute("aria-label", "Heartbeat is " + (on ? "on" : "off"));
    var sel = h("select", "rh-select"); sel.id = "rhHeartbeatEvery"; sel.setAttribute("aria-label", "Minutes between heartbeats");
    (st.valid_intervals || [st.heartbeat_interval]).forEach(function (m) {
      var o = h("option", "", "Every " + m + " minutes"); o.value = String(m); sel.appendChild(o);
    });
    sel.value = String(st.heartbeat_interval);
    function send(enabled) {
      sw.disabled = sel.disabled = true;
      fetch("/api/scheduler/heartbeat", { method: "POST", headers: { "Content-Type": "application/json" },
                                          body: JSON.stringify({ enabled: enabled, interval: Number(sel.value) }) })
        .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then(function (now) { heartbeatCard(slot, now); })
        .catch(function () { sw.disabled = sel.disabled = false; sel.value = String(st.heartbeat_interval); });
    }
    sw.addEventListener("click", function () { send(!on); });
    sel.addEventListener("change", function () { send(on); });
    head.appendChild(names); head.appendChild(sw);
    c.appendChild(head);
    c.appendChild(h("p", "rh-foot", "A check-in the mind starts by itself at this interval" +
      (stewardDreamer() ? ", apart from the Steward and the Dreamer. " : ". ") +
      "The goodnight at 21:00 switches it off."));
    c.appendChild(sel);
    slot.appendChild(c);
  }

  function draw(host, d) {
    host.textContent = "";
    var rhythms = (d && d.rhythms) || [];
    if (!rhythms.length) {
      host.appendChild(h("p", "mwc-note", "The body did not report its rhythms."));
      return;
    }
    host.appendChild(h("p", "rh-lede",
      "Between conversations the mind keeps two rhythms of its own. The Steward keeps the books. " +
      "The Dreamer has time to think. Both are optional and silent: each can be switched off here, " +
      "and each can run on its own model."));

    var day = h("div", "mwc-card");
    day.appendChild(h("div", "mwc-eyebrow", "A workday"));
    day.appendChild(dayStrip(rhythms));
    host.appendChild(day);

    var two = h("div", "rh-two");
    rhythms.forEach(function (r) { two.appendChild(rhythmCard(r, d, host)); });
    host.appendChild(two);

    var beat = h("div"); host.appendChild(beat);
    fetch("/api/scheduler").then(function (r) { return r.ok ? r.json() : null; })
      .then(function (st) { heartbeatCard(beat, st); }).catch(function () {});

    var foot = h("div", "mwc-card");
    foot.appendChild(h("div", "mwc-eyebrow", "How to read this"));
    if (d.other_providers_note) foot.appendChild(h("p", "rh-foot", d.other_providers_note));
    foot.appendChild(h("p", "rh-foot",
      "Spend is an estimate at Aedelsten list prices" +
      (d.catalogue_updated_at ? " (catalogue of " + String(d.catalogue_updated_at).slice(0, 10) + ")" : "") +
      ". These ticks are also counted in the main-brain figures on Brain & Drone; this is the same " +
      "spend, shown per rhythm. What the Dreamer thinks is never shown on this page."));
    host.appendChild(foot);
  }

  function load(host) {
    return fetch("/api/scheduler/rhythms")
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (d) { draw(host, d); });
  }

  // Steward & Dreamer switched off (chat.html's rhythms door carries no data-steward-dreamer):
  // this door shows the heartbeat alone.
  function stewardDreamer() {
    return !!document.querySelector("[data-steward-dreamer=on]");
  }

  function mount(host) {
    if (!host) return;
    if (!document.getElementById("aeRhythmsCss")) {
      var st = h("style"); st.id = "aeRhythmsCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    if (!stewardDreamer()) {
      host.appendChild(h("h2", "mwc-title", "Heartbeat"));
      var only = h("div", "rh"); only.id = "aeRhythmsView"; host.appendChild(only);
      var beat = h("div"); only.appendChild(beat);
      fetch("/api/scheduler").then(function (r) { return r.ok ? r.json() : null; })
        .then(function (s) { heartbeatCard(beat, s); }).catch(function () {});
      return;
    }
    host.appendChild(h("h2", "mwc-title", "Steward & Dreamer"));
    var root = h("div", "rh"); root.id = "aeRhythmsView";
    root.appendChild(h("p", "mwc-note", "Reading the rhythms…"));
    host.appendChild(root);
    load(root).catch(function () { root.textContent = "The body did not answer."; });
  }

  window.AeRhythmsMount = mount;
})();
