/* KEYS & REPOS — the keychain viewer, under the gear.
 *
 * Every secret the body holds, masked to its last four characters. A secret is
 * shown only by a deliberate click on its eye (POST /api/keychain/reveal, this
 * machine only), and hides itself again after AE_REVEAL_MS (30 s), when the tab
 * is hidden, or when the page is left. Copy works only while it is shown.
 * Delete asks twice. A GitHub token can be replaced in place and checked with
 * GitHub itself — no model is asked, so a check costs no prompt. New brain,
 * channel and capability keys and GitHub accounts are attached here too, so
 * nothing in the shell needs the old /keys page.
 *
 * Fed by GET /api/keychain (tower/keychain_routes.py) and, for the slots that
 * can still be attached, GET /api/keys; attaching, deleting, replacing and key
 * tests use the existing /api/keys routes. GitHub wakes (what happens on
 * GitHub wakes the mind) are connected under GitHub accounts: a door, the
 * account it reads with, the mandatory monthly cap and, for the webhook door,
 * its secret (GET/POST /api/github/wake, tower/github_routes.py); the rules
 * live in Routines. Azure DevOps wakes have their own section, the same shape
 * with a personal access token (GET/POST /api/azure/wake, tower/azure_routes.py).
 * The Aedelgard key itself lives in
 * its own panel (signal-aedelgard-key.js). A signal script
 * (docs/SPEC_signal_convoy.md §0): one IIFE, no dependencies, its own CSS on
 * the livery tokens. The gear's Keys & Repos item calls AeKeychain.open().
 */
