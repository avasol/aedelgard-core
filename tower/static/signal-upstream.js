/**
 * THE UPSTREAM WATCH — the maintainer's notice when upstream mempalace and
 * this body's mempalace differ (GET /api/upstream/mempalace,
 * tower/upstream_routes.py, harness/upstream_watch.py).
 *
 * Shown only on a machine that opted in; elsewhere the route answers
 * {"enabled": false} and nothing is drawn. Harness UI, outside the
 * conversation: the model never sees it. It never upgrades anything. Loaded
 * like every other signal-<name>.js (tower/next_ui.py signal_scripts).
 * Every string lands through textContent, never as markup.
 */
(function () {
  "use strict";
  var ID = "upstreamWatch";
  var API = "/api/upstream/mempalace";

  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (text) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }

  function decide(action, version) {
    return fetch(API + "/decision", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({action: action, version: version})
    }).then(function (r) { return r.ok ? r.json() : null; });
  }

  function style() {
    if (document.getElementById(ID + "Css")) return;
    var css = el("style");
    css.id = ID + "Css";
    css.textContent =
      "#upstreamWatch{position:sticky;top:0;z-index:59;padding:9px 14px;font-size:12.5px;line-height:1.45;" +
      "background:rgba(var(--accent-rgb,200,160,90),.12);border-bottom:1px solid rgba(var(--accent-rgb,200,160,90),.45);" +
      "color:var(--ink-strong,#f3ead8)}" +
      "#upstreamWatch .uw-row{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px;align-items:center}" +
      "#upstreamWatch button,#upstreamWatch a{background:none;border:1px solid var(--line,#5a4d3a);border-radius:6px;" +
      "color:inherit;font:inherit;font-size:11.5px;padding:3px 9px;cursor:pointer;text-decoration:none}" +
      "#upstreamWatch button[disabled]{opacity:.5;cursor:not-allowed}" +
      "#upstreamWatch code{display:block;margin-top:6px;font-family:'JetBrains Mono',monospace;font-size:11.5px;" +
      "white-space:pre-wrap;user-select:all}" +
      "#upstreamWatch .uw-note{opacity:.75;font-size:11.5px}";
    document.head.appendChild(css);
  }

  function draw(d) {
    var old = document.getElementById(ID);
    if (old) old.remove();
    if (!d || !d.enabled || !d.show) return;
    style();
    var o = d.options || {};
    var bar = el("div");
    bar.id = ID;
    bar.setAttribute("role", "status");
    var head = el("b", "Upstream MemPalace " + d.latest + " is out. ");
    bar.appendChild(head);
    bar.appendChild(document.createTextNode(
      "This body runs " + d.installed + (d.newer ? "" : " (newer than PyPI's latest)") + ". Nothing changes until you choose."));
    if (d.offline) bar.appendChild(el("div", "Last check failed (offline?): showing the last known release.", "uw-note"));

    var row = el("div", "", "uw-row");
    if (o.release_notes) {
      var a = el("a", "Release notes");
      a.href = o.release_notes;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.onclick = function () { decide("notes", d.latest); };
      row.appendChild(a);
    }
    var cmd = null;
    if (o.upgrade_test) {
      var test = el("button", "Upgrade test on a palace copy");
      test.type = "button";
      test.onclick = function () {
        decide("upgrade_test", d.latest);
        if (!cmd) {
          cmd = el("code", o.upgrade_test);
          bar.appendChild(cmd);
        }
      };
      row.appendChild(test);
    }
    var up = el("button", "Upgrade");
    up.type = "button";
    var sup = o.upgrade && o.upgrade.supported;
    up.disabled = !sup;
    if (!sup && o.upgrade) up.title = o.upgrade.why || "";
    if (sup) up.onclick = function () {
      bar.appendChild(el("div", "Install the body release built on mempalace " + d.latest +
        ". This notice never installs anything itself.", "uw-note"));
    };
    row.appendChild(up);
    var snooze = el("button", "Snooze " + (o.snooze_days || 7) + " days");
    snooze.type = "button";
    snooze.onclick = function () { decide("snooze", d.latest).then(draw); };
    row.appendChild(snooze);
    var ignore = el("button", "Ignore " + d.latest);
    ignore.type = "button";
    ignore.onclick = function () { decide("ignore", d.latest).then(draw); };
    row.appendChild(ignore);
    bar.appendChild(row);
    if (!sup && o.upgrade && o.upgrade.why) bar.appendChild(el("div", o.upgrade.why, "uw-note"));
    document.body.insertBefore(bar, document.body.firstChild);
  }

  function poll() {
    fetch(API)
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(draw)
      .catch(function () {});
  }

  poll();
  setInterval(poll, 60 * 60 * 1000);
})();
