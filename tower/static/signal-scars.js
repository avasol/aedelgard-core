/* SCARS — lessons earned by failure, drawn in the shell (Knowledge > Scars & Grafts).
 *
 * A scar is a correction that struck three times and was promoted by the mind
 * into one standing rule riding every reply (harness/scars.py, SCARS.md). This
 * view shows the cap that keeps them scarce, the escalation ladder, the skill
 * drafts grafted from scars that wait for a blessing (Bless and Dismiss ask
 * twice), and every standing scar. Only the mind promotes or retires a scar, by
 * doctrine; "Ask the mind" puts the question in the chat for it to judge.
 *
 * A count of drafts waiting rides the Knowledge tab and the Scars door, so a
 * blessing is never missed. Fed by GET /api/scars and /api/scars/ladder; acts
 * through POST /api/scars/bless|dismiss. A signal script: one IIFE, no
 * dependencies, its own CSS on the livery tokens.
 */
(function () {
  "use strict";

  var CSS = [
    ".sc{display:flex;flex-direction:column;gap:14px;color:var(--ink);font-size:13px;min-width:0}",
    ".sc button{font:inherit;color:inherit;cursor:pointer}",
    ".sc-box{background:var(--surface-1);border:1px solid var(--line);border-radius:14px;padding:16px 18px;min-width:0}",
    ".sc-eyebrow{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--amber);margin-bottom:8px}",
    ".sc h2{margin:4px 0 6px;font-size:20px;color:var(--ink-strong);font-weight:600}",
    ".sc p{margin:0 0 6px;color:var(--muted);line-height:1.5}",
    ".sc-cap{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:10px}",
    ".sc-cap span.sc-meter{display:inline-flex;gap:3px}",
    ".sc-cap i{width:14px;height:8px;border-radius:2px;background:var(--surface-2);border:1px solid var(--line)}",
    ".sc-cap i.on{background:var(--amber);border-color:var(--amber)}",
    ".sc-cap b{color:var(--ink-strong);font-weight:600}",
    ".sc-ladder{list-style:none;margin:6px 0 0;padding:0;display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px;position:relative}",
    ".sc-rung{border:1px solid var(--line);border-radius:10px;padding:10px 11px;background:var(--surface-2);min-width:0;position:relative}",
    ".sc-rung.held{border-color:rgba(var(--amber-rgb),.55);background:rgba(var(--amber-rgb),.07)}",
    ".sc-rung b{display:block;color:var(--ink-strong);font-weight:600;font-size:12.5px}",
    ".sc-rung .sc-n{font-family:var(--mono,ui-monospace,monospace);font-size:18px;color:var(--ink-strong);margin:4px 0 2px}",
    ".sc-rung .sc-n.unknown{color:var(--muted);font-size:14px}",
    ".sc-rung small{display:block;color:var(--muted);font-size:11.5px;line-height:1.4}",
    ".sc-rung:not(:last-child)::after{content:'';position:absolute;right:-8px;top:50%;width:8px;height:1px;background:var(--line)}",
    ".sc-item{padding:12px 0;border-top:1px solid var(--line);display:flex;flex-direction:column;gap:6px;min-width:0}",
    ".sc-item:first-of-type{border-top:0}",
    ".sc-row{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;min-width:0}",
    ".sc-id{font-family:var(--mono,ui-monospace,monospace);color:var(--amber);font-size:12px}",
    ".sc-title{color:var(--ink-strong);font-weight:600;overflow-wrap:anywhere}",
    ".sc-meta{color:var(--muted);font-size:11.5px}",
    ".sc-text{color:var(--ink-strong);line-height:1.5;overflow-wrap:anywhere;border-left:3px solid var(--amber);padding:2px 0 2px 10px}",
    ".sc-text.warn{border-left-color:#e0917f}",
    ".sc-chip{display:inline-flex;align-items:center;gap:5px;height:20px;padding:0 8px;border-radius:10px;border:1px solid var(--line);font-size:11px;color:var(--muted)}",
    ".sc-chip.ok{border-color:rgba(127,201,138,.5);color:#9fd2a5}.sc-chip.wait{border-color:rgba(var(--amber-rgb),.55);color:var(--amber)}",
    ".sc-acts{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}",
    ".sc-btn{height:30px;padding:0 12px;border-radius:8px;border:1px solid var(--line);background:var(--surface-2)}",
    ".sc-btn:hover{border-color:rgba(var(--amber-rgb),.6)}",
    ".sc-btn.primary{border-color:rgba(var(--amber-rgb),.6);color:var(--amber)}",
    ".sc-btn[data-armed]{border-color:#e0917f;color:#e0917f}",
    ".sc-btn.primary[data-armed]{background:var(--amber);border-color:var(--amber);color:#1a1610}",
    ".sc-btn[disabled]{opacity:.4;cursor:default}",
    ".sc details summary{cursor:pointer;color:var(--muted);font-size:12px}",
    ".sc details pre{white-space:pre-wrap;overflow-wrap:anywhere;font-family:var(--mono,ui-monospace,monospace);font-size:12px;color:var(--ink);background:var(--surface-2);border:1px solid var(--line);border-radius:8px;padding:10px;margin:6px 0 0;max-height:320px;overflow:auto}",
    ".sc-note{color:var(--ink-strong);font-size:12px}.sc-note:empty{display:none}",
    ".sc-badge{display:inline-flex;align-items:center;justify-content:center;min-width:17px;height:17px;padding:0 5px;margin-left:6px;border-radius:9px;background:var(--amber);color:#1a1610;font:600 10.5px/1 var(--sans,system-ui);vertical-align:1px}",
    "@media (max-width:760px){.sc-ladder{grid-template-columns:minmax(0,1fr)}.sc-rung:not(:last-child)::after{display:none}.sc-acts{justify-content:flex-start}}"
  ].join("");

  var RUNG_NOTE = {
    correction: "A correction filed in memory, by you or the mind.",
    notice: "The same wound, struck a third time.",
    instruction: "A scar: one standing rule on every reply.",
    skill: "A skill grafted from a scar.",
    guard: "A check built into the code itself."
  };

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function btn(cls, text, title) { var b = h("button", cls, text); b.type = "button"; if (title) b.title = title; return b; }
  function getJSON(url) {
    return fetch(url, { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); });
  }
  function post(url, body) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { if (!r.ok) throw new Error(d.error || "HTTP " + r.status); return d; }); });
  }
  function style() {
    if (document.getElementById("scStyle")) return;
    var st = document.createElement("style"); st.id = "scStyle"; st.textContent = CSS; document.head.appendChild(st);
  }
  function age(day) {
    var t = Date.parse(day + "T00:00:00Z");
    if (!isFinite(t)) return "";
    var d = Math.max(0, Math.floor((Date.now() - t) / 864e5));
    return d === 0 ? "today" : d === 1 ? "1 day" : d + " days";
  }

  // ── the count of drafts waiting, on the Knowledge tab and the Scars door ──
  function badge(n) {
    style();
    ["#triadTabs [data-pillar='knowledge']", "#mayaSidebar [data-door='scars']"].forEach(function (sel) {
      var host = document.querySelector(sel);
      if (!host) return;
      var b = host.querySelector(".sc-badge");
      if (!n) { if (b) b.remove(); return; }
      if (!b) { b = h("span", "sc-badge"); host.appendChild(b); }
      b.textContent = String(n);
      b.title = n + (n === 1 ? " skill draft awaits" : " skill drafts await") + " your blessing";
    });
  }
  function refresh() {
    return getJSON("/api/scars").then(function (d) { badge(((d && d.drafts) || []).length); return d; })
      .catch(function () { return null; });
  }

  function armed(label, cls, run) {
    var b = btn("sc-btn " + cls, label), t = 0;
    b.addEventListener("click", function () {
      if (!b.hasAttribute("data-armed")) {
        b.setAttribute("data-armed", ""); b.textContent = "Confirm " + label.toLowerCase();
        t = setTimeout(function () { b.removeAttribute("data-armed"); b.textContent = label; }, 4000);
        return;
      }
      clearTimeout(t); b.disabled = true; run(b);
    });
    return b;
  }

  // Back to the conversation, with the question already written for the mind.
  function ask(text) {
    var mind = document.querySelector("#triadTabs [data-pillar='mind']");
    if (mind) mind.click();
    var input = document.getElementById("input");
    if (!input) return;
    input.value = text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
  }

  function mount(host) {
    style();
    var root = h("div", "sc"); root.id = "scars"; host.appendChild(root);
    var head = h("div", "sc-box"); root.appendChild(head);
    head.appendChild(h("div", "sc-eyebrow", "Scars"));
    head.appendChild(h("h2", "", "Lessons earned by failure"));
    head.appendChild(h("p", "", "When the same correction is filed three times, the mind promotes it into a scar: one standing rule " +
      "that rides every reply. A scar can grow into a skill, and a skill into a check in the code. Scars are kept with the soul " +
      "and travel with the mind; only the mind promotes or retires one."));
    var cap = h("div", "sc-cap"); head.appendChild(cap);
    var note = h("p", "sc-note"); note.id = "scNote"; head.appendChild(note);
    var body = h("div", "sc"); root.appendChild(body);
    function say(t) { note.textContent = t || ""; }

    function load() {
      return Promise.all([getJSON("/api/scars/ladder"), refresh()]).then(function (r) {
        if (!document.body.contains(root)) return;
        draw(r[0] || {}, r[1] || {});
      }).catch(function (e) { say("The body could not read its scars: " + e.message); });
    }

    function drawCap(c) {
      cap.textContent = "";
      var used = c.used || 0, max = c.max || 12, meter = h("span", "sc-meter");
      for (var i = 0; i < max; i++) meter.appendChild(h("i", i < used ? "on" : ""));
      cap.appendChild(meter);
      var t = h("span", "sc-meta"); t.appendChild(h("b", "", used + " of " + max));
      t.appendChild(document.createTextNode(used >= max ? " kept: full, so a new scar waits until one is retired." : " kept. Scarcity keeps each one worth its place."));
      cap.appendChild(t);
    }

    function draftItem(box, dr) {
      var it = h("div", "sc-item sc-draft"); it.dataset.slug = dr.slug; box.appendChild(it);
      var top = h("div", "sc-row"); it.appendChild(top);
      top.appendChild(h("span", "sc-title", dr.target));
      top.appendChild(h("span", "sc-meta", "drafted " + (dr.drafted || "?") + " · from " + (dr.evidence || 0) +
        (dr.evidence === 1 ? " incident" : " incidents")));
      if (dr.scar) {
        it.appendChild(h("span", "sc-meta", "grafted from " + dr.scar.id + (dr.scar.corridor ? " · " + dr.scar.corridor : "")));
        it.appendChild(h("div", "sc-text", dr.scar.text));
      } else if (dr.orphan) {
        it.appendChild(h("div", "sc-text warn", "Its scar " + dr.scar_id + " was retired, so the reason no longer stands. Dismiss it."));
      } else {
        it.appendChild(h("div", "sc-text warn", "This draft does not name the scar it came from."));
      }
      var det = h("details"); det.appendChild(h("summary", "", "Read the draft"));
      det.appendChild(h("pre", "", (dr.content || "").replace(/<!--[\s\S]*?-->/g, "").trim()));
      it.appendChild(det);
      var acts = h("div", "sc-acts"), n = h("div", "sc-note"); it.appendChild(acts); it.appendChild(n);
      function act(action) {
        return function (b) {
          post("/api/scars/" + action, { slug: dr.slug }).then(function (d) {
            say((d.message || (action === "bless" ? "Blessed." : "Dismissed.")) + " The mind has been told."); load();
          }).catch(function (e) { b.disabled = false; n.textContent = e.message; });
        };
      }
      acts.appendChild(armed("Dismiss", "sc-dismiss", act("dismiss")));
      var bless = armed("Bless", "primary sc-bless", act("bless"));
      if (dr.orphan) { bless.disabled = true; bless.title = "Its scar was retired: dismiss instead"; }
      else bless.title = "Make it an active skill. Its index line rides the prompt from the next reply.";
      acts.appendChild(bless);
    }

    function scarItem(box, s, ev) {
      var it = h("div", "sc-item sc-scar"); it.dataset.scar = s.id; it.dataset.at = s.rung; box.appendChild(it);
      var top = h("div", "sc-row"); it.appendChild(top);
      top.appendChild(h("span", "sc-id", s.id));
      top.appendChild(h("span", "sc-meta", "promoted " + s.date + (age(s.date) ? " · " + age(s.date) : "")));
      it.appendChild(h("div", "sc-text", s.text));
      var chips = h("div", "sc-row"); it.appendChild(chips);
      if (s.corridor) chips.appendChild(h("span", "sc-chip", "heading: " + s.corridor));
      if (s.skill) chips.appendChild(h("span", "sc-chip " + (s.skill.state === "blessed" ? "ok" : "wait"),
        "skill " + s.skill.slug.replace(/^DRAFT_/, "") + (s.skill.state === "blessed" ? " · blessed" : " · awaits blessing")));
      else chips.appendChild(h("span", "sc-chip", "standing rule"));
      // EVIDENCE (harness/evidence.py): did your corrections stop after it stood?
      if (ev) {
        if (ev.verdict === "holding") chips.appendChild(h("span", "sc-chip ok sc-verdict", "holding"));
        if (ev.verdict === "returning") chips.appendChild(h("span", "sc-chip wait sc-verdict", "mistake came back"));
        if (ev.offer) chips.appendChild(h("span", "sc-chip wait sc-offer", "offered for retirement"));
        var line = h("div", "sc-meta sc-evidence", ev.line);
        if (ev.corrections_as_of) line.title = "Your corrections were last counted on " + ev.corrections_as_of + ".";
        it.appendChild(line);
      }
      var acts = h("div", "sc-acts"); it.appendChild(acts);
      var a = btn("sc-btn sc-ask", "Ask the mind about it", "Writes the question into the chat. The mind judges; nothing is sent until you send it.");
      a.addEventListener("click", function () {
        ask("Let's look at scar " + s.id + " (\"" + s.text + "\")." + (ev ? " The evidence: " + ev.line : "") +
          " Is it still earning its place, or should it be retired?");
      });
      acts.appendChild(a);
    }

    function draw(ladder, data) {
      body.textContent = "";
      drawCap(ladder.cap || { used: (data.scars || []).length, max: data.max || 12 });
      var held = {};
      (ladder.scars || []).forEach(function (s) { held[s.rung] = (held[s.rung] || 0) + 1; });

      var lb = h("div", "sc-box"); body.appendChild(lb);
      lb.appendChild(h("div", "sc-eyebrow", "The ladder"));
      lb.appendChild(h("p", "", "A repeat wound climbs these rungs. Each scar stands on the highest it has reached."));
      var ol = h("ol", "sc-ladder"); lb.appendChild(ol);
      (ladder.rungs || []).forEach(function (r) {
        var li = h("li", "sc-rung" + (held[r.key] ? " held" : "")); li.dataset.rung = r.key; ol.appendChild(li);
        li.appendChild(h("b", "", r.label));
        var n = h("div", "sc-n" + (r.recorded ? "" : " unknown"), r.recorded ? String(r.count) : "—");
        if (!r.recorded) n.title = "This body keeps no record of this rung.";
        li.appendChild(n);
        li.appendChild(h("small", "", RUNG_NOTE[r.key] || ""));
      });

      var drafts = data.drafts || [];
      if (drafts.length) {
        var db = h("div", "sc-box"); body.appendChild(db);
        db.appendChild(h("div", "sc-eyebrow", "Awaiting your blessing"));
        db.appendChild(h("p", "", "A skill drafted from a scar never reaches the prompt until you bless it. A dismissed draft is kept, never deleted."));
        drafts.forEach(function (dr) { draftItem(db, dr); });
      }

      var sb = h("div", "sc-box"); body.appendChild(sb);
      sb.appendChild(h("div", "sc-eyebrow", "Standing scars"));
      var list = ladder.scars || [];
      if (!list.length) sb.appendChild(h("p", "", "No scars. The tissue is clean."));
      else sb.appendChild(h("p", "", "Each one rides every reply as a single line. Under each: whether your corrections of that kind stopped " +
        "after it was promoted, and what its check caught. When one no longer earns its place, ask the mind to retire it."));
      var ev = data.evidence || {};
      list.forEach(function (s) { scarItem(sb, s, ev[s.id]); });

      var orphans = ladder.orphans || [];
      if (orphans.length) {
        var ob = h("div", "sc-box"); body.appendChild(ob);
        ob.appendChild(h("div", "sc-eyebrow", "Skills whose scar is gone"));
        ob.appendChild(h("p", "", "Their reason was retired. A blessed one still rides the prompt until it is removed from skills/."));
        orphans.forEach(function (o) {
          var it = h("div", "sc-item"); ob.appendChild(it);
          var row = h("div", "sc-row"); it.appendChild(row);
          row.appendChild(h("span", "sc-title", o.slug));
          row.appendChild(h("span", "sc-meta", (o.scar_id ? "was " + o.scar_id + " · " : "") + (o.state === "draft" ? "draft" : "blessed")));
        });
      }
    }

    load();
  }

  window.AeScars = { mount: mount, refresh: refresh };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", refresh);
  else refresh();
})();
