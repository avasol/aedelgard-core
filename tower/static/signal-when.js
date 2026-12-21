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
 *
 * GitHub is the first source. Until it is connected on the Keys page the list
 * is empty and says where to connect. How each wake ended is in the activity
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

  function github(slot, st, say) {
    slot.textContent = "";
    var src = h("div", "wh-src"); src.id = "whGithub"; slot.appendChild(src);
    src.appendChild(h("b", null, "GitHub"));
    var w = st.watching || { prs: [], repos: [] };
    var watched = w.prs.concat(w.repos);
    src.appendChild(h("div", "wh-tag",
      (st.door === "poll" ? "asked every 5 minutes" : "GitHub calls this Tower") + " · $" +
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
        fetch("/api/github/rules", { method: "POST", headers: { "Content-Type": "application/json" },
                                     body: JSON.stringify({ id: r.id, then: sel.value }) })
          .then(function (resp) { return resp.json().then(function (j) { if (!resp.ok) throw new Error(j.error || resp.status); return j; }); })
          .then(function (now) { github(slot, now, say); say(sel.value === "merge" ? "The mind may now merge a pull request it watches once every check is green. It still says what it did." : ""); })
          .catch(function (e) { sel.disabled = false; sel.value = r.then; say("Not changed: " + e.message); });
      });
      row.appendChild(sel);
      src.appendChild(row);
    });
    var foot = h("p", "wh-foot");
    foot.appendChild(document.createTextNode("A repo with no checks? Drop "));
    var a = h("a", null, "this workflow file"); a.href = "/api/github/workflow"; a.setAttribute("download", "aedelgard-checks.yml");
    foot.appendChild(a);
    foot.appendChild(document.createTextNode(" into its .github/workflows/ folder: it runs the repo's tests on every pull request, and the result reaches the mind through the rules above. Spend stops at the cap set on the Keys page."));
    src.appendChild(foot);
  }

  function empty(slot) {
    slot.textContent = "";
    var p = h("p", null, "Nothing here yet. Connect GitHub under GitHub accounts on the Keys page, and comments, reviews, checks, merges and releases on what the mind watches show up here as rules you can switch. ");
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
    var slot = h("div"); card.appendChild(slot);
    function say(t) { said.textContent = t || ""; }
    fetch("/api/github/wake").then(function (r) { return r.ok ? r.json() : null; })
      .then(function (st) { if (st && st.door !== "off") github(slot, st, say); else empty(slot); })
      .catch(function () { empty(slot); });
  }

  window.AeWhenMount = mount;
})();
