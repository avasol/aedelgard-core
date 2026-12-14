/**
 * THE UPGRADE, after — the KG repair the user approves, a closed palace after
 * a failed update, and the 30-day note that the pre-update copy can go
 * (GET /api/palace/upgrade, tower/palace_upgrade_routes.py).
 *
 * Nothing here changes memory without a click. Loaded like every other
 * signal-<name>.js (tower/next_ui.py signal_scripts). Every string lands
 * through textContent, never as markup.
 */
(function () {
  "use strict";
  var ID = "palaceUpgrade";
  var API = "/api/palace/upgrade";

  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (text) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }
  function post(path, body) {
    return fetch(path, {method: "POST", headers: {"Content-Type": "application/json"},
                        body: JSON.stringify(body || {})}).then(function (r) { return r.json(); });
  }
  function button(label, fn) {
    var b = el("button", label);
    b.type = "button";
    b.onclick = fn;
    return b;
  }
  function day(iso) { return (iso || "").slice(0, 10); }

  function style() {
    if (document.getElementById(ID + "Css")) return;
    var css = el("style");
    css.id = ID + "Css";
    css.textContent =
      "#palaceUpgrade{position:sticky;top:0;z-index:58;padding:9px 14px;font-size:12.5px;line-height:1.45;" +
      "background:rgba(var(--accent-rgb,200,160,90),.10);border-bottom:1px solid rgba(var(--accent-rgb,200,160,90),.4);" +
      "color:var(--ink-strong,#f3ead8)}#palaceUpgrade ul{margin:4px 0 0 18px;padding:0}" +
      "#palaceUpgrade button{background:none;border:1px solid var(--line,#5a4d3a);border-radius:6px;color:inherit;" +
      "font:inherit;font-size:11.5px;padding:3px 9px;cursor:pointer;margin:6px 8px 0 0}" +
      "#palaceUpgrade .pu-note{opacity:.75;font-size:11.5px;margin-top:4px}";
    document.head.appendChild(css);
  }

  function draw(d) {
    var old = document.getElementById(ID);
    if (old) old.remove();
    if (!d) return;
    var hidden = sessionStorage.getItem(ID + "Hidden") === "1";
    var c = d.kg_candidates || [];
    var stale = (d.backups || []).filter(function (b) { return b.age_days >= 30; });
    if (!d.failed && !c.length && (hidden || !stale.length)) return;
    style();
    var bar = el("div");
    bar.id = ID;
    bar.setAttribute("role", "status");

    if (d.failed) {
      bar.appendChild(el("b", "Your memories are closed. "));
      bar.appendChild(document.createTextNode(
        "The last memory update stopped and everything was put back as it was. Recall uses your journal " +
        "until the update works. Restart Aedelgard to try again."));
      if (d.failed.error) bar.appendChild(el("div", d.failed.error, "pu-note"));
    }
    if (c.length) {
      bar.appendChild(el("div", "Your mind once saved a newer name or model in a way that marked it as past:"));
      var ul = el("ul");
      c.forEach(function (x) {
        ul.appendChild(el("li", x.object_name + " (saved " + day(x.extracted_at) + ") was saved after " +
          x.open_name + " but shows as ended (" + x.subject_name + ", " + x.predicate + ")."));
      });
      bar.appendChild(ul);
      bar.appendChild(el("div", "Make the newer one current? Every change is recorded and can be undone."));
      var ids = c.map(function (x) { return x.id; });
      bar.appendChild(button("Fix these", function () {
        post("/api/palace/kg-repair", {ids: ids}).then(function (r) {
          poll();
          var n = (r.repaired || []).length;
          var done = el("div", "Fixed " + n + ". ", "pu-note");
          done.appendChild(button("Undo", function () { post("/api/palace/kg-repair/undo").then(poll); }));
          document.body.insertBefore(done, document.body.firstChild);
          setTimeout(function () { done.remove(); }, 60000);
        });
      }));
      bar.appendChild(button("Leave as is", function () {
        post("/api/palace/kg-repair/dismiss", {ids: ids}).then(poll);
      }));
    }
    if (stale.length && !hidden) {
      bar.appendChild(el("div", "The copy made before the memory update is " + Math.floor(stale[0].age_days) +
        " days old and can go if everything looks right: " + stale[0].path, "pu-note"));
      bar.appendChild(button("Hide", function () { sessionStorage.setItem(ID + "Hidden", "1"); poll(); }));
    }
    document.body.insertBefore(bar, document.body.firstChild);
  }

  function poll() {
    fetch(API).then(function (r) { return r.ok ? r.json() : null; }).then(draw).catch(function () {});
  }
  poll();
})();
