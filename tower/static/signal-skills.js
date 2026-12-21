/* SKILLS — every playbook this mind has, drawn in the shell (Knowledge > Skills).
 *
 *   GET  /api/lodge             every skill, with an emblem picked from its name
 *   POST /api/lodge/bench       in or out of the prompt
 *   POST /api/lodge/remove      set aside into skills/_removed/
 *
 * Each of the mind's own skills carries its evidence: how often the mind opened
 * or ran it, and an offer to retire it after 30 days unused (harness/evidence.py).
 *
 * A write is never one click: removing asks first, in the row. Every write
 * redraws the list from the body's own answer.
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
    book: ["M12 6.5c-2-1.5-5-2-8-1.5v13c3-.5 6 0 8 1.5 2-1.5 5-2 8-1.5V5c-3-.5-6 0-8 1.5z", "M12 6.5v13"],
    trash: ["M5 7h14", "M10 7V4.5h4V7", "M7 7l.8 12.5h8.4L17 7", "M10.5 11v5", "M13.5 11v5"],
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
    ".mi-ico{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round;flex:none}",
    ".mi-emblem{flex:none;width:36px;height:36px;border-radius:10px;border:1px solid rgba(var(--amber-rgb),.55);color:var(--amber);display:grid;place-items:center}",
    ".mi-sec{border-top:2px solid rgba(var(--amber-rgb),.7)}",
    ".mi-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap}",
    ".mi-names{flex:1 1 200px;min-width:0}",
    ".mi-title{margin:0;font-size:16px;font-weight:600;color:var(--ink-strong);line-height:1.25}",
    ".mi-sub{font-size:12.5px;color:var(--muted);font-variant-numeric:tabular-nums}",
    ".mi-tools{display:flex;gap:8px;align-items:center;flex-wrap:wrap}",
    ".mi-body{margin-top:14px}",
    ".mi-foot{margin:12px 0 0;font-size:12px;line-height:1.5;color:var(--muted)}",
    ".mi-filter{font:inherit;font-size:13px;height:32px;width:200px;max-width:100%;padding:0 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink)}",
    ".mi-filter:focus-visible{outline:none;border-color:rgba(var(--amber-rgb),.6)}",
    ".mi-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(400px,100%),1fr));gap:10px}",
    ".mi-skill{position:relative;display:grid;grid-template-columns:auto 1fr auto;gap:4px 12px;align-items:start;padding:12px;border-radius:10px;background:var(--surface-3);border:1px solid rgba(var(--ink-rgb),.10)}",
    ".mi-skill:hover,.mi-skill:focus-within{border-color:rgba(var(--amber-rgb),.45)}",
    ".mi-skill.benched .mi-emblem,.mi-skill.benched .mi-name,.mi-skill.benched .mi-what{opacity:.5}",
    ".mi-skill .mi-emblem{width:32px;height:32px;border-radius:8px}",
    ".mi-text{min-width:0}",
    ".mi-name{font-size:13.5px;font-weight:600;color:var(--ink-strong);overflow-wrap:anywhere}",
    ".mi-what{margin-top:2px;font-size:12.5px;line-height:1.45;color:var(--muted);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}",
    ".mi-meta{margin-top:6px;font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}",
    ".mi-evidence{margin-top:2px}.mi-evidence.offered{color:var(--amber)}",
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
      if (draft) meta.push("a draft, waiting for your blessing under Scars & Grafts");
      else if (s.status && s.status !== "active") meta.push(s.status);
      if (s.in_prompt) meta.push("about " + s.index_tokens + " tokens a turn");
      if (s.version && s.version !== "?") meta.push("v" + s.version);
      text.appendChild(h("div", "mi-meta", meta.join(" · ")));
      // EVIDENCE (harness/evidence.py): is the mind still using it?
      if (s.evidence) {
        var ev = h("div", "mi-meta mi-evidence" + (s.evidence.offer ? " offered" : ""), s.evidence.line);
        ev.title = "Counted when the mind opens or runs it (skills/.usage.json).";
        text.appendChild(ev);
      }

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

  function mount(host) {
    if (!host) return;
    if (!document.getElementById("aeSkillsCss")) {
      var st = h("style"); st.id = "aeSkillsCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    host.appendChild(h("h2", "mwc-title", "Skills"));
    var root = h("div", "mi"); root.id = "aeSkillsView";
    var skills = section("mind-skills", "book", "Playbooks");
    var filter = h("input", "mi-filter"); filter.id = "mindSkillFilter"; filter.type = "search";
    filter.placeholder = "Find a skill"; filter.setAttribute("aria-label", "Find a skill");
    skills.tools.appendChild(filter);
    skills.tools.appendChild(button("Playbooks, constitution & extensions", "lodge"));
    root.appendChild(skills.el);
    host.appendChild(root);
    getJSON("/api/lodge").then(function (d) { drawSkills(skills, d.skills, filter); }).catch(function () { silent(skills); });
  }

  window.AeSkillsMount = mount;
})();