(function () {
  "use strict";

  var CSS = [
    ".kc{display:flex;flex-direction:column;gap:14px;color:var(--ink);font-size:13px;min-width:0}",
    ".kc button{font:inherit;color:inherit;cursor:pointer}",
    ".kc-box{background:var(--surface-1);border:1px solid var(--line);border-radius:14px;padding:16px 18px;min-width:0}",
    ".kc-eyebrow{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--amber);margin-bottom:8px}",
    ".kc h2{margin:4px 0 6px;font-size:20px;color:var(--ink-strong);font-weight:600}",
    ".kc p{margin:0 0 6px;color:var(--muted);line-height:1.45}",
    ".kc a{color:var(--amber)}",
    ".kc-row{display:grid;grid-template-columns:minmax(140px,1.1fr) minmax(150px,1fr) auto;gap:10px 14px;align-items:center;padding:10px 0;border-top:1px solid var(--line)}",
    ".kc-row:first-of-type{border-top:0}",
    ".kc-name b{color:var(--ink-strong);display:block;overflow-wrap:anywhere}",
    ".kc-name small{color:var(--muted);display:block;font-size:11.5px;overflow-wrap:anywhere}",
    ".kc-secret{display:flex;align-items:center;gap:6px;min-width:0}",
    ".kc-val{font-family:var(--mono,ui-monospace,monospace);font-size:12px;padding:5px 8px;border-radius:8px;background:var(--surface-2);border:1px solid var(--line);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}",
    ".kc-val.shown{white-space:normal;overflow-wrap:anywhere;border-color:rgba(var(--amber-rgb),.6);color:var(--ink-strong)}",
    ".kc-icon{width:32px;height:30px;flex:none;border-radius:8px;border:1px solid var(--line);background:var(--surface-2);display:inline-flex;align-items:center;justify-content:center;padding:0}",
    ".kc-icon svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}",
    ".kc-icon[aria-pressed=true]{border-color:var(--amber);color:var(--amber)}",
    ".kc-icon[disabled],.kc-btn[disabled]{opacity:.4;cursor:default}",
    ".kc-acts{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}",
    ".kc-btn{height:30px;padding:0 10px;border-radius:8px;border:1px solid var(--line);background:var(--surface-2)}",
    ".kc-btn:hover,.kc-icon:hover{border-color:rgba(var(--amber-rgb),.6)}",
    ".kc-btn.danger[data-armed]{border-color:#e0917f;color:#e0917f}",
    ".kc-chip{display:inline-flex;align-items:center;gap:5px;height:20px;padding:0 7px;border-radius:10px;border:1px solid var(--line);font-size:11px;color:var(--muted);margin:3px 4px 0 0}",
    ".kc-chip i{width:6px;height:6px;border-radius:50%;background:var(--muted)}",
    ".kc-chip.ok i{background:#7fc98a}.kc-chip.warn i{background:var(--amber)}.kc-chip.bad i{background:#e0917f}",
    ".kc-form{grid-column:1/-1;display:flex;gap:8px;flex-wrap:wrap}",
    ".kc-form input,.kc-form select,.kc-row select{font:inherit;color:var(--ink);background:var(--surface-2);border:1px solid var(--line);border-radius:8px;height:30px;padding:0 8px;min-width:0}",
    ".kc-form input{flex:1 1 220px}",
    ".kc-note{grid-column:1/-1;color:var(--ink-strong);font-size:12px}",
    ".kc-note:empty{display:none}",
    ".kc-attach{display:flex;flex-direction:column;gap:6px;padding-top:10px;border-top:1px solid var(--line)}",
    ".kc-attach b{color:var(--ink-strong);font-weight:600}",
    ".kc-wake .kc-form{align-items:flex-end}",
    ".kc-wake label{display:flex;flex-direction:column;gap:3px;font-size:11.5px;color:var(--muted);flex:1 1 180px}",
    ".kc-wake label[hidden],.kc-wake .kc-btn[hidden]{display:none}",
    ".kc-wake label input,.kc-wake label select{flex:none;width:100%;box-sizing:border-box}",
    ".kc-wake code{font-family:var(--mono,ui-monospace,monospace);font-size:11.5px;overflow-wrap:anywhere}",
    "#kcMsg{color:var(--ink-strong)}",
    "@media (max-width:640px){.kc-row{grid-template-columns:minmax(0,1fr)}.kc-acts{justify-content:flex-start}}"
  ].join("");

  var EYE = '<svg viewBox="0 0 24 24"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  var SHUT = '<svg viewBox="0 0 24 24"><path d="M3 3l18 18"/><path d="M10.6 5.1A10.8 10.8 0 0 1 12 5c6.4 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.6 6.6A17 17 0 0 0 2 12s3.6 7 10 7a10 10 0 0 0 4.4-1"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>';
  var COPY = '<svg viewBox="0 0 24 24"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>';

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function btn(cls, text, title) {
    var b = h("button", cls, text); b.type = "button"; if (title) b.title = title; return b;
  }
  function day(iso) { return iso ? String(iso).slice(0, 10) : ""; }
  function revealToken() {
    var m = document.querySelector('meta[name="ae-reveal-token"]');
    return m ? (m.getAttribute("content") || "") : "";
  }
  function call(method, url, body) {
    var headers = { "Content-Type": "application/json" };
    var tok = revealToken();
    if (tok) headers["X-Aedelgard-Reveal-Token"] = tok;
    var opt = { method: method, headers: headers };
    if (body !== undefined) opt.body = JSON.stringify(body);
    return fetch(url, opt).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
        return d;
      });
    });
  }
  function revealMs() {
    var v = Number(window.AE_REVEAL_MS);
    return isFinite(v) && v > 0 ? v : 30000;
  }

  var shown = [];                       // rows whose secret is on screen right now
  function hideAll() { shown.slice().forEach(function (f) { f(); }); }
  document.addEventListener("visibilitychange", function () { if (document.hidden) hideAll(); });

  var REASONS = {
    auth: "Your mind needs a brain key to think. Attach one under Brain keys.",
    model: "That model's provider has no key on this body yet. Attach it under Brain keys, then choose the model again."
  };

  function mount(host, reason) {
    hideAll();
    if (!document.getElementById("kcStyle")) {
      var st = document.createElement("style"); st.id = "kcStyle"; st.textContent = CSS;
      document.head.appendChild(st);
    }
    var root = h("div", "kc"); root.id = "keychain"; host.appendChild(root);
    var head = h("div", "kc-box"); root.appendChild(head);
    head.appendChild(h("div", "kc-eyebrow", "Keychain"));
    head.appendChild(h("h2", "", "Keys & Repos"));
    var secs = Math.max(1, Math.round(revealMs() / 1000));
    head.appendChild(h("p", "", "Every key and token this body holds, sealed on this machine. Each one is hidden " +
      "until you click its eye, and hides again after " + secs + (secs === 1 ? " second." : " seconds.")));
    head.appendChild(h("p", "", "New keys and GitHub accounts are attached at the foot of each section. " +
      "To register a repository, type /repo add owner/name in the chat."));
    var msg = h("p", ""); msg.id = "kcMsg"; head.appendChild(msg);
    var body = h("div", "kc"); root.appendChild(body);
    var lead = REASONS[reason] || "";

    function say(text) { msg.textContent = text || ""; }
    say(lead);
    // load(notice) redraws the keychain. A notice (what just happened: "… now
    // pushes as side.") outlives the redraw in #kcMsg; without one the panel
    // falls back to the lead reason, so open('auth') still explains itself.
    function load(notice) {
      // .then(load) hands the response body over; only a string is a notice.
      var note = typeof notice === "string" ? notice : "";
      var slots = fetch("/api/keys").then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; });
      return fetch("/api/keychain").then(function (r) { return r.json(); })
        .then(function (d) { if (d.error) throw new Error(d.error); return slots.then(function (k) { draw(d, k, note); }); })
        .catch(function (e) { say("The body could not open its keyring: " + e.message); });
    }

    // A change the running mind cannot pick up by itself (the key that carries
    // the thinking, the Aedelgard key): restart the body, then redraw.
    function relaunch(text) {
      say(text + " The body is restarting…");
      call("POST", "/api/relaunch").catch(function () {});
      var tries = 0;
      setTimeout(function poll() {
        tries++;
        fetch("/api/keychain", { cache: "no-store" }).then(function (r) {
          if (!r.ok) throw new Error();
          load(text + " The body is back.");
        }).catch(function () {
          if (tries < 180) setTimeout(poll, 1000);
          else say("The body has not come back after 3 minutes. Quit Aedelgard and open it again: your keys are sealed.");
        });
      }, 2000);
    }

    function field(form, name, type, placeholder) {
      var i = h("input"); i.name = name; i.type = type; i.autocomplete = "off"; i.spellcheck = false;
      i.placeholder = placeholder; i.setAttribute("aria-label", placeholder);
      form.appendChild(i); return i;
    }

    // Attach a key to one of the slots still free: brain, channel or capability.
    function attachForm(box, id, title, opts) {
      if (!opts.length) return;
      var wrap = h("div", "kc-attach"); box.appendChild(wrap);
      wrap.appendChild(h("b", "", title));
      var form = h("form", "kc-form"); form.id = id; wrap.appendChild(form);
      var note = h("div", "kc-note"); wrap.appendChild(note);
      var sel = h("select"); sel.setAttribute("aria-label", title); form.appendChild(sel);
      opts.forEach(function (o) { var op = h("option", "", o.label || o.id); op.value = o.id; sel.appendChild(op); });
      var inputs = h("span"); inputs.style.display = "contents"; form.appendChild(inputs);
      var go = btn("kc-btn kc-save", "Attach and prove"); go.type = "submit"; form.appendChild(go);
      function fields() {
        inputs.textContent = "";
        var o = opts.filter(function (x) { return x.id === sel.value; })[0] || {};
        var f = o.fields || ["key"];
        if (f.indexOf("base_url") >= 0) field(inputs, "base_url", "text", o.id === "local" ? "http://localhost:11434/v1 (default)" : "https://…/v1");
        if (f.indexOf("key") >= 0) field(inputs, "key", "password", o.prefix ? o.prefix + "…" : "key");
        if (f.indexOf("model") >= 0) field(inputs, "model", "text", o.id === "local" ? "model, e.g. llama3.1 (required)" : "model (optional)");
        note.textContent = o.unlocks || "";
      }
      sel.addEventListener("change", fields); fields();
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var v = function (n) { var i = form.querySelector("input[name='" + n + "']"); return i ? i.value.trim() : ""; };
        var label = sel.options[sel.selectedIndex].textContent;
        if (!v("key") && sel.value !== "local") { note.textContent = "Paste the key first."; return; }
        if (sel.value === "local" && !v("model")) { note.textContent = "Name the model your local server hosts."; return; }
        go.disabled = true; note.textContent = "Proving it with the provider and sealing it…";
        call("POST", "/api/keys", { id: sel.value, key: v("key"), base_url: v("base_url"), model: v("model") }).then(function (d) {
          inputs.querySelectorAll("input").forEach(function (i) { i.value = ""; });
          if (d.relaunch) return relaunch(label + " attached; it now carries the thinking.");
          load(label + " attached and sealed" + (d.synced ? ", synced blind to your vault." : "."));
        }).catch(function (err) { go.disabled = false; note.textContent = "Not attached: " + err.message; });
      });
    }

    function secretField(row, kind, ident, tail, allowed) {
      var wrap = h("div", "kc-secret");
      var val = h("span", "kc-val", "•••• •••• " + (tail || "••••"));
      val.setAttribute("data-secret", ""); // the selection Copy skips it; the key's own Copy stays
      var masked = val.textContent, value = null, timer = 0;
      var eye = btn("kc-icon kc-eye", null, allowed ? "Show this secret" : "Secrets are shown on this machine only");
      eye.innerHTML = EYE; eye.setAttribute("aria-pressed", "false"); eye.setAttribute("aria-label", "Show secret");
      eye.disabled = !allowed;
      var copy = btn("kc-icon kc-copy", null, "Copy (shown secrets only)");
      copy.innerHTML = COPY; copy.disabled = true; copy.setAttribute("aria-label", "Copy secret");
      function hide() {
        clearTimeout(timer); value = null;
        val.textContent = masked; val.classList.remove("shown");
        eye.innerHTML = EYE; eye.setAttribute("aria-pressed", "false"); eye.setAttribute("aria-label", "Show secret");
        copy.disabled = true;
        var i = shown.indexOf(hide); if (i >= 0) shown.splice(i, 1);
      }
      eye.addEventListener("click", function () {
        if (value !== null) return hide();
        call("POST", "/api/keychain/reveal", { kind: kind, id: ident }).then(function (d) {
          if (!document.body.contains(val)) return;
          value = d.value; val.textContent = value; val.classList.add("shown");
          eye.innerHTML = SHUT; eye.setAttribute("aria-pressed", "true"); eye.setAttribute("aria-label", "Hide secret");
          copy.disabled = false; shown.push(hide);
          timer = setTimeout(hide, revealMs());
        }).catch(function (e) { say("Not shown: " + e.message); });
      });
      copy.addEventListener("click", function () {
        if (value === null) return;
        var done = function () { say("Copied. It stays on your clipboard until you copy something else."); };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(value).then(done, function () { say("The browser would not copy. Select the shown text instead."); });
        } else { say("The browser would not copy. Select the shown text instead."); }
      });
      wrap.appendChild(val); wrap.appendChild(eye); wrap.appendChild(copy);
      row.appendChild(wrap);
    }

    function armed(label, run) {
      var b = btn("kc-btn danger kc-del", label), t = 0;
      b.addEventListener("click", function () {
        if (!b.hasAttribute("data-armed")) {
          b.setAttribute("data-armed", ""); b.textContent = "Confirm " + label.toLowerCase();
          t = setTimeout(function () { b.removeAttribute("data-armed"); b.textContent = label; }, 4000);
          return;
        }
        clearTimeout(t); b.disabled = true; run();
      });
      return b;
    }

    function chip(cls, text, title) { var c = h("span", "kc-chip " + (cls || "")); c.appendChild(h("i")); c.appendChild(document.createTextNode(text)); if (title) c.title = title; return c; }
    function health(hl) {
      if (!hl) return chip("", "proven when attached", "Attaching a key proves it with the provider; Test proves it again.");
      if (hl.status === "ok") return chip("ok", "works · " + day(hl.checked));
      if (hl.status === "failed") return chip("bad", "failed · " + day(hl.checked), hl.reason);
      return chip("warn", "not reached · " + day(hl.checked), hl.reason);
    }

    function section(title, note) {
      var box = h("div", "kc-box"); body.appendChild(box);
      box.appendChild(h("div", "kc-eyebrow", title));
      if (note) box.appendChild(h("p", "", note));
      return box;
    }

    function keyRow(box, k, allowed, brain) {
      var row = h("div", "kc-row"); row.dataset.kind = "slot"; row.dataset.id = k.slot; box.appendChild(row);
      var name = h("div", "kc-name"); row.appendChild(name);
      name.appendChild(h("b", "", k.label + (brain && k.active ? " · thinking" : "")));
      name.appendChild(h("small", "", [k.model, k.base_url].filter(Boolean).join(" · ") || k.slot));
      name.appendChild(health(k.health));
      if (k.has_key) secretField(row, "slot", k.slot, k.tail, allowed);
      else row.appendChild(h("div", "kc-secret", "no key (keyless endpoint)"));
      var acts = h("div", "kc-acts"); row.appendChild(acts);
      var note = h("div", "kc-note"); row.appendChild(note);
      var test = btn("kc-btn kc-test", "Test", "One cheap call to the provider, no prompt");
      test.addEventListener("click", function () {
        test.disabled = true; note.textContent = "Testing…";
        call("POST", "/api/keys/" + encodeURIComponent(k.slot) + "/test").then(load)
          .catch(function (e) { test.disabled = false; note.textContent = e.message; });
      });
      acts.appendChild(test);
      acts.appendChild(armed("Delete", function () {
        call("DELETE", "/api/keys/" + encodeURIComponent(k.slot)).then(function (d) {
          if (d.relaunch) return relaunch(k.label + " key deleted.");
          load(k.label + " key deleted.");
        }).catch(function (e) { note.textContent = e.message; load(); });
      }));
    }

    // Image generation: the keys Aedelsten marks image-capable, in the order
    // they are tried. Only the backends the body can call can be moved.
    function imageRows(box, img) {
      var list = (img && img.backends) || [];
      if (!list.length) { box.appendChild(h("p", "", "No image-capable key yet.")); return; }
      var movable = list.filter(function (b) { return b.supported; }).map(function (b) { return b.slot; });
      list.forEach(function (b) {
        var row = h("div", "kc-row"); row.dataset.kind = "image"; row.dataset.id = b.slot; box.appendChild(row);
        var name = h("div", "kc-name"); row.appendChild(name);
        var at = movable.indexOf(b.slot);
        name.appendChild(h("b", "", b.label));
        name.appendChild(h("small", "", !b.supported ? "not supported yet"
          : (at === 0 ? "tried first" : "tried if the one above fails") + (b.model ? " · " + b.model : "")));
        var acts = h("div", "kc-acts"); row.appendChild(acts);
        var note = h("div", "kc-note"); row.appendChild(note);
        if (!b.supported || movable.length < 2) return;
        [["Up", -1], ["Down", 1]].forEach(function (m) {
          var to = at + m[1], go = btn("kc-btn kc-move", m[0], "Move " + b.label + " " + m[0].toLowerCase());
          go.disabled = to < 0 || to >= movable.length;
          go.addEventListener("click", function () {
            var order = movable.slice(); order.splice(at, 1); order.splice(to, 0, b.slot);
            call("POST", "/api/keychain/image-order", { order: order })
              .then(function () { load(b.label + " is now tried " + (to === 0 ? "first" : "later") + " for images."); })
              .catch(function (e) { note.textContent = e.message; });
          });
          acts.appendChild(go);
        });
      });
    }

    function accountRow(box, acc, gh, allowed) {
      var row = h("div", "kc-row"); row.dataset.kind = "github"; row.dataset.id = acc.name; box.appendChild(row);
      var name = h("div", "kc-name"); row.appendChild(name);
      name.appendChild(h("b", "", acc.name + (gh.default === acc.name ? " · default" : "")));
      name.appendChild(h("small", "", acc.user + " on " + acc.host + " · " + acc.kind + " token"));
      var c = acc.check;
      if (!c) name.appendChild(chip("", "not checked"));
      else if (c.status === "ok") {
        name.appendChild(chip("ok", "works · " + day(c.checked)));
        if (c.expires) {
          var left = (Date.parse(c.expires.replace(" UTC", "Z").replace(" ", "T")) - Date.now()) / 864e5;
          name.appendChild(chip(left < 14 ? "warn" : "", "expires " + day(c.expires)));
        } else name.appendChild(chip("", "no expiry"));
        var scopes = (c.scopes || []).length ? c.scopes.join(", ") : (acc.kind === "fine-grained" ? "fine-grained permissions" : "no scopes");
        name.appendChild(chip("", scopes));
      } else name.appendChild(chip(c.status === "failed" ? "bad" : "warn", c.status + " · " + day(c.checked), c.reason));
      secretField(row, "github", acc.name, acc.tail, allowed);
      var acts = h("div", "kc-acts"); row.appendChild(acts);
      var note = h("div", "kc-note"); row.appendChild(note);
      var test = btn("kc-btn kc-test", "Check", "Ask GitHub who this token is and what it may do. No prompt is used.");
      test.addEventListener("click", function () {
        test.disabled = true; note.textContent = "Asking GitHub…";
        call("POST", "/api/keychain/github/" + encodeURIComponent(acc.name) + "/test").then(function (d) {
          load().then(function () { say(acc.name + ": " + (d.status === "ok" ? "GitHub knows this token as " + d.login + "." : d.reason)); });
        }).catch(function (e) { test.disabled = false; note.textContent = e.message; });
      });
      acts.appendChild(test);
      var rep = btn("kc-btn kc-replace", "Replace");
      acts.appendChild(rep);
      if (gh.default !== acc.name) {
        var def = btn("kc-btn", "Make default");
        def.addEventListener("click", function () {
          call("POST", "/api/keys/github/default", { account: acc.name }).then(load).catch(function (e) { note.textContent = e.message; });
        });
        acts.appendChild(def);
      }
      acts.appendChild(armed("Delete", function () {
        call("DELETE", "/api/keys/github/" + encodeURIComponent(acc.name)).then(function () {
          load("GitHub account " + acc.name + " deleted. Repos bound to it are unbound until you choose another.");
        }).catch(function (e) { note.textContent = e.message; load(); });
      }));
      rep.addEventListener("click", function () {
        if (row.querySelector(".kc-form")) return row.querySelector(".kc-form input").focus();
        var form = h("form", "kc-form"); row.insertBefore(form, note);
        var input = h("input"); input.type = "password"; input.autocomplete = "off"; input.spellcheck = false;
        input.placeholder = "New token for " + acc.name; input.setAttribute("aria-label", "New token for " + acc.name);
        var save = btn("kc-btn kc-save", "Save and check"); save.type = "submit";
        var cancel = btn("kc-btn", "Cancel");
        form.appendChild(input); form.appendChild(save); form.appendChild(cancel);
        cancel.addEventListener("click", function () { form.remove(); });
        form.addEventListener("submit", function (e) {
          e.preventDefault();
          var token = input.value.trim(); if (!token) return input.focus();
          save.disabled = true; note.textContent = "GitHub is checking the new token…";
          call("POST", "/api/keys/github", { account: acc.name, token: token, host: acc.host }).then(function (d) {
            input.value = ""; load("Token for " + acc.name + " replaced. GitHub knows it as " + (d.user || acc.user) + ".");
          }).catch(function (err) { save.disabled = false; note.textContent = "Not replaced: " + err.message; });
        });
        input.focus();
      });
    }

    var ACCESS = { admin: ["ok", "admin"], push: ["ok", "can push"], read: ["warn", "read only"],
                   none: ["bad", "no access"], unknown: ["warn", "unknown"] };
    function repoRow(box, r, accounts, kinds) {
      var row = h("div", "kc-row"); row.dataset.kind = "repo"; row.dataset.id = r.slug; box.appendChild(row);
      var name = h("div", "kc-name"); row.appendChild(name);
      name.appendChild(h("b", "", r.slug));
      name.appendChild(h("small", "", r.path || ""));
      if (r.heading) name.appendChild(chip("", "heading " + r.heading));
      var a = ACCESS[r.access];
      name.appendChild(a ? chip(a[0], a[1] + " · " + day(r.checked),
        kinds[r.account] === "fine-grained" ? "GitHub reports your role on the repo; a fine-grained token may be narrower." : "")
        : chip("", r.account ? "not checked" : "no account"));
      var pick = h("div", "kc-secret"); row.appendChild(pick);
      var sel = h("select"); sel.setAttribute("aria-label", "GitHub account for " + r.slug);
      if (!r.account || accounts.indexOf(r.account) < 0) { var o = h("option", "", "choose an account"); o.value = ""; sel.appendChild(o); }
      accounts.forEach(function (n) { var o = h("option", "", "pushes as " + n); o.value = n; if (n === r.account) o.selected = true; sel.appendChild(o); });
      pick.appendChild(sel);
      var acts = h("div", "kc-acts"); row.appendChild(acts);
      var note = h("div", "kc-note"); row.appendChild(note);
      sel.addEventListener("change", function () {
        if (!sel.value) return;
        call("POST", "/api/keychain/repos/" + r.slug + "/account", { account: sel.value }).then(function () {
          load(r.slug + " now pushes as " + sel.value + ".");
        }).catch(function (e) { note.textContent = e.message; });
      });
      var check = btn("kc-btn kc-test", "Check access", "Ask GitHub what the bound token may do here. No prompt is used.");
      check.disabled = !r.account || accounts.indexOf(r.account) < 0;
      check.addEventListener("click", function () {
        check.disabled = true; note.textContent = "Asking GitHub…";
        call("POST", "/api/keychain/github/" + encodeURIComponent(r.account) + "/test").then(load)
          .catch(function (e) { check.disabled = false; note.textContent = e.message; });
      });
      acts.appendChild(check);
      acts.appendChild(armed("Unregister", function () {
        call("DELETE", "/api/keychain/repos/" + r.slug).then(function () {
          load(r.slug + " is no longer a trusted repository. Its files are untouched.");
        }).catch(function (e) { note.textContent = e.message; load(); });
      }));
    }

    function githubForm(box) {
      var wrap = h("div", "kc-attach"); box.appendChild(wrap);
      wrap.appendChild(h("b", "", "Add a GitHub account"));
      var form = h("form", "kc-form"); form.id = "kcAddGithub"; wrap.appendChild(form);
      var name = field(form, "account", "text", "account name (optional, e.g. work)");
      var token = field(form, "token", "password", "token (github_pat_… or ghp_…)");
      var go = btn("kc-btn kc-save", "Add and check"); go.type = "submit"; form.appendChild(go);
      var note = h("div", "kc-note"); wrap.appendChild(note);
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var t = token.value.trim(); if (!t) return token.focus();
        go.disabled = true; note.textContent = "GitHub is checking the token…";
        call("POST", "/api/keys/github", { account: name.value.trim(), token: t }).then(function (d) {
          name.value = ""; token.value = "";
          return call("POST", "/api/keychain/github/" + encodeURIComponent(d.account) + "/test").catch(function () {})
            .then(function () { load("GitHub account " + d.account + " added. GitHub knows the token as " + (d.user || d.account) + "."); });
        }).catch(function (err) { go.disabled = false; note.textContent = "Not added: " + err.message; });
      });
    }

    // GitHub wakes: connecting here switches them on; the rules are in Routines.
    function wakeBox(box, names) {
      var wrap = h("div", "kc-attach kc-wake"); wrap.id = "kcGithubWake"; box.appendChild(wrap);
      wrap.appendChild(h("b", "", "GitHub wakes"));
      var state = h("p", ""); wrap.appendChild(state);
      var form = h("form", "kc-form"); wrap.appendChild(form);
      var note = h("div", "kc-note"); wrap.appendChild(note);
      function labelled(text, input) { var l = h("label", "", text); l.appendChild(input); form.appendChild(l); return input; }
      var door = labelled("How GitHub reaches the mind", h("select"));
      [["off", "Off"], ["poll", "Ask GitHub every 5 minutes (works behind a home router)"],
       ["webhook", "GitHub calls this Tower (needs a public address)"]].forEach(function (o) {
        var op = h("option", "", o[1]); op.value = o[0]; door.appendChild(op);
      });
      var acc = labelled("Account it reads with", h("select"));
      var def = h("option", "", "the default account"); def.value = ""; acc.appendChild(def);
      names.forEach(function (n) { var op = h("option", "", n); op.value = n; acc.appendChild(op); });
      var cap = labelled("Monthly cap in dollars (required)", h("input"));
      cap.type = "number"; cap.min = "0.01"; cap.step = "0.01"; cap.placeholder = "e.g. 5";
      var secret = labelled("Webhook secret (the same one you give GitHub)", h("input"));
      secret.type = "password"; secret.autocomplete = "off";
      var make = btn("kc-btn", "Make one", "Fill in a random secret, shown so you can copy it to GitHub");
      var save = btn("kc-btn kc-save", "Save"); save.type = "submit";
      form.appendChild(make); form.appendChild(save);
      var hint = h("p", ""); wrap.appendChild(hint);
      make.addEventListener("click", function () {
        var a = new Uint8Array(24); (window.crypto || {}).getRandomValues(a);
        secret.value = Array.prototype.map.call(a, function (x) { return ("0" + x.toString(16)).slice(-2); }).join("");
        secret.type = "text";
      });
      function paint(st) {
        door.value = st.door; acc.value = st.account || ""; cap.value = st.cap_usd != null ? st.cap_usd : "";
        door.disabled = st.door_from_env; cap.disabled = st.cap_from_env;
        var web = door.value === "webhook";
        secret.parentNode.hidden = make.hidden = !web || st.secret_from_env;
        secret.value = ""; secret.type = "password";
        secret.placeholder = st.secret_set ? "kept in the sealed ring; type to replace" : "";
        var spent = "$" + Number(st.spent_usd || 0).toFixed(2) + " of $" + Number(st.cap_usd || 0).toFixed(2) + " spent this month";
        var w = st.watching || { prs: [], repos: [] }, n = w.prs.length + w.repos.length;
        state.textContent = st.ready
          ? "On, " + (st.door === "poll" ? "asking GitHub every 5 minutes" : "GitHub calls this Tower") + ". " + spent +
            ". Watching " + (n ? n + (n === 1 ? " thing" : " things") : "nothing yet") + ". What wakes the mind is set in Routines."
          : (st.door === "off" ? "Off. Comments, reviews, checks, merges and releases on what the mind watches can wake it, inside a monthly cap. Merging stays yours unless you allow it in Routines."
             : "Not on yet: " + (st.cap_usd == null ? "it needs a monthly cap." : st.door === "poll" ? "it needs a GitHub account above." : "it needs a webhook secret."));
        if (st.door_from_env || st.cap_from_env) state.textContent += " Some of this is set in the environment and is shown, not changed, here.";
        hint.textContent = "";
        if (web) {
          hint.appendChild(document.createTextNode("In the repo's Settings, Webhooks: payload URL "));
          hint.appendChild(h("code", "", window.location.origin + st.webhook_path));
          hint.appendChild(document.createTextNode(", content type application/json, this secret, and the events Issue comments, Pull requests, Pull request reviews, Pull request review comments, Check runs and Releases. The address must be in TOWER_ALLOWED_HOSTS."));
        }
      }
      var last = null;
      door.addEventListener("change", function () { if (last) paint(Object.assign({}, last, { door: door.value })); });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var body = { door: door.value, account: acc.value };
        if (!cap.disabled) body.cap_usd = cap.value;
        if (secret.value.trim()) body.secret = secret.value.trim();
        save.disabled = true; note.textContent = "Saving…";
        call("POST", "/api/github/wake", body).then(function (st) {
          last = st; paint(st); note.textContent = st.ready ? "Saved. GitHub wakes are on." : "Saved.";
        }).catch(function (err) { note.textContent = "Not saved: " + err.message; })
          .then(function () { save.disabled = false; });
      });
      call("GET", "/api/github/wake").then(function (st) { last = st; paint(st); })
        .catch(function () { wrap.remove(); });
    }

    // Azure DevOps wakes: the same, for Azure Repos and Azure Pipelines. The token
    // and the secret go to the sealed ring; the rules are in Routines.
    function azureBox(box) {
      var wrap = h("div", "kc-attach kc-wake"); wrap.id = "kcAzureWake"; box.appendChild(wrap);
      wrap.appendChild(h("b", "", "Azure DevOps wakes"));
      var state = h("p", ""); wrap.appendChild(state);
      var form = h("form", "kc-form"); wrap.appendChild(form);
      var note = h("div", "kc-note"); wrap.appendChild(note);
      function labelled(text, input) { var l = h("label", "", text); l.appendChild(input); form.appendChild(l); return input; }
      var door = labelled("How Azure DevOps reaches the mind", h("select"));
      [["off", "Off"], ["poll", "Ask Azure DevOps every 5 minutes (works behind a home router)"],
       ["webhook", "Azure DevOps calls this Tower (needs a public HTTPS address)"]].forEach(function (o) {
        var op = h("option", "", o[1]); op.value = o[0]; door.appendChild(op);
      });
      var cap = labelled("Monthly cap in dollars (required)", h("input"));
      cap.type = "number"; cap.min = "0.01"; cap.step = "0.01"; cap.placeholder = "e.g. 5";
      var token = labelled("Personal access token (Code: Read, Build: Read)", h("input"));
      token.type = "password"; token.autocomplete = "off";
      var secret = labelled("Webhook password (the one you give the service hook)", h("input"));
      secret.type = "password"; secret.autocomplete = "off";
      var make = btn("kc-btn", "Make one", "Fill in a random password, shown so you can copy it to Azure DevOps");
      var save = btn("kc-btn kc-save", "Save"); save.type = "submit";
      form.appendChild(make); form.appendChild(save);
      var hint = h("p", ""); wrap.appendChild(hint);
      make.addEventListener("click", function () {
        var a = new Uint8Array(24); (window.crypto || {}).getRandomValues(a);
        secret.value = Array.prototype.map.call(a, function (x) { return ("0" + x.toString(16)).slice(-2); }).join("");
        secret.type = "text";
      });
      function paint(st) {
        door.value = st.door; cap.value = st.cap_usd != null ? st.cap_usd : "";
        door.disabled = st.door_from_env; cap.disabled = st.cap_from_env;
        var web = door.value === "webhook";
        secret.parentNode.hidden = make.hidden = !web || st.secret_from_env;
        token.parentNode.hidden = door.value === "off" || st.token_from_env;
        secret.value = ""; secret.type = "password"; token.value = "";
        secret.placeholder = st.secret_set ? "kept in the sealed ring; type to replace" : "";
        token.placeholder = st.token_set ? "kept in the sealed ring; type to replace" : (web ? "optional: lets the mind see when every build passes" : "");
        var spent = "$" + Number(st.spent_usd || 0).toFixed(2) + " of $" + Number(st.cap_usd || 0).toFixed(2) + " spent this month";
        var w = st.watching || { prs: [], repos: [], pipelines: [] }, n = w.prs.length + w.repos.length + w.pipelines.length;
        state.textContent = st.ready
          ? "On, " + (st.door === "poll" ? "asking Azure DevOps every 5 minutes" : "Azure DevOps calls this Tower") + ". " + spent +
            ". Watching " + (n ? n + (n === 1 ? " thing" : " things") : "nothing yet") + ". What wakes the mind is set in Routines."
          : (st.door === "off" ? "Off. Comments, votes, builds and completions on pull requests the mind watches, new pull requests in its repositories and finished pipeline runs can wake it, inside a monthly cap. Completing a pull request stays yours unless you allow it in Routines."
             : "Not on yet: " + (st.cap_usd == null ? "it needs a monthly cap." : st.door === "poll" ? "it needs a personal access token." : "it needs a webhook password."));
        if (st.door_from_env || st.cap_from_env) state.textContent += " Some of this is set in the environment and is shown, not changed, here.";
        hint.textContent = "";
        if (web) {
          hint.appendChild(document.createTextNode("In the project's Project settings, Service hooks, add a Web Hooks subscription for each of Pull request created, Pull request updated, Pull request commented on and Build completed, with URL "));
          hint.appendChild(h("code", "", window.location.origin + st.webhook_path));
          hint.appendChild(document.createTextNode(", Basic authentication with any user name and this password. The address must be in TOWER_ALLOWED_HOSTS."));
        }
      }
      var last = null;
      door.addEventListener("change", function () { if (last) paint(Object.assign({}, last, { door: door.value })); });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var body = { door: door.value };
        if (!cap.disabled) body.cap_usd = cap.value;
        if (secret.value.trim()) body.secret = secret.value.trim();
        if (token.value.trim()) body.token = token.value.trim();
        save.disabled = true; note.textContent = "Saving…";
        call("POST", "/api/azure/wake", body).then(function (st) {
          last = st; paint(st); note.textContent = st.ready ? "Saved. Azure DevOps wakes are on." : "Saved.";
        }).catch(function (err) { note.textContent = "Not saved: " + err.message; })
          .then(function () { save.disabled = false; });
      });
      call("GET", "/api/azure/wake").then(function (st) { last = st; paint(st); })
        .catch(function () { wrap.remove(); });
    }

    function draw(d, k, notice) {
      hideAll(); body.innerHTML = "";
      var allowed = !!d.reveal_allowed;
      say([notice || lead, allowed ? "" : "You are viewing from another device, so secrets stay hidden. Open this page on the body's own machine to show one."].filter(Boolean).join(" "));
      var m = (k && k.manifest) || {}, held = (k && k.slots) || {};
      var free = function (c) { return c.status === "live" && !(held[c.id] || {}).present; };
      var ab = section("Aedelgard key", d.aedk && d.aedk.present
        ? "Your Aedelgard key has its own place: its state, what it includes, and Regenerate and Replace."
        : "None. This body runs on its own keys below and keeps no cloud backup. The Aedelgard key's own page says what it adds.");
      var toKey = btn("kc-btn kc-to-key", "Open Aedelgard key"); ab.appendChild(toKey);
      toKey.addEventListener("click", function () {
        if (window.AeAedelgardKey) window.AeAedelgardKey.open(); else window.location.href = "/key";
      });
      var bb = section("Brain keys", "Who carries the thinking. Each is proven with the provider when it is attached; Test proves it again.");
      if (!d.brains.length) bb.appendChild(h("p", "", "No brain keys yet."));
      d.brains.forEach(function (x) { keyRow(bb, x, allowed, true); });
      attachForm(bb, "kcAttachBrain", "Attach a brain", (m.provider_keys || []).filter(free));
      var cb = section("Capability keys", "What the mind can do beyond thinking: voice, search, channels.");
      if (!d.capabilities.length) cb.appendChild(h("p", "", "No capability keys yet."));
      d.capabilities.forEach(function (x) { keyRow(cb, x, allowed, false); });
      var caps = (m.comms_keys || []).filter(free), seen = {};
      caps.forEach(function (c) { seen[c.id] = 1; });
      ((k && k.capabilities) || []).forEach(function (c) {
        if (!c.present && !seen[c.slot]) caps.push({ id: c.slot, label: c.label || c.slot, prefix: c.prefix,
          unlocks: (c.used_by || []).length ? "Used by " + c.used_by.join(", ") + "." : "" });
      });
      attachForm(cb, "kcAttachCapability", "Attach a channel or capability key", caps);
      var img = d.image_backends || {};
      imageRows(section("Image generation", img.catalogue
        ? "The keys Aedelsten marks as able to make images, in the order they are tried."
        : "The keys the body can make images with, in the order they are tried."), img);
      var gh = d.github || { accounts: [] };
      var gb = section("GitHub accounts", "Tokens the mind pushes with. Check asks GitHub directly who the token is, its scopes and expiry, and what it may do on each bound repo. No model is involved.");
      if (!gh.accounts.length) gb.appendChild(h("p", "", "No GitHub accounts yet."));
      gh.accounts.forEach(function (acc) { accountRow(gb, acc, gh, allowed); });
      githubForm(gb);
      var names = gh.accounts.map(function (x) { return x.name; }), kinds = {};
      wakeBox(gb, names);
      gh.accounts.forEach(function (x) { kinds[x.name] = x.kind; });
      azureBox(section("Azure DevOps", "Azure Repos and Azure Pipelines. What happens on what the mind watches there can wake it, like GitHub. The token is checked by Azure DevOps when it is used; no model is involved."));
      var rb = section("Repositories", "Working trees the mind may commit in, and the account each one pushes as.");
      if (!d.repos.length) rb.appendChild(h("p", "", "No repositories registered yet."));
      d.repos.forEach(function (r) { repoRow(rb, r, names, kinds); });
    }

    load();
  }

  function open(reason) {
    var menu = document.getElementById("aeMenu");
    if (menu) menu.classList.remove("show");
    var anchor = document.getElementById("aeAnchor");
    if (anchor) anchor.classList.remove("open");
    var gear = document.getElementById("aeGear");
    if (gear) gear.setAttribute("aria-expanded", "false");
    if (!window.AeOpenCanvas) { window.location.href = "/keys" + (REASONS[reason] ? "?reason=" + reason : ""); return; }
    mount(window.AeOpenCanvas("mayaViewKeychain"), reason);
    window.scrollTo(0, 0);
  }

  window.AeKeychain = { open: open, mount: mount };
})();
