/**
 * THE OPEN DOOR — a warning strip when this Tower is served off-host over
 * plain HTTP (GET /api/tower/exposure, tower/exposure_routes.py).
 *
 * Off-host, the Tower asks for its password (tower/login_routes.py), but a
 * password over plain HTTP crosses the network in the clear. Opening it to a
 * network is the operator's choice and keeps working; the page just says
 * plainly what that means. The strip can be hidden, but only until the next load. Loaded like
 * every other signal-<name>.js (tower/next_ui.py signal_scripts), so chat.html
 * is untouched. Every string lands through textContent, never as markup.
 */
(function () {
  "use strict";
  if (document.getElementById("towerExposure")) return;

  function strip(d) {
    var css = document.createElement("style");
    css.textContent =
      "#towerExposure{position:sticky;top:0;z-index:60;display:flex;align-items:center;gap:12px;" +
      "padding:8px 14px;background:rgba(var(--bad-rgb,200,80,80),.14);border-bottom:1px solid rgba(var(--bad-rgb,200,80,80),.5);" +
      "color:var(--ink-strong,#f3ead8);font-size:12.5px;line-height:1.4}" +
      "#towerExposure b{color:var(--bad,#e07a6a)}" +
      "#towerExposure code{font-family:'JetBrains Mono',monospace;font-size:11.5px}" +
      "#towerExposure .te-text{flex:1;min-width:0}" +
      "#towerExposure button{flex:none;background:none;border:1px solid var(--line,#5a4d3a);border-radius:6px;" +
      "color:inherit;font:inherit;font-size:11.5px;padding:3px 9px;cursor:pointer}";
    document.head.appendChild(css);

    var bar = document.createElement("div");
    bar.id = "towerExposure";
    bar.setAttribute("role", "alert");
    var text = document.createElement("div");
    text.className = "te-text";
    var head = document.createElement("b");
    head.textContent = "This Tower is open to the network over plain HTTP. ";
    text.appendChild(head);
    text.appendChild(document.createTextNode(d.auth
      ? "It answers at " + d.reached_as + " behind a password, but the password and everything after it " +
        "cross the network unencrypted, so anyone on the path can read them or reuse the login. For one machine, keep "
      : "It answers at " + d.reached_as + " with no login, so anyone who can reach that address can run turns " +
        "with shell access and read what passes here. For one machine, keep "));
    var code = document.createElement("code");
    code.textContent = "TOWER_HOST=127.0.0.1";
    text.appendChild(code);
    text.appendChild(document.createTextNode(
      " and reach it through an SSH tunnel. To share it on purpose, put TLS in front of it."));
    bar.appendChild(text);
    var hide = document.createElement("button");
    hide.type = "button";
    hide.textContent = "Hide until reload";
    hide.onclick = function () { bar.remove(); };
    bar.appendChild(hide);
    document.body.insertBefore(bar, document.body.firstChild);
  }

  fetch("/api/tower/exposure")
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (d) { if (d && d.warn) strip(d); })
    .catch(function () {});
})();
