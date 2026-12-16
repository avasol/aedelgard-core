/* YOUR MIND — who it is, what it is told, what it can do, what it has learned.
 *
 * Mounted by the Identity & Soul door (aedelgard-nav.js, door "your_mind").
 * Five sections, each read from the body and each loading on its own:
 *
 *   Identity & voice   GET  /api/next-ui/live      the soul's own words, read only;
 *                                                  changed through the soul picker
 *   Prompt             GET  /api/prompt/anatomy    each layer's share of the prompt,
 *                                                  read only; switched in Prompt Studio
 *   Skills             GET  /api/lodge             every skill, with an emblem picked
 *                      POST /api/lodge/bench       from its name; in or out of the prompt
 *                      POST /api/lodge/remove      set aside into skills/_removed/
 *   Lessons            GET  /api/scars             the scars this mind carries
 *                      POST /api/scars/retire      retire one
 *   Files              GET  /api/mind/files        soul and config, and daily memory;
 *                      GET  /api/mind/file         one file's text, read only
 *
 * A write is never one click: removing and retiring ask first, in the row.
 * Every write redraws its section from the body's own answer. Dreams and the
 * Steward are not here; they live under Memory (signal-rhythms.js).
 *
 * A signal script (docs/SPEC_signal_convoy.md section 0): one IIFE, no
 * dependencies, its own CSS on the livery tokens, nothing fetched from
 * another host. Every emblem is inline SVG.
 */
