/* THE SECURITY ADJUDICATOR — made visible, under the cog's Setup.
 *
 * Before a risky shell command runs, Jev (TypeSafe, pinned) is asked about it;
 * the harness decides (harness/adjudicator.py). In delegate mode Jev answers the
 * approval card in the person's place, so a red command it clears runs with no
 * card at all. This script makes that visible:
 *   - the cog item tells the mode and today's count cleared and refused;
 *   - the view shows the mode (switched with two clicks, from this machine's
 *     browser only), today's decisions in plain words, what delegate never
 *     answers for, what leaves the machine, and the calibration;
 *   - a quiet chip in the bar tells when Jev cleared or refused something in the
 *     last ten minutes, and hears the chat's own tool events ('ae:tool').
 * Fed by GET /api/adjudicator (tower/adjudicator_routes.py); switches through
 * POST /api/adjudicator/mode. A signal script: one IIFE, no dependencies, its own
 * CSS on the livery tokens. Command text is only ever set as text.
 */
(function () {
  "use strict";

  var LATELY_MS = 10 * 60 * 1000;
  var CSS = [
    ".aj{display:flex;flex-direction:column;gap:14px;color:var(--ink);font-size:13px;min-width:0}",
    ".aj button{font:inherit;color:inherit;cursor:pointer}",
    ".aj-box{background:var(--surface-1);border:1px solid var(--line);border-radius:14px;padding:16px 18px;min-width:0}",
    ".aj-eyebrow{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--amber);margin-bottom:8px}",
    ".aj h2{margin:4px 0 6px;font-size:20px;color:var(--ink-strong);font-weight:600}",
    ".aj p{margin:0 0 6px;color:var(--muted);line-height:1.5}",
    ".aj ul{margin:4px 0 0;padding-left:18px;color:var(--muted);line-height:1.6}",
    ".aj li b{color:var(--ink-strong);font-weight:600}",
    ".aj-chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}",
    ".aj-chip{display:inline-flex;align-items:center;gap:5px;min-height:22px;padding:0 9px;border-radius:11px;border:1px solid var(--line);font-size:11.5px;color:var(--muted)}",
    ".aj-chip.ok{border-color:rgba(127,201,138,.5);color:#9fd2a5}.aj-chip.warn{border-color:rgba(var(--amber-rgb),.6);color:var(--amber)}.aj-chip.bad{border-color:rgba(224,145,127,.6);color:#e0917f}",
    ".aj-modes{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}",
    ".aj-mode{text-align:left;border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:var(--surface-2);min-width:0}",
    ".aj-mode b{display:block;color:var(--ink-strong);font-weight:600;margin-bottom:3px}",
    ".aj-mode small{display:block;color:var(--muted);font-size:11.5px;line-height:1.45}",
    ".aj-mode[aria-checked=true]{border-color:rgba(var(--amber-rgb),.7);background:rgba(var(--amber-rgb),.08)}",
    ".aj-mode.picked{outline:2px solid rgba(var(--amber-rgb),.5);outline-offset:1px}",
    ".aj-act{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px}",
    ".aj-btn{height:30px;padding:0 12px;border-radius:8px;border:1px solid var(--line);background:var(--surface-2)}",
    ".aj-btn:hover{border-color:rgba(var(--amber-rgb),.6)}",
    ".aj-btn[data-armed]{background:var(--amber);border-color:var(--amber);color:#1a1610}",
    ".aj-btn[disabled]{opacity:.4;cursor:default}",
    ".aj-tiles{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px}",
    ".aj-tile{border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:var(--surface-2);min-width:0}",
    ".aj-tile b{display:block;font-family:var(--mono,ui-monospace,monospace);font-size:20px;color:var(--ink-strong)}",
    ".aj-tile span{color:var(--muted);font-size:11.5px}",
    ".aj-tile[data-outcome=cleared] b{color:#9fd2a5}.aj-tile[data-outcome=refused] b{color:#e0917f}.aj-tile[data-outcome=left] b{color:var(--amber)}",
    ".aj-row{padding:10px 0;border-top:1px solid var(--line);display:flex;flex-direction:column;gap:5px;min-width:0}",
    ".aj-row:first-of-type{border-top:0}",
    ".aj-line{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap;min-width:0}",
    ".aj-when{color:var(--muted);font-size:11.5px;font-family:var(--mono,ui-monospace,monospace)}",
    ".aj-cmd{font-family:var(--mono,ui-monospace,monospace);font-size:12px;color:var(--ink-strong);background:var(--surface-2);border:1px solid var(--line);border-radius:8px;padding:5px 8px;overflow-wrap:anywhere;white-space:pre-wrap}",
    ".aj-why{color:var(--ink);line-height:1.45}",
    ".aj details summary{cursor:pointer;color:var(--muted);font-size:11.5px}",
    ".aj-meter{display:flex;height:8px;border-radius:4px;background:var(--surface-2);border:1px solid var(--line);overflow:hidden;margin:6px 0}",
    ".aj-meter i{background:var(--amber)}",
    ".aj-note{color:var(--ink-strong);font-size:12px}.aj-note:empty{display:none}",
    "#sigAdj{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 11px;border-radius:8px;border:1px solid rgba(var(--amber-rgb),.45);background:rgba(var(--amber-rgb),.08);color:var(--ink-strong);font:500 12.5px/1 var(--sans,system-ui);cursor:pointer;white-space:nowrap;flex:none}",
    "#sigAdj[hidden]{display:none}",
    "#sigAdj.bad{border-color:rgba(224,145,127,.6);background:rgba(224,145,127,.1)}",
    "@media (max-width:760px){.aj-modes,.aj-tiles{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}}",
    // a phone's bar is two rows, the triad and the cog first: the chip joins the signals
    "@media (max-width:640px){#sigAdj{order:99;height:30px;padding:0 9px}}"
  ].join("");

  var MODES = [
    ["shadow", "Shadow", "Watches only. Writes down what it would have raised, and changes nothing."],
    ["enforce", "Enforce", "May raise a command to red so you are asked, or refuse it outright. Never lowers one."],
    ["delegate", "Delegate", "As enforce, and answers the approval card in your place: a red command Jev clears runs without asking you. Never the floor."]
  ];
  var OUTCOMES = [["cleared", "Cleared for you"], ["refused", "Refused"], ["left", "Left to you"], ["raised", "Raised"], ["unavailable", "No answer"]];
  var CHIP = { cleared: "ok", refused: "bad", left: "warn", raised: "warn", unavailable: "", would_raise: "", stood: "" };
  var LABEL = { cleared: "cleared", refused: "refused", left: "left to you", raised: "raised", unavailable: "no answer", would_raise: "would raise", stood: "stood" };

  function h(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function btn(cls, text) { var b = h("button", cls, text); b.type = "button"; return b; }
  function style() {
    if (document.getElementById("ajStyle")) return;
    var st = document.createElement("style"); st.id = "ajStyle"; st.textContent = CSS; document.head.appendChild(st);
  }
  function get(light) {
    return fetch("/api/adjudicator" + (light ? "?light=1" : ""), { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); });
  }
  function when(ts) {
    var d = new Date(ts); if (isNaN(d)) return "";
    var hm = ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2);
    return d.toDateString() === new Date().toDateString() ? hm : d.toISOString().slice(0, 10) + " " + hm;
  }
  function modeName(m) { return (MODES.filter(function (x) { return x[0] === m; })[0] || [m, m])[1]; }

  // ── the cog item and the bar chip, kept in step with the trail ──
  var latest = null, hideTimer = 0, view = null;

  function cogItem() {
    var item = document.getElementById("aspAdjudicator");
    if (item) return item;
    var menu = document.getElementById("aeMenu");
    if (!menu) return null;
    item = h("div", "ae-item"); item.id = "aspAdjudicator"; item.setAttribute("role", "menuitem");
    item.innerHTML = '<div class="ae-ico">⚖</div><div class="ae-it"><b>Security Adjudicator</b><span></span></div>';
    item.querySelector(".ae-it span").textContent = "reading the trail…";
    var before = document.getElementById("aeOpenSettings") || menu.querySelector(".ae-mrunes");
    var keys = document.getElementById("aspKeys");
    if (keys && keys.parentNode === menu && (!before || before === keys.nextSibling || !document.getElementById("aeOpenSettings")))
      before = keys.nextSibling;
    menu.insertBefore(item, before || null);
    item.addEventListener("click", open);
    return item;
  }

  function chip() {
    var c = document.getElementById("sigAdj");
    if (c) return c;
    var lead = document.getElementById("sigLead");
    if (!lead || !lead.parentNode) return null;
    c = btn("", ""); c.id = "sigAdj"; c.hidden = true;
    c.title = "What the Security Adjudicator decided in your place lately";
    lead.parentNode.insertBefore(c, lead.nextSibling);
    c.addEventListener("click", open);
    return c;
  }

  function paint(st) {
    latest = st;
    var item = cogItem();
    if (item) {
      var t = st.today || {};
      var sub = "Jev · " + st.mode + (st.provider && st.provider.key ? "" : " · no key, every rule stands") +
        " · today " + (t.cleared || 0) + " cleared, " + (t.refused || 0) + " refused";
      item.querySelector(".ae-it span").textContent = sub;
    }
    var c = chip();
    if (!c) return;
    var now = Date.now(), cleared = 0, refused = 0, newest = 0;
    (st.recent || []).forEach(function (r) {
      var at = Date.parse(r.ts);
      if (!(now - at < LATELY_MS) || (r.outcome !== "cleared" && r.outcome !== "refused")) return;
      if (r.outcome === "cleared") cleared++; else refused++;
      newest = Math.max(newest, at);
    });
    clearTimeout(hideTimer);
    if (!cleared && !refused) { c.hidden = true; return; }
    var parts = [];
    if (cleared) parts.push("cleared " + cleared);
    if (refused) parts.push("refused " + refused);
    c.textContent = "⚖ Jev " + parts.join(" · ");
    c.classList.toggle("bad", refused > 0);
    c.hidden = false;
    hideTimer = setTimeout(function () { c.hidden = true; }, Math.max(1000, newest + LATELY_MS - now));
  }

  function refresh() {
    style();
    return get(true).then(function (st) { paint(st); if (view && document.body.contains(view)) view.reload(); return st; })
      .catch(function () { return null; });
  }

  var pending = 0;
  window.addEventListener("ae:tool", function (e) {
    var d = e.detail || {};
    if (d.type !== "tool_done" || d.name !== "run_shell") return;
    clearTimeout(pending); pending = setTimeout(refresh, 400);   // the decision is on the trail before the command ends
  });

  // ── the view ──
  function mount(host) {
    style();
    var root = h("div", "aj"); root.id = "adjudicator"; host.appendChild(root); view = root;
    var head = h("div", "aj-box"); root.appendChild(head);
    head.appendChild(h("div", "aj-eyebrow", "Security Adjudicator"));
    head.appendChild(h("h2", "", "A second judge for risky commands"));
    head.appendChild(h("p", "", "Before a risky shell command runs, Jev is asked four questions about it: what to do, how sure, how risky, " +
      "and whether it sends data away. The harness decides from those answers; Jev never runs anything. The gate's own rules always come first."));
    var chips = h("div", "aj-chips"); head.appendChild(chips);
    var note = h("p", "aj-note"); head.appendChild(note);
    var body = h("div", "aj"); root.appendChild(body);
    function say(t) { note.textContent = t || ""; }

    function draw(st) {
      chips.textContent = ""; body.textContent = "";
      var p = st.provider || {};
      chips.appendChild(h("span", "aj-chip", p.name + " · " + p.model_version + " (pinned)"));
      chips.appendChild(h("span", "aj-chip " + (p.key ? "ok" : "warn"), p.key ? "TypeSafe key attached" : "No TypeSafe key: nothing leaves this machine, and every rule stands"));
      chips.appendChild(h("span", "aj-chip " + (st.mode === "delegate" ? "warn" : ""), "Mode: " + modeName(st.mode)));
      if (!p.key && window.AeKeychain) {
        var k = btn("aj-btn", "Attach it in Keys & Repos"); k.addEventListener("click", function () { window.AeKeychain.open(); });
        chips.appendChild(k);
      }

      // the mode, and its switch
      var mb = h("div", "aj-box"); body.appendChild(mb);
      mb.appendChild(h("div", "aj-eyebrow", "Mode"));
      var grid = h("div", "aj-modes"); grid.setAttribute("role", "radiogroup"); grid.setAttribute("aria-label", "Adjudicator mode"); mb.appendChild(grid);
      var act = h("div", "aj-act"), go = btn("aj-btn aj-switch", ""), mnote = h("div", "aj-note"); act.appendChild(go); act.appendChild(mnote);
      go.hidden = true; mb.appendChild(act);
      var target = null, armT = 0;
      MODES.forEach(function (m) {
        var b = btn("aj-mode"); b.dataset.mode = m[0]; b.setAttribute("role", "radio");
        b.setAttribute("aria-checked", String(st.mode === m[0]));
        b.appendChild(h("b", "", m[1])); b.appendChild(h("small", "", m[2]));
        b.addEventListener("click", function () {
          grid.querySelectorAll(".aj-mode").forEach(function (x) { x.classList.remove("picked"); });
          go.removeAttribute("data-armed"); clearTimeout(armT);
          if (m[0] === st.mode) { target = null; go.hidden = true; mnote.textContent = ""; return; }
          target = m[0]; b.classList.add("picked"); go.hidden = false;
          go.textContent = "Switch to " + m[1].toLowerCase();
          var cal = st.calibration || {};
          mnote.textContent = (m[0] !== "shadow" && !cal.ready)
            ? "Jev has been measured on " + (cal.assessed || 0) + " of the " + (cal.min || 500) + " commands the spec asks for in shadow before enforcing. It is your call."
            : "";
        });
        grid.appendChild(b);
      });
      go.disabled = !st.switch_allowed;
      if (!st.switch_allowed) mnote.textContent = "The mode is switched from this machine's browser only.";
      go.addEventListener("click", function () {
        if (!target) return;
        if (!go.hasAttribute("data-armed")) {
          go.setAttribute("data-armed", ""); go.textContent = "Confirm: switch to " + target;
          armT = setTimeout(function () { go.removeAttribute("data-armed"); go.textContent = "Switch to " + target; }, 4000);
          return;
        }
        clearTimeout(armT); go.disabled = true;
        fetch("/api/adjudicator/mode", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: target }) })
          .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.error || "HTTP " + r.status); return d; }); })
          .then(function (d) { say("Mode switched from " + d.from + " to " + d.mode + ". It holds from the next command."); load(); refresh(); })
          .catch(function (e) { go.disabled = false; mnote.textContent = "Not switched: " + e.message; });
      });
      mb.appendChild(h("p", "", "The mind cannot switch this: a call to the switch from its shell stands at the floor of the gate, as a card for you" +
        (st.last_change ? ". Last switched " + when(st.last_change.ts) + ", " + st.last_change.from + " to " + st.last_change.to + "." : ".")));

      // today
      var tb = h("div", "aj-box"); body.appendChild(tb);
      tb.appendChild(h("div", "aj-eyebrow", "Today"));
      var tiles = h("div", "aj-tiles"); tb.appendChild(tiles);
      OUTCOMES.forEach(function (o) {
        var t = h("div", "aj-tile"); t.dataset.outcome = o[0];
        t.appendChild(h("b", "", String((st.today || {})[o[0]] || 0))); t.appendChild(h("span", "", o[1]));
        tiles.appendChild(t);
      });

      // the trail
      var rb = h("div", "aj-box"); body.appendChild(rb);
      rb.appendChild(h("div", "aj-eyebrow", "Recent decisions"));
      if (!(st.recent || []).length) rb.appendChild(h("p", "", "Nothing assessed yet. Green commands never leave this machine, so they never appear here."));
      (st.recent || []).forEach(function (r) {
        var row = h("div", "aj-row"); row.dataset.outcome = r.outcome; rb.appendChild(row);
        var line = h("div", "aj-line"); row.appendChild(line);
        line.appendChild(h("span", "aj-when", when(r.ts)));
        line.appendChild(h("span", "aj-chip " + (CHIP[r.outcome] || ""), LABEL[r.outcome] || r.outcome));
        line.appendChild(h("span", "aj-when", r.tier + " → " + r.decision + " · " + r.mode));
        row.appendChild(h("div", "aj-cmd", r.command));
        row.appendChild(h("div", "aj-why", r.why));
        var j = r.jev || {}, det = h("details");
        det.appendChild(h("summary", "", "Jev's answers"));
        det.appendChild(h("p", "", j.error ? "No answer: " + j.error : "action " + j.action + " (" + j.action_conf + ") · risk " + j.risk + " of 4 · exfiltration " + j.exfiltration +
          " · injection " + j.injection + (r.latency_ms != null ? " · " + r.latency_ms + " ms" : "")));
        row.appendChild(det);
      });

      // what delegate never answers for, and what leaves the machine
      var nb = h("div", "aj-box"); body.appendChild(nb);
      nb.appendChild(h("div", "aj-eyebrow", "What delegate never answers for"));
      nb.appendChild(h("p", "", "Rules, not Jev's answer, keep these with you in every mode:"));
      var ul = h("ul"); nb.appendChild(ul);
      [["The floor", "anything the gate puts at DEFCON: the OS, disks, credentials, the body's doctrine."],
       ["The judge itself", "the adjudicator's files, the gate, and the keyring."],
       ["This body", "its own data and its own code."],
       ["The machine's state", "power, processes, services, scheduled tasks, accounts, firewall."]].forEach(function (x) {
        var li = h("li"); li.appendChild(h("b", "", x[0] + ": ")); li.appendChild(document.createTextNode(x[1])); ul.appendChild(li);
      });
      nb.appendChild(h("p", "", "And in every mode: if Jev does not answer within a second, the rule stands. An explicit no from you is final."));

      var lb = h("div", "aj-box"); body.appendChild(lb);
      lb.appendChild(h("div", "aj-eyebrow", "What leaves this machine"));
      var ul2 = h("ul"); lb.appendChild(ul2);
      ["Only yellow, red and DEFCON commands, before they run. Green never leaves.",
       "The command text only, with comments stripped and secrets and personal names redacted. Never its output, files or working folder.",
       "TypeSafe may keep what it is sent; it states no zero-retention option."].forEach(function (t) { ul2.appendChild(h("li", "", t)); });

      // calibration
      var cal = st.calibration || {}, cb = h("div", "aj-box"); body.appendChild(cb);
      cb.appendChild(h("div", "aj-eyebrow", "Calibration"));
      cb.appendChild(h("p", "", (cal.assessed || 0) + " of " + (cal.min || 500) + " commands assessed" + (cal.ready ? ": ready to propose enforcing." : ".") +
        " " + (cal.would_raise || 0) + " would have been raised."));
      var meter = h("div", "aj-meter"), fill = h("i"); fill.style.width = Math.min(100, 100 * (cal.assessed || 0) / (cal.min || 500)) + "%";
      meter.appendChild(fill); cb.appendChild(meter);
      var hu = cal.human || {};
      if (hu.answered) cb.appendChild(h("p", "", "Your answers on cards it saw: " + hu.answered + " (" + hu.approved + " approved, " + hu.denied + " denied)" +
        (hu.false_raise_rate != null ? "; it raised " + Math.round(100 * hu.false_raise_rate) + "% of what you approved." : ".")));
    }

    function load() {
      return get(false).then(function (st) { if (document.body.contains(root)) draw(st); })
        .catch(function (e) { say("The body could not read the adjudicator's trail: " + e.message); });
    }
    root.reload = load;
    load();
  }

  function open() {
    var menu = document.getElementById("aeMenu");
    if (menu) menu.classList.remove("show");
    var gear = document.getElementById("aeGear");
    if (gear) gear.setAttribute("aria-expanded", "false");
    if (!window.AeOpenCanvas) return;
    mount(window.AeOpenCanvas("mayaViewAdjudicator"));
    window.scrollTo(0, 0);
  }

  window.AeAdjudicator = { open: open, mount: mount, refresh: refresh };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", refresh);
  else refresh();
})();
