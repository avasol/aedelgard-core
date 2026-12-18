/**
 * THE LOCKED DOOR's key, on the Keys page (tower/login_routes.py).
 * GET /api/tower/password says where the password comes from; POST sets
 * TOWER_PASSWORD in the .env. The POST carries the per-boot reveal token and is
 * refused from any other machine. Text lands through textContent only.
 */
(function () {
  "use strict";
  var box = document.getElementById("towerPassword");
  if (!box) return;
  var source = document.getElementById("tpSource");
  var input = document.getElementById("tpNew");
  var save = document.getElementById("tpSave");
  var msg = document.getElementById("tpMsg");
  var SAYS = {
    env: "Set (TOWER_PASSWORD in the .env).",
    generated: "Not chosen yet: a generated one is in the tower_password file beside the .env.",
    none: "Not set. None is needed until a browser on another machine opens this Tower."
  };

  function say(text, cls) {
    msg.textContent = text || "";
    msg.className = "msg" + (cls ? " " + cls : "");
  }

  function load() {
    fetch("/api/tower/password")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { source.textContent = d ? (SAYS[d.source] || "") : ""; })
      .catch(function () {});
  }

  save.onclick = function () {
    var tok = (document.querySelector('meta[name="ae-reveal-token"]') || {}).content || "";
    save.disabled = true;
    fetch("/api/tower/password", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Aedelgard-Reveal-Token": tok },
      body: JSON.stringify({ password: input.value })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (res.ok) {
          input.value = "";
          say("Saved. Browsers on other machines now log in with this password.", "ok");
          load();
        } else {
          say((res.d && res.d.error) || "Not saved.", "err");
        }
      })
      .catch(function () { say("Not saved: the Tower did not answer.", "err"); })
      .then(function () { save.disabled = false; });
  };

  load();
})();
