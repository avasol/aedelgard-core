/* WHEN SOMETHING HAPPENS — the second list in the Routines door
 * (aedelgard-nav.js, door "routines"), between the heartbeat and the shelves.
 *
 * A schedule makes the mind act on a clock; these make it act when something
 * happens outside. Each row is one plain sentence the person can read and
 * switch: "When a check fails on a pull request you watch, wake the mind."
 *
 *   GET  /api/github/wake    GitHub's rules, whether it is connected, the spend
 *   POST /api/github/rules   {id, then}: one rule; the list is redrawn from the
 *                            body's own answer
 *   GET  /api/github/workflow  the drop-in Actions workflow file
 *   GET  /api/azure/wake     the same for Azure DevOps (tower/azure_routes.py)
 *   POST /api/azure/rules
 *
 * GitHub and Azure DevOps are the sources; each shows once it is connected on
 * the Keys page. Until one is, the list is empty and says where to connect. How each wake ended is in the activity
 * rail's Mind lane (harness/wake_outcomes.py).
 *
 * A signal script (docs/SPEC_signal_convoy.md section 0): one IIFE, no
 * dependencies, its own CSS on the livery tokens, nothing fetched from
 * another host.
 */
(function () {
  "use strict";

  var CSS = [
    ".wh{min-width:0}",
    ".wh p{margin:0 0 8px;color:var(--muted);font-size:13px;line-height:1.55}",
    ".wh h3{margin:0;font-size:17px;font-weight:600;color:var(--ink-strong)}",
    ".wh-tag{font-size:12px;color:var(--muted);margin:2px 0 12px}",
    ".wh-src{margin-top:12px;padding-top:12px;border-top:1px solid var(--line)}",
    ".wh-src b{font-size:14px;color:var(--ink-strong)}",
    ".wh-rule{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;padding:8px 0;border-top:1px solid rgba(var(--ink-rgb),.08);font-size:13.5px;color:var(--ink)}",
    ".wh-rule:first-of-type{border-top:0}",
    ".wh-rule select{font:inherit;font-size:13px;height:30px;padding:0 8px;border-radius:8px;background:var(--surface-2);color:var(--ink-strong);border:1px solid var(--line)}",
    ".wh-rule select option{background:var(--surface-2);color:var(--ink)}",
    ".wh-rule[data-then=merge] select{border-color:var(--amber);color:var(--amber)}",
    ".wh-rule[data-then=log]{color:var(--muted)}",
    ".wh-btn{font:inherit;font-size:12.5px;cursor:pointer;height:30px;padding:0 12px;border-radius:8px;background:transparent;border:1px solid rgba(var(--ink-rgb),.3);color:var(--ink)}",
    ".wh .wh-foot{font-size:12px;margin-top:10px}",
    ".wh .wh-foot a{color:var(--amber)}",
    ".wh .wh-say{font-size:12.5px;color:var(--amber)}.wh-say:empty{display:none}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  var SOURCES = {
    github: { id: "whGithub", name: "GitHub", rules: "/api/github/rules",
              merge: "The mind may now merge a pull request it watches once every check is green. It still says what it did." },
    azure: { id: "whAzure", name: "Azure DevOps", rules: "/api/azure/rules",
             merge: "The mind may now complete a pull request it watches once every build passes. It still says what it did." }
  };

  function source(kind, slot, st, say) {
    var S = SOURCES[kind];
    slot.textContent = "";
    var src = h("div", "wh-src"); src.id = S.id; slot.appendChild(src);
    src.appendChild(h("b", null, S.name));
    var w = st.watching || {};
    var watched = (w.prs || []).concat(w.repos || [], w.pipelines || []);
    src.appendChild(h("div", "wh-tag",
      (st.door === "poll" ? "asked every 5 minutes" : S.name + " calls this Tower") + " · $" +
      Number(st.spent_usd || 0).toFixed(2) + " of $" + Number(st.cap_usd || 0).toFixed(2) + " this month · " +
      (watched.length ? "watching " + watched.join(", ") : "watching nothing yet: the mind watches a pull request after it opens one")));
    (st.rules || []).forEach(function (r) {
      var row = h("div", "wh-rule"); row.dataset.rule = r.id; row.dataset.then = r.then;
      row.appendChild(h("span", null, "When " + r.when.charAt(0).toLowerCase() + r.when.slice(1) + ","));
      var sel = h("select"); sel.setAttribute("aria-label", "What follows: " + r.when);
      r.options.forEach(function (o) { var op = h("option", null, o.label); op.value = o.id; sel.appendChild(op); });
      sel.value = r.then;
      sel.addEventListener("change", function () {
        sel.disabled = true;
        fetch(S.rules, { method: "POST", headers: { "Content-Type": "application/json" },
                                     body: JSON.stringify({ id: r.id, then: sel.value }) })
          .then(function (resp) { return resp.json().then(function (j) { if (!resp.ok) throw new Error(j.error || resp.status); return j; }); })
          .then(function (now) { source(kind, slot, now, say); say(sel.value === "merge" ? S.merge : ""); })
          .catch(function (e) { sel.disabled = false; sel.value = r.then; say("Not changed: " + e.message); });
      });
      row.appendChild(sel);
      src.appendChild(row);
    });
    if (kind !== "github") return;
    var foot = h("p", "wh-foot");
    foot.appendChild(document.createTextNode("A repo with no checks? Drop "));
    var a = h("a", null, "this workflow file"); a.href = "/api/github/workflow"; a.setAttribute("download", "aedelgard-checks.yml");
    foot.appendChild(a);
    foot.appendChild(document.createTextNode(" into its .github/workflows/ folder: it runs the repo's tests on every pull request, and the result reaches the mind through the rules above. Spend stops at the cap set on the Keys page."));
    src.appendChild(foot);
  }

  function empty(slot) {
    slot.textContent = "";
    var p = h("p", null, "Nothing here yet. Connect GitHub under GitHub accounts, or Azure DevOps in its own section, on the Keys page, and what happens on what the mind watches shows up here as rules you can switch. ");
    var b = h("button", "wh-btn", "Open Keys"); b.type = "button";
    b.addEventListener("click", function () { if (window.AeKeychain) window.AeKeychain.open(); });
    p.appendChild(b);
    slot.appendChild(p);
  }

  function mount(host) {
    if (!host) return;
    if (!document.getElementById("aeWhenCss")) {
      var st = h("style"); st.id = "aeWhenCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    var card = h("div", "mwc-card wh"); card.id = "aeWhenView"; host.appendChild(card);
    card.appendChild(h("h3", null, "When something happens"));
    card.appendChild(h("div", "wh-tag", "A schedule makes the mind act on a clock. These make it act when something happens outside."));
    var said = h("p", "wh-say"); said.setAttribute("role", "status"); card.appendChild(said);
    var gh = h("div"), az = h("div"); card.appendChild(gh); card.appendChild(az);
    function say(t) { said.textContent = t || ""; }
    function get(url) { return fetch(url).then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }); }
    var answered = 0, on = 0;
    [["github", gh], ["azure", az]].forEach(function (src) {
      get("/api/" + src[0] + "/wake").then(function (st) {
        if (st && st.door !== "off") { if (!on++) gh.textContent = ""; source(src[0], src[1], st, say); }
        if (++answered === 2 && !on) empty(gh);
      });
    });
  }

  window.AeWhenMount = mount;
})();