(function () {
  "use strict";

  var SVG = "http://www.w3.org/2000/svg";
  // Hairline emblems, 24x24. "c x y r" is a circle; anything else is a path.
  var ICON = {
    soul: ["c 12 8 4", "M4.5 20.5a7.5 7.5 0 0 1 15 0"],
    layers: ["M12 3l9 4.5-9 4.5-9-4.5z", "M3 12l9 4.5 9-4.5", "M3 16.5L12 21l9-4.5"],
    book: ["M12 6.5c-2-1.5-5-2-8-1.5v13c3-.5 6 0 8 1.5 2-1.5 5-2 8-1.5V5c-3-.5-6 0-8 1.5z", "M12 6.5v13"],
    scar: ["M5 19L19 5", "M6.5 13.5l4 4", "M10 10l4 4", "M13.5 6.5l4 4"],
    moon: ["M15.5 4.5a7.5 7.5 0 1 0 4 12.5A6.5 6.5 0 0 1 15.5 4.5", "M3 20c3-2 5 1 8-1s4-1 6 0"],
    trash: ["M5 7h14", "M10 7V4.5h4V7", "M7 7l.8 12.5h8.4L17 7", "M10.5 11v5", "M13.5 11v5"],
    lock: ["M6.5 10.5h11a1.5 1.5 0 0 1 1.5 1.5v6.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 18.5V12a1.5 1.5 0 0 1 1.5-1.5z", "M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"],
    check: ["M8 5H6.5A1.5 1.5 0 0 0 5 6.5v13A1.5 1.5 0 0 0 6.5 21h11a1.5 1.5 0 0 0 1.5-1.5v-13A1.5 1.5 0 0 0 17.5 5H16", "M9 3.5h6v3H9z", "M9 13.5l2.2 2.2 4.3-4.7"],
    blueprint: ["M3 4h7v5H3z", "M14 4h7v5h-7z", "M14 15h7v5h-7z", "M10 6.5h4", "M6.5 9v8.5H14"],
    window: ["M5 5h14a1.5 1.5 0 0 1 1.5 1.5v11A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5v-11A1.5 1.5 0 0 1 5 5z", "M3.5 9h17", "M9 9v10"],
    cloud: ["M7 18.5a4.5 4.5 0 0 1-.6-8.96 6 6 0 0 1 11.5 1.5 3.75 3.75 0 0 1-.65 7.46z"],
    key: ["c 8 16 4", "M10.8 13.2L19.5 4.5", "M15.5 8.5L18 11", "M18 6l2 2"],
    branch: ["c 6 5 2.2", "c 6 19 2.2", "c 18 8 2.2", "M6 7.2v9.6", "M18 10.2c0 5-12 2-12 6.6"],
    drone: ["M7 8h10a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-6a2 2 0 0 1 2-2z", "M12 8V4.5", "M9 13h.01", "M15 13h.01", "M2.5 12v3", "M21.5 12v3"],
    chat: ["M4.5 5.5h15V16h-8L7 19.5V16H4.5z"],
    db: ["M5 6.5C5 5.1 8.1 4 12 4s7 1.1 7 2.5S15.9 9 12 9 5 7.9 5 6.5z", "M5 6.5v11c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-11", "M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5"],
    doc: ["M7 3.5h7l4 4V20.5H7z", "M14 3.5v4h4", "M9.5 12h6", "M9.5 15.5h6"],
    image: ["M4.5 5.5h15v13h-15z", "c 9 10 1.5", "M4.5 16l4.5-4 3.5 3 2.5-2 4.5 4"],
    search: ["c 10.5 10.5 6", "M15 15l5 5"],
    terminal: ["M4.5 5h15v14h-15z", "M8 10l3 2.5L8 15", "M12.5 15H16"],
    coin: ["c 12 12 8.5", "M14.5 9.2C14 8.4 13.1 8 12 8c-1.5 0-2.6.8-2.6 2s1 1.7 2.6 2 2.6.8 2.6 2-1.1 2-2.6 2c-1.1 0-2-.4-2.5-1.2", "M12 6.5V8", "M12 16v1.5"],
    clock: ["c 12 12 8.5", "M12 7.5V12l3 2"],
    shield: ["M12 3.5l7 2.5v5.5c0 4.2-2.9 7.4-7 9-4.1-1.6-7-4.8-7-9V6z", "M9 12l2.2 2.2L15 10.5"],
    spark: ["M12 4l1.8 6.2L20 12l-6.2 1.8L12 20l-1.8-6.2L4 12l6.2-1.8z"]
  };
  // A skill's emblem is picked from its name, word by word; the first word
  // that means something wins. A word of three letters or fewer must match whole.
  var KINDS = [
    ["check", "audit review verify test qa lint inspect validate"],
    ["blueprint", "architect schematic diagram design blueprint model plan"],
    ["window", "ui ux panel frontend dashboard page css html layout"],
    ["cloud", "azure aws gcp cloud deploy devops infra docker k8s kubernetes server host"],
    ["key", "pat key token secret auth credential password login oauth"],
    ["branch", "git github gitlab pr commit merge release version branch"],
    ["drone", "drone dispatch worker agent delegate convoy"],
    ["chat", "mail email discord slack telegram signal message channel notify sms"],
    ["db", "data sql db database palace memory backup storage"],
    ["doc", "doc write spec report note markdown summary draft brief letter"],
    ["image", "image media photo video screenshot picture"],
    ["search", "search research find web browse crawl scrape lookup"],
    ["terminal", "code script python shell cli terminal command bash powershell build compile"],
    ["coin", "cost spend budget billing invoice economy price money finance"],
    ["clock", "time schedule cron calendar daily reminder rhythm tracker"],
    ["shield", "security guard safe threat adjudicat permission policy compliance"]
  ].map(function (k) { return [k[0], k[1].split(" ")]; });

  function kindOf(slug, trigger) {
    var words = (String(slug) + " ~ " + String(trigger || "")).toLowerCase().split(/[^a-z0-9~]+/);
    var inName = true;
    for (var i = 0; i < words.length; i++) {
      var w = words[i];
      if (w === "~") { inName = false; continue; }
      if (!w) continue;
      for (var k = 0; k < KINDS.length; k++) {
        var keys = KINDS[k][1];
        for (var j = 0; j < keys.length; j++) {
          // the name may match on a stem; the trigger sentence must match a whole word
          if (w === keys[j] || (inName && keys[j].length > 3 && w.indexOf(keys[j]) === 0)) return KINDS[k][0];
        }
      }
    }
    return "spark";
  }

  var CSS = [
    ".mi{display:flex;flex-direction:column;gap:16px;min-width:0}",
    ".mi-lede{margin:0;max-width:72ch;color:var(--muted);font-size:13px;line-height:1.55}",
    ".mi-ico{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round;flex:none}",
    ".mi-emblem{flex:none;width:36px;height:36px;border-radius:10px;border:1px solid rgba(var(--amber-rgb),.55);color:var(--amber);display:grid;place-items:center}",
    ".mi-sec{border-top:2px solid rgba(var(--amber-rgb),.7)}",
    ".mi-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap}",
    ".mi-names{flex:1 1 200px;min-width:0}",
    ".mi-title{margin:0;font-size:16px;font-weight:600;color:var(--ink-strong);line-height:1.25}",
    ".mi-sub{font-size:12.5px;color:var(--muted);font-variant-numeric:tabular-nums}",
    ".mi-tools{display:flex;gap:8px;align-items:center;flex-wrap:wrap}",
    ".mi-body{margin-top:14px}",
    ".mi-hero{background:linear-gradient(135deg,rgba(var(--amber-rgb),.10),rgba(var(--amber-rgb),0) 55%),var(--surface-2)}",
    ".mi-quote{margin:0;font-size:17px;line-height:1.5;color:var(--ink-strong);max-width:68ch;text-wrap:pretty}",
    ".mi-lines{margin:12px 0 0;padding:0;list-style:none;display:grid;gap:6px;max-width:72ch}",
    ".mi-lines li{position:relative;padding-left:16px;font-size:13px;line-height:1.5;color:var(--ink)}",
    ".mi-lines li::before{content:'';position:absolute;left:2px;top:.62em;width:5px;height:5px;border-radius:50%;background:rgba(var(--amber-rgb),.7)}",
    ".mi-bar{display:flex;gap:2px;height:10px;border-radius:5px;overflow:hidden}",
    ".mi-seg{min-width:3px;background:rgba(var(--amber-rgb),.45)}",
    ".mi-seg.locked{background:var(--amber)}",
    ".mi-chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:12px}",
    ".mi-chip{display:inline-flex;align-items:center;gap:6px;height:26px;padding:0 10px;border-radius:13px;border:1px solid rgba(var(--ink-rgb),.16);font-size:12px;color:var(--ink);font-variant-numeric:tabular-nums}",
    ".mi-chip .mi-ico{width:13px;height:13px;color:var(--amber)}",
    ".mi-chip small{color:var(--muted);font-size:11.5px}",
    ".mi-chip.off{color:var(--muted);border-style:dashed}",
    ".mi-foot{margin:12px 0 0;font-size:12px;line-height:1.5;color:var(--muted)}",
    ".mi-filter{font:inherit;font-size:13px;height:32px;width:200px;max-width:100%;padding:0 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink)}",
    ".mi-filter:focus-visible{outline:none;border-color:rgba(var(--amber-rgb),.6)}",
    ".mi-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(400px,100%),1fr));gap:10px}",
    ".mi-skill,.mi-lesson{position:relative;display:grid;grid-template-columns:auto 1fr auto;gap:4px 12px;align-items:start;padding:12px;border-radius:10px;background:var(--surface-3);border:1px solid rgba(var(--ink-rgb),.10)}",
    ".mi-skill:hover,.mi-skill:focus-within,.mi-lesson:hover,.mi-lesson:focus-within{border-color:rgba(var(--amber-rgb),.45)}",
    ".mi-skill.benched .mi-emblem,.mi-skill.benched .mi-name,.mi-skill.benched .mi-what{opacity:.5}",
    ".mi-skill .mi-emblem{width:32px;height:32px;border-radius:8px}",
    ".mi-text{min-width:0}",
    ".mi-name{font-size:13.5px;font-weight:600;color:var(--ink-strong);overflow-wrap:anywhere}",
    ".mi-what{margin-top:2px;font-size:12.5px;line-height:1.45;color:var(--muted);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}",
    ".mi-lesson .mi-what{display:block;color:var(--ink)}",
    ".mi-meta{margin-top:6px;font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}",
    ".mi-acts{display:flex;gap:6px;align-items:center}",
    ".mi-switch{font:inherit;font-size:11.5px;cursor:pointer;height:26px;padding:0 10px;border-radius:13px;background:transparent;border:1px solid rgba(var(--ink-rgb),.3);color:var(--muted);white-space:nowrap}",
    ".mi-switch[aria-checked='true']{border-color:rgba(var(--amber-rgb),.8);color:var(--amber)}",
    ".mi-del{cursor:pointer;width:28px;height:26px;display:grid;place-items:center;border-radius:8px;background:transparent;border:1px solid transparent;color:var(--muted)}",
    ".mi-del .mi-ico{width:16px;height:16px}",
    ".mi-del:hover,.mi-del:focus-visible{outline:none;color:var(--bad);border-color:var(--bad)}",
    ".mi-switch:focus-visible,.mi-yes:focus-visible,.mi-no:focus-visible{outline:2px solid rgba(var(--amber-rgb),.7);outline-offset:2px}",
    ".mi-switch[disabled],.mi-yes[disabled],.mi-no[disabled]{opacity:.5;cursor:default}",
    ".mi-confirm{grid-column:1/-1;display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px;padding-top:10px;border-top:1px solid rgba(var(--ink-rgb),.12);font-size:12.5px;line-height:1.45;color:var(--ink)}",
    ".mi-confirm span{flex:1 1 200px}",
    ".mi-yes,.mi-no{font:inherit;font-size:12.5px;cursor:pointer;height:28px;padding:0 12px;border-radius:8px;background:transparent;border:1px solid rgba(var(--ink-rgb),.3);color:var(--ink)}",
    ".mi-yes{border-color:var(--bad);color:var(--bad)}",
    ".mi-stack{display:grid;gap:8px}",
    ".mi-id{display:grid;place-items:center;min-width:44px;height:26px;padding:0 8px;border-radius:8px;border:1px solid rgba(var(--amber-rgb),.55);color:var(--amber);font-size:11.5px;font-variant-numeric:tabular-nums}",
    ".mi-pips{display:inline-flex;gap:3px;margin-left:8px;vertical-align:middle}",
    ".mi-pips i{width:6px;height:6px;border-radius:50%;background:rgba(var(--ink-rgb),.18)}",
    ".mi-pips i.on{background:var(--amber)}",
    ".mi-tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}",
    ".mi-tabs button{font:inherit;font-size:12.5px;cursor:pointer;height:28px;padding:0 12px;border-radius:14px;background:transparent;border:1px solid rgba(var(--ink-rgb),.2);color:var(--muted)}",
    ".mi-tabs button[aria-pressed='true']{border-color:rgba(var(--amber-rgb),.8);color:var(--amber)}",
    ".mi-browse{display:grid;grid-template-columns:minmax(0,280px) minmax(0,1fr);gap:12px;align-items:start}",
    ".mi-files{display:grid;gap:4px;max-height:360px;overflow:auto}",
    ".mi-file{font:inherit;cursor:pointer;text-align:left;padding:7px 10px;border-radius:8px;background:var(--surface-3);border:1px solid rgba(var(--ink-rgb),.10);color:var(--ink-strong);font-size:12.5px;overflow-wrap:anywhere}",
    ".mi-file small{display:block;margin-top:2px;color:var(--muted);font-size:11px;font-variant-numeric:tabular-nums}",
    ".mi-file:hover,.mi-file:focus-visible,.mi-file[aria-current='true']{outline:none;border-color:rgba(var(--amber-rgb),.6)}",
    ".mi-view{min-width:0}",
    ".mi-view pre{margin:0;max-height:420px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font-family:var(--mono,ui-monospace,monospace);font-size:12px;line-height:1.55;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:12px}",
    "@media (max-width:760px){.mi-browse{grid-template-columns:minmax(0,1fr)}}",
    ".mi-moved{display:flex;align-items:center;gap:12px;flex-wrap:wrap}",
    ".mi-moved .mi-emblem{color:var(--muted);border-color:rgba(var(--ink-rgb),.2)}",
    ".mi-moved p{flex:1 1 240px;margin:0;font-size:12.5px;line-height:1.5;color:var(--muted)}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function icon(name) {
    var svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("class", "mi-ico");
    svg.setAttribute("aria-hidden", "true"); svg.setAttribute("data-icon", name);
    (ICON[name] || ICON.spark).forEach(function (d) {
      var el;
      if (d.charAt(0) === "c") {
        var p = d.split(" ");
        el = document.createElementNS(SVG, "circle");
        el.setAttribute("cx", p[1]); el.setAttribute("cy", p[2]); el.setAttribute("r", p[3]);
      } else {
        el = document.createElementNS(SVG, "path"); el.setAttribute("d", d);
      }
      svg.appendChild(el);
    });
    return svg;
  }
  function emblem(name) {
    var box = h("div", "mi-emblem"); box.appendChild(icon(name)); return box;
  }
  function button(label, view) {
    var b = h("button", "tb-btn", label); b.type = "button";
    if (view) b.setAttribute("data-open-view", view);   // opened by the shell (aedelgard-nav.js)
    return b;
  }
  function getJSON(url) {
    return fetch(url, { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); });
  }
  // Per-boot human-approval token, rendered into the page as
  // <meta name="ae-approval-token" content="…">. Absent on non-chat pages,
  // in which case mutating calls simply go out unauthenticated.
  function approvalToken() {
    try {
      var m = document.querySelector('meta[name="ae-approval-token"]');
      var tok = m && (m.getAttribute("content") || m.content);
      return tok ? String(tok).trim() : "";
    } catch (err) { return ""; }
  }
  function postJSON(url, body) {
    var headers = { "Content-Type": "application/json" };
    var tok = approvalToken();
    if (tok) headers["X-Aedelgard-Approval-Token"] = tok;
    return fetch(url, { method: "POST", headers: headers, body: JSON.stringify(body) })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); });
  }
  // Markdown marks carry no meaning on this page: show the words.
  function plain(s) {
    return String(s || "").replace(/^[>\-*#\s]+/, "").replace(/\*\*|__|`/g, "")
      .replace(/(^|[\s(])_(?=\S)/g, "$1").replace(/_(?=[\s.,;:)!?]|$)/g, "").trim();
  }
  function clamp(s, n) { return s.length > n ? s.slice(0, n - 1).replace(/\s+\S*$/, "") + "…" : s; }
  function label(slug) {
    var s = String(slug).replace(/[_-]+/g, " ").trim();
    return s.charAt(0).toUpperCase() + s.slice(1);
  }

  function section(id, iconName, title) {
    var el = h("section", "mwc-card mi-sec"); el.id = id;
    var head = h("div", "mi-head"), names = h("div", "mi-names");
    var sub = h("div", "mi-sub"), tools = h("div", "mi-tools"), body = h("div", "mi-body");
    names.appendChild(h("h3", "mi-title", title)); names.appendChild(sub);
    head.appendChild(emblem(iconName)); head.appendChild(names); head.appendChild(tools);
    body.appendChild(h("p", "mwc-note", "Reading…"));
    el.appendChild(head); el.appendChild(body);
    return { el: el, sub: sub, tools: tools, body: body };
  }
  function silent(sec) {
    sec.body.textContent = "";
    sec.body.appendChild(h("p", "mwc-note", "The body did not answer. Open the door again to retry."));
  }

  // A write asks first, in the row it changes. Focus lands on the safe answer.
  function ask(row, question, yesLabel, run) {
    if (row.querySelector(".mi-confirm")) return;
    var box = h("div", "mi-confirm"), said = h("span", "", question);
    var yes = h("button", "mi-yes", yesLabel), no = h("button", "mi-no", "Keep");
    yes.type = no.type = "button"; box.setAttribute("role", "group");
    no.addEventListener("click", function () { box.remove(); });
    yes.addEventListener("click", function () {
      yes.disabled = no.disabled = true;
      run().catch(function () {
        said.textContent = "The body refused. Nothing was changed.";
        yes.remove(); no.disabled = false; no.textContent = "Close";
      });
    });
    box.appendChild(said); box.appendChild(yes); box.appendChild(no);
    row.appendChild(box); no.focus();
  }
  function trash(what) {
    var b = h("button", "mi-del"); b.type = "button";
    b.setAttribute("aria-label", what); b.title = what;
    b.appendChild(icon("trash"));
    return b;
  }

  // ── Identity & voice ────────────────────────────────────────────────────
  function drawIdentity(sec, live) {
    var cards = (live && live.your_mind && live.your_mind.cards) || [];
    var card = cards.filter(function (c) { return c.id === "identity" || c.title === "Identity & voice"; })[0] || {};
    var lines = String(card.detail || card.summary || "").split(/\r?\n/)
      .filter(function (l) { return l.trim() && !/^\s*(#|---)/.test(l); }).map(plain).filter(Boolean);
    sec.body.textContent = "";
    if (!lines.length) {
      sec.sub.textContent = "No soul is written yet";
      sec.body.appendChild(h("p", "mwc-note", "Choose a soul to give this mind a voice."));
      return;
    }
    sec.sub.textContent = "The soul this mind speaks from, in its own words";
    sec.body.appendChild(h("p", "mi-quote", clamp(lines[0], 280)));
    var ul = h("ul", "mi-lines");
    lines.slice(1, 4).forEach(function (l) { ul.appendChild(h("li", "", clamp(l, 170))); });
    if (ul.childNodes.length) sec.body.appendChild(ul);
  }

  // ── Prompt ──────────────────────────────────────────────────────────────
  function drawPrompt(sec, d) {
    var layers = (d && d.layers) || [];
    var on = layers.filter(function (l) { return l.included && l.chars; });
    var total = on.reduce(function (n, l) { return n + l.chars; }, 0);
    sec.body.textContent = "";
    if (!layers.length || !total) { sec.sub.textContent = ""; sec.body.appendChild(h("p", "mwc-note", "The body reported no prompt layers.")); return; }
    var off = layers.filter(function (l) { return l.switchable && !l.included; }).length;
    sec.sub.textContent = on.length + " layers sent on every turn" + (off ? " · " + off + " switched off" : "");
    function share(l) { var p = 100 * l.chars / total; return (p < 1 ? "<1" : String(Math.round(p))) + "%"; }
    var bar = h("div", "mi-bar"); bar.setAttribute("role", "img");
    bar.setAttribute("aria-label", "Each layer's share of the prompt");
    on.forEach(function (l) {
      var seg = h("div", "mi-seg" + (l.locked ? " locked" : ""));
      seg.style.flex = l.chars + " 1 0"; seg.title = l.title + " · " + share(l);
      bar.appendChild(seg);
    });
    sec.body.appendChild(bar);
    var chips = h("div", "mi-chips");
    layers.forEach(function (l) {
      if (!l.chars && l.included) return;                 // an empty layer rides nothing
      var c = h("span", "mi-chip" + (l.included ? "" : " off"));
      c.setAttribute("data-layer", l.id);
      if (l.locked) { c.appendChild(icon("lock")); c.title = "Always sent. It cannot be switched off."; }
      c.appendChild(document.createTextNode(l.title));
      c.appendChild(h("small", "", l.included ? share(l) : "off"));
      chips.appendChild(c);
    });
    sec.body.appendChild(chips);
    sec.body.appendChild(h("p", "mi-foot", "Shares are by characters of the assembled prompt. Layers are switched and measured exactly in Prompt Studio."));
  }

  // ── Skills ──────────────────────────────────────────────────────────────
  function drawSkills(sec, list, filter) {
    list = list || [];
    var riding = list.filter(function (s) { return s.in_prompt; }).length;
    var benched = list.filter(function (s) { return s.benched; }).length;
    sec.sub.textContent = list.length
      ? list.length + (list.length === 1 ? " skill · " : " skills · ") + riding + " in the prompt" + (benched ? " · " + benched + " benched" : "")
      : "None yet";
    sec.body.textContent = "";
    if (!list.length) {
      sec.body.appendChild(h("p", "mwc-note", "No skills yet. A skill is a playbook file in skills/ on this body; your mind writes them as it learns."));
      return;
    }
    var grid = h("div", "mi-grid"), none = h("p", "mwc-note", "No skill matches."); none.hidden = true;
    function redraw(d) { drawSkills(sec, d.skills || [], filter); }
    list.forEach(function (s) {
      var own = !s.source, draft = s.status === "graft draft";
      var row = h("div", "mi-skill" + (s.benched ? " benched" : ""));
      row.setAttribute("data-slug", s.slug);
      row.setAttribute("data-find", (s.slug + " " + (s.trigger || "")).toLowerCase());
      var text = h("div", "mi-text"), name = h("div", "mi-name", label(own ? s.slug : s.slug.split(":").pop()));
      name.title = s.slug;
      text.appendChild(name);
      if (s.trigger) text.appendChild(h("div", "mi-what", plain(s.trigger)));
      var meta = [];
      if (!own) meta.push("from " + s.source + (s.forked ? ", forked" : ""));
      if (draft) meta.push("a draft, waiting for your blessing under Lessons");
      else if (s.status && s.status !== "active") meta.push(s.status);
      if (s.in_prompt) meta.push("about " + s.index_tokens + " tokens a turn");
      if (s.version && s.version !== "?") meta.push("v" + s.version);
      text.appendChild(h("div", "mi-meta", meta.join(" · ")));

      var acts = h("div", "mi-acts");
      if (!draft) {
        var sw = h("button", "mi-switch", s.benched ? "Benched" : "In prompt"); sw.type = "button";
        sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", s.benched ? "false" : "true");
        sw.setAttribute("aria-label", label(s.slug) + (s.benched ? ": benched, out of the prompt" : ": in the prompt"));
        sw.addEventListener("click", function () {
          sw.disabled = true;
          postJSON("/api/lodge/bench", { slug: s.slug, benched: !s.benched }).then(redraw)
            .catch(function () { sw.disabled = false; });
        });
        acts.appendChild(sw);
      }
      if (own) {
        var del = trash("Remove " + label(s.slug));
        del.addEventListener("click", function () {
          ask(row, "Remove this skill? It leaves the prompt and the file is kept in skills/_removed/.", "Remove", function () {
            return postJSON("/api/lodge/remove", { slug: s.slug }).then(redraw);
          });
        });
        acts.appendChild(del);
      }
      row.appendChild(emblem(kindOf(own ? s.slug : s.slug.split(":").pop(), s.trigger)));
      row.appendChild(text); row.appendChild(acts);
      grid.appendChild(row);
    });
    function apply() {
      var q = filter.value.trim().toLowerCase(), shown = 0;
      Array.prototype.forEach.call(grid.children, function (row) {
        var hit = !q || row.getAttribute("data-find").indexOf(q) >= 0;
        row.hidden = !hit; if (hit) shown++;
      });
      none.hidden = shown > 0;
    }
    filter.oninput = apply;
    sec.body.appendChild(grid); sec.body.appendChild(none);
    apply();
  }

  // ── Lessons ─────────────────────────────────────────────────────────────
  function drawLessons(sec, d) {
    var scars = (d && d.scars) || [], max = Number(d && d.max) || 0, drafts = ((d && d.drafts) || []).length;
    sec.sub.textContent = "";
    sec.sub.appendChild(document.createTextNode(scars.length + (max ? " of " + max : "") + " carried"));
    if (max) {
      var pips = h("span", "mi-pips"); pips.setAttribute("aria-hidden", "true");
      for (var i = 0; i < max; i++) pips.appendChild(h("i", i < scars.length ? "on" : ""));
      sec.sub.appendChild(pips);
    }
    sec.body.textContent = "";
    if (!scars.length) {
      sec.body.appendChild(h("p", "mwc-note", "No lessons yet. A lesson is earned when the same correction has to be made again; it then rides every turn as a standing rule."));
    }
    var stack = h("div", "mi-stack");
    scars.forEach(function (s) {
      var row = h("div", "mi-lesson"); row.setAttribute("data-id", s.id);
      var text = h("div", "mi-text");
      text.appendChild(h("div", "mi-what", plain(s.text)));
      text.appendChild(h("div", "mi-meta", ["learned " + s.date, s.corridor].filter(Boolean).join(" · ")));
      var del = trash("Retire lesson " + s.id), acts = h("div", "mi-acts");
      del.addEventListener("click", function () {
        ask(row, "Retire this lesson? It stops riding the prompt. Its words stay in the daily log.", "Retire", function () {
          return postJSON("/api/scars/retire", { id: s.id }).then(function (j) {
            drawLessons(sec, { scars: j.scars, max: j.max, drafts: (d && d.drafts) || [] });
          });
        });
      });
      acts.appendChild(del);
      row.appendChild(h("div", "mi-id", s.id)); row.appendChild(text); row.appendChild(acts);
      stack.appendChild(row);
    });
    if (scars.length) sec.body.appendChild(stack);
    if (drafts) sec.body.appendChild(h("p", "mi-foot", drafts + (drafts === 1 ? " skill draft grew" : " skill drafts grew") + " from these lessons and " + (drafts === 1 ? "waits" : "wait") + " for your blessing under Scars & grafts."));
  }

  // The mind's own files, to read. Nothing here writes.
  function drawFiles(sec, files) {
    var AREAS = [["config", "Soul & config"], ["memory", "Daily memory"]];
    var tabs = h("div", "mi-tabs"), browse = h("div", "mi-browse"), list = h("div", "mi-files"), view = h("div", "mi-view");
    var total = AREAS.reduce(function (n, a) { return n + ((files && files[a[0]]) || []).length; }, 0);
    sec.sub.textContent = total + (total === 1 ? " file" : " files") + ", read only";
    sec.body.textContent = "";
    view.appendChild(h("p", "mwc-note", "Choose a file to read it."));

    function open(area, f, btn) {
      Array.prototype.forEach.call(list.children, function (b) { b.removeAttribute("aria-current"); });
      btn.setAttribute("aria-current", "true");
      view.textContent = ""; view.appendChild(h("p", "mwc-note", "Reading…"));
      getJSON("/api/mind/file?area=" + encodeURIComponent(area) + "&name=" + encodeURIComponent(f.name)).then(function (d) {
        view.textContent = ""; view.appendChild(h("pre", "", d.content || ""));
      }).catch(function () {
        view.textContent = ""; view.appendChild(h("p", "mwc-note", "The body could not read this file."));
      });
    }
    function show(area) {
      Array.prototype.forEach.call(tabs.children, function (b) {
        b.setAttribute("aria-pressed", String(b.getAttribute("data-area") === area));
      });
      list.textContent = "";
      var rows = (files && files[area]) || [];
      if (!rows.length) list.appendChild(h("p", "mwc-note", "No files here."));
      rows.forEach(function (f) {
        var b = h("button", "mi-file", f.name); b.type = "button";
        b.appendChild(h("small", "", (f.modified || "") + " · " + (Number(f.size || 0) / 1024).toFixed(1) + " kB"));
        b.addEventListener("click", function () { open(area, f, b); });
        list.appendChild(b);
      });
    }
    AREAS.forEach(function (a) {
      var b = h("button", "", a[1]); b.type = "button"; b.setAttribute("data-area", a[0]);
      b.addEventListener("click", function () { show(a[0]); });
      tabs.appendChild(b);
    });
    browse.appendChild(list); browse.appendChild(view);
    sec.body.appendChild(tabs); sec.body.appendChild(browse);
    show("config");
  }

  function mount(host) {
    if (!host) return;
    if (!document.getElementById("aeMindCss")) {
      var st = h("style"); st.id = "aeMindCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    host.appendChild(h("h2", "mwc-title", "Your mind"));
    var root = h("div", "mi"); root.id = "aeMindView";
    root.appendChild(h("p", "mi-lede",
      "Who it is, what it is told on every turn, what it knows how to do and what it has learned. " +
      "Everything here is a file on this machine, and all of it is yours to change."));

    var identity = section("mind-identity", "soul", "Identity & voice");
    identity.el.classList.add("mi-hero");
    if (window.AeSoulPicker) identity.tools.appendChild(button("Choose a soul", "viewSoul"));
    identity.tools.appendChild(button("Schools of practice", "schools"));

    var prompt = section("mind-prompt", "layers", "Prompt");
    prompt.tools.appendChild(button("Open Prompt Studio", "viewPromptStudio"));

    var skills = section("mind-skills", "book", "Skills");
    var filter = h("input", "mi-filter"); filter.id = "mindSkillFilter"; filter.type = "search";
    filter.placeholder = "Find a skill"; filter.setAttribute("aria-label", "Find a skill");
    skills.tools.appendChild(filter);
    skills.tools.appendChild(button("Playbooks & extensions", "lodge"));

    var lessons = section("mind-lessons", "scar", "Lessons");
    lessons.tools.appendChild(button("Scars & grafts", "lessons"));

    var moved = h("div", "mwc-card mi-moved"); moved.id = "mind-moved";
    moved.appendChild(emblem("moon"));
    moved.appendChild(h("p", "", "Dreams and the Steward are kept under Memory now, each with its own switch, model and spend."));
    var go = button("Open Steward & Dreamer");
    go.addEventListener("click", function () {
      var tab = document.querySelector('#triadTabs [data-pillar="memory"]');
      if (tab) tab.click();
    });
    moved.appendChild(go);

    var files = section("mind-files", "doc", "Files");

    [identity, prompt, skills, lessons, files].forEach(function (s) { root.appendChild(s.el); });
    if (document.querySelector("[data-steward-dreamer=on]")) root.appendChild(moved);
    host.appendChild(root);

    getJSON("/api/next-ui/live").then(function (d) { drawIdentity(identity, d); }).catch(function () { silent(identity); });
    getJSON("/api/prompt/anatomy").then(function (d) { drawPrompt(prompt, d); }).catch(function () { silent(prompt); });
    getJSON("/api/lodge").then(function (d) { drawSkills(skills, d.skills, filter); }).catch(function () { silent(skills); });
    getJSON("/api/scars").then(function (d) { drawLessons(lessons, d); }).catch(function () { silent(lessons); });
    getJSON("/api/mind/files").then(function (d) { drawFiles(files, d); }).catch(function () { silent(files); });
  }

  window.AeMindMount = mount;
})();
