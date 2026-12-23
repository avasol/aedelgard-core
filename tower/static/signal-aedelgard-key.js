/* THE AEDELGARD KEY — its own place, split from Keys & Repos.
 *
 * The one key the service knows you by. This panel keeps it (masked, shown only
 * by a deliberate click, this machine only), shows whether the service accepts
 * it and what it includes, lets you regenerate or replace it, and explains the
 * offer to someone who has no key yet. SPEC_key_regeneration.md section 10.
 *
 * Fed by GET /api/aedk/overview (never a key). Reveal uses the existing
 * POST /api/keychain/reveal; Regenerate and Replace use /api/aedk/regenerate
 * and /api/aedk/replace. A signal script (docs/SPEC_signal_convoy.md section 0):
 * one IIFE, no dependencies, its own CSS on the livery tokens. It adds the last
 * item of the cog menu and keeps it last.
 */
(function () {
  "use strict";

  // The public offer, repeated from the site. One place to change it.
  var PRICE = "$3/month founding rate";
  var GET_URL = "https://www.aedelgard.com/summon";

  // What the Body can describe truthfully. Anything else the service lists is
  // shown by the name the service gives it.
  var FEATURES = {
    mind_sync: ["Encrypted memory backup", "Your whole Memory Palace is encrypted on this machine before it is uploaded. The service stores ciphertext."],
    keyring: ["Your keys travel with you", "Model keys and GitHub tokens are encrypted the same way and come back on a new machine with the same paste."],
    passage: ["Passage", "Carry your agent's identity into another AI app as a prompt you paste, through a link that expires after 15 minutes."]
  };

  var WHY = [
    ["Lose the laptop, keep the agent.", "Months of memory, identity and keys come back on a new machine from one pasted key."],
    ["Encrypted before it leaves.", "Backups are sealed on this machine with a key derived from your Aedelgard key. The service stores ciphertext."],
    ["The same agent wherever you work.", "Desk, laptop or server: bring the agent up from the same key, with the memory it had when it was last backed up."],
    ["Yours to cut off.", "If the key leaks, regenerate it here. The old one stops working within a minute."],
    ["Yours to walk away with.", "The app is free and runs on your own model keys. Cancel, and your memory is still on your own disk."],
    ["More on the same key.", "New features attach to the key you already hold. The list here comes from the service, so they appear without a new download."]
  ];

  var WARN = "A new key is made on this machine and the old one is turned off within a minute. " +
    "The service is given only a token derived from the new key, which opens nothing, so it cannot open " +
    "the backups sealed under it. Nobody can recover the new key for you: save it in your password manager, " +
    "because losing it on every machine means losing the backup for good. " +
    "Other machines stop syncing until you paste the new key there. " +
    "Copies of your backup that were already downloaded with the old key can still be opened, " +
    "so afterwards change the model keys and GitHub tokens in your keyring at their providers. " +
    "Kin links made with the old key must be paired again.";
  // Where the backup stands with the service, in words that do not oversell.
  var PRIVATE_YES = ["Only you can open your backup",
    "This key was made on this machine. The service was only ever given a token derived from it, and that token opens nothing. " +
    "Your memory and the keys in your keyring are sealed under the key itself before they leave, so the service stores ciphertext it cannot read.",
    "The price: nobody can recover this key for you, not even us. Lose it on every machine and the backup cannot be opened by anyone. Keep a copy in your password manager."];
  var PRIVATE_NO = ["The service could open this backup",
    "This key was issued by the service, and the service sees it each time this machine signs in. " +
    "Backups are encrypted, but with a key the service has seen, so whoever runs the service could open them.",
    "Make it private: this machine makes a new key and gives the service only a token derived from it. " +
    "The next backup is sealed under the new key, and the older copies on the service are deleted when it lands. " +
    "Nobody can recover the new key for you, so save it in your password manager."];
  var REFUSED = "Your Aedelgard key is no longer accepted. Backup is paused. " +
    "Memory on this machine is untouched. " +
    "If you regenerated the key on another machine, paste the new one with Replace.";

  var CSS = [
    ".ak{display:flex;flex-direction:column;gap:14px;color:var(--ink,#e9e2d2);font-size:13px;min-width:0}",
    ".ak button{font:inherit;color:inherit;cursor:pointer}",
    ".ak-box{background:var(--surface-1,#14110d);border:1px solid var(--line,#2c261c);border-radius:14px;padding:16px 18px;min-width:0}",
    ".ak-hero{border-color:rgba(var(--amber-rgb,216,180,106),.45)}",
    ".ak-eyebrow{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--amber,#d8b46a);margin-bottom:8px}",
    ".ak h2{margin:4px 0 6px;font-size:22px;color:var(--ink-strong,#fff6e4);font-weight:600}",
    ".ak h3{margin:0 0 8px;font-size:14px;color:var(--ink-strong,#fff6e4);font-weight:600}",
    ".ak p{margin:0 0 6px;color:var(--muted,#a79c88);line-height:1.5}",
    ".ak a{color:var(--amber,#d8b46a)}",
    ".ak-chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}",
    ".ak-chip{display:inline-flex;align-items:center;gap:6px;height:22px;padding:0 9px;border-radius:11px;border:1px solid var(--line,#2c261c);font-size:11.5px;color:var(--muted,#a79c88)}",
    ".ak-chip i{width:6px;height:6px;border-radius:50%;background:var(--muted,#a79c88)}",
    ".ak-chip.ok i{background:#7fc98a}.ak-chip.warn i{background:var(--amber,#d8b46a)}.ak-chip.bad i{background:#e0917f}",
    ".ak-secret{display:flex;align-items:center;gap:6px;min-width:0;margin:6px 0 10px}",
    ".ak-val{font-family:var(--mono,ui-monospace,monospace);font-size:12px;padding:6px 9px;border-radius:8px;background:var(--surface-2,#1b1711);border:1px solid var(--line,#2c261c);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}",
    ".ak-val.shown{white-space:normal;overflow-wrap:anywhere;border-color:rgba(var(--amber-rgb,216,180,106),.6);color:var(--ink-strong,#fff6e4)}",
    ".ak-btn{height:30px;padding:0 12px;border-radius:8px;border:1px solid var(--line,#2c261c);background:var(--surface-2,#1b1711)}",
    ".ak-btn:hover{border-color:rgba(var(--amber-rgb,216,180,106),.6)}",
    ".ak-btn[disabled]{opacity:.4;cursor:default}",
    ".ak-btn.go{border-color:var(--amber,#d8b46a);color:var(--amber,#d8b46a)}",
    ".ak-acts{display:flex;gap:8px;flex-wrap:wrap}",
    ".ak-form{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}",
    ".ak-form input{font:inherit;color:var(--ink,#e9e2d2);background:var(--surface-2,#1b1711);border:1px solid var(--line,#2c261c);border-radius:8px;height:30px;padding:0 8px;min-width:0;flex:1 1 240px}",
    ".ak-regen-panel{margin-top:10px;padding:12px 14px;border:1px solid rgba(var(--amber-rgb,216,180,106),.4);border-left-width:3px;border-radius:10px}",
    ".ak-note{margin-top:8px;color:var(--ink-strong,#fff6e4);font-size:12.5px;line-height:1.5}",
    ".ak-note:empty{display:none}",
    ".ak-steps{margin:10px 0 0 18px;padding:0;color:var(--ink,#e9e2d2);font-size:12.5px;line-height:1.6}",
    ".ak-steps:empty{display:none}",
    ".ak-includes,.ak-why{list-style:none;margin:0;padding:0;display:grid;gap:10px}",
    ".ak-why{grid-template-columns:repeat(auto-fit,minmax(230px,1fr))}",
    ".ak-includes li,.ak-why li{padding:10px 12px;border:1px solid var(--line,#2c261c);border-radius:10px;background:var(--surface-2,#1b1711)}",
    ".ak-includes b,.ak-why b{display:block;color:var(--ink-strong,#fff6e4);margin-bottom:3px}",
    ".ak-includes span,.ak-why span{color:var(--muted,#a79c88);line-height:1.45}",
    ".ak-get{display:inline-flex;align-items:center;height:34px;padding:0 16px;border-radius:9px;border:1px solid var(--amber,#d8b46a);color:var(--amber,#d8b46a);text-decoration:none;font-weight:600}",
    ".ak-price{color:var(--ink-strong,#fff6e4)}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function btn(cls, text) { var b = h("button", cls, text); b.type = "button"; return b; }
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
  function clock(t) { return t ? new Date(t * 1000).toLocaleTimeString() : ""; }
  function day(t) { return t ? new Date(t * 1000).toLocaleString() : ""; }
  function chip(cls, text) { var c = h("span", "ak-chip " + (cls || "")); c.appendChild(h("i")); c.appendChild(document.createTextNode(text)); return c; }
  function revealMs() { var n = Number(window.AE_REVEAL_MS); return n > 0 ? n : 30000; }

  var hideShown = function () {};
  document.addEventListener("visibilitychange", function () { if (document.hidden) hideShown(); });

  function mount(host) {
    hideShown();
    if (!document.getElementById("akStyle")) {
      var st = document.createElement("style"); st.id = "akStyle"; st.textContent = CSS;
      document.head.appendChild(st);
    }
    var root = h("div", "ak"); root.id = "aedelgardKey"; host.appendChild(root);
    root.appendChild(h("p", "", "Reading the key's state…"));
    load(root, false);
  }

  function load(root, fresh) {
    return fetch("/api/aedk/overview" + (fresh ? "?fresh=1" : ""), { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (o) { hideShown(); root.innerHTML = ""; if (o.present) keyed(root, o); else offer(root); })
      .catch(function (e) { root.innerHTML = ""; root.appendChild(h("p", "", "The key's state could not be read: " + e.message)); });
  }

  function why(root, title) {
    var box = h("div", "ak-box"); root.appendChild(box);
    box.appendChild(h("h3", "", title));
    var ul = h("ul", "ak-why"); box.appendChild(ul);
    WHY.forEach(function (w) { var li = h("li"); li.appendChild(h("b", "", w[0])); li.appendChild(h("span", "", w[1])); ul.appendChild(li); });
  }

  /* No key yet: what it is, why it is worth having, where to get one. */
  function offer(root) {
    var hero = h("div", "ak-box ak-hero ak-offer"); root.appendChild(hero);
    hero.appendChild(h("div", "ak-eyebrow", "Aedelgard key"));
    hero.appendChild(h("h2", "", "One key. Your agent, on any machine."));
    hero.appendChild(h("p", "", "The app is free and complete: it runs on your own model keys and keeps its memory on this disk. " +
      "The Aedelgard key is the one thing we sell. It takes the agent you have built here beyond this one computer."));
    var price = h("p", "ak-price", PRICE + ". Cancel at any time; your memory stays on your disk.");
    hero.appendChild(price);
    var acts = h("div", "ak-acts"); hero.appendChild(acts);
    var get = h("a", "ak-get", "Get your Aedelgard key →");
    get.href = GET_URL; get.target = "_blank"; get.rel = "noopener noreferrer";
    acts.appendChild(get);
    var have = btn("ak-btn", "I already have a key");
    have.addEventListener("click", function () { if (window.AeOpenPage) window.AeOpenPage("/backup"); else window.location.href = "/backup"; });
    acts.appendChild(have);
    why(root, "What the key adds");
    var inc = h("div", "ak-box"); root.appendChild(inc);
    inc.appendChild(h("h3", "", "What is on the key today"));
    includes(inc, Object.keys(FEATURES));
  }

  function includes(box, ids) {
    var ul = h("ul", "ak-includes"); box.appendChild(ul);
    ids.forEach(function (id) {
      var f = FEATURES[id], li = h("li");
      li.appendChild(h("b", "", f ? f[0] : id));
      li.appendChild(h("span", "", f ? f[1] : "Included with your key, as listed by the service."));
      ul.appendChild(li);
    });
    if (!ids.length) box.appendChild(h("p", "", "The service has not been asked yet."));
  }

  /* A key is attached: state, the key itself, safety, what it includes, backup. */
  function keyed(root, o) {
    var hero = h("div", "ak-box ak-hero"); root.appendChild(hero);
    hero.appendChild(h("div", "ak-eyebrow", "Aedelgard key"));
    hero.appendChild(h("h2", "", "One key. Your agent, on any machine."));
    var chips = h("div", "ak-chips"); hero.appendChild(chips);
    chips.appendChild(o.accepted === true ? chip("ok", "accepted by the service")
      : o.accepted === false ? chip("bad", "not accepted") : chip("warn", "service not reached"));
    if (o.generation) chips.appendChild(chip("", "generation " + o.generation));
    if (o.tier) chips.appendChild(chip("", o.tier));
    chips.appendChild(o.private ? chip("ok", "only you can open the backup") : chip("warn", "the service has seen this key"));
    var b = o.backup || {};
    chips.appendChild(b.exists === true ? chip(b.stale ? "warn" : "ok", b.stale ? "backup sealed with the previous key" : "backup stored")
      : b.exists === false ? chip("warn", "no backup stored yet") : chip("", "backup state unknown"));
    if (o.checked_at) hero.appendChild(h("p", "", "Checked " + day(o.checked_at) + "."));
    var notice = h("div", "ak-note"); hero.appendChild(notice);
    if (o.accepted === false || (o.rotation || {}).key_refused) notice.textContent = REFUSED;

    var box = h("div", "ak-box"); root.appendChild(box);
    box.appendChild(h("h3", "", "Your key"));
    box.appendChild(h("p", "", o.reveal_allowed
      ? "Hidden until you click Show, shown on this machine only, and hidden again after " + Math.max(1, Math.round(revealMs() / 1000)) + " seconds. Keep a copy in your password manager."
      : "You are viewing from another device, so the key stays hidden and cannot be changed from here."));
    secret(box, o);
    var note = h("div", "ak-note"), steps = h("ol", "ak-steps");
    if (o.reveal_allowed) safety(root, box, note, steps, o);
    box.appendChild(steps); box.appendChild(note);
    progress(steps, o.rotation || {}, root);
    privacy(root, box, note, steps, o);

    var inc = h("div", "ak-box"); root.appendChild(inc);
    inc.appendChild(h("h3", "", "What your key includes"));
    includes(inc, o.includes || []);

    var bk = h("div", "ak-box"); root.appendChild(bk);
    bk.appendChild(h("h3", "", "Backup"));
    bk.appendChild(h("p", "", b.exists === true
      ? "A sealed copy of your memory is stored" + (b.uploaded_at ? ", last written " + day(b.uploaded_at) : "") + "." + (b.stale ? " It is still sealed with your previous key and will be replaced at the next backup." : "")
      : b.exists === false ? "Nothing is stored yet. Choose what to back up on the Backup page." : "The backup could not be checked just now."));
    var go = btn("ak-btn", "Open Backup");
    go.addEventListener("click", function () { if (window.AeOpenPage) window.AeOpenPage("/backup"); else window.location.href = "/backup"; });
    bk.appendChild(go);

    why(root, "Why it matters");
  }

  function secret(box, o) {
    var row = h("div", "ak-secret"); box.appendChild(row);
    var masked = (o.private ? "aedkp_" : "aedk_") + "… ends " + (o.tail || "····");
    var val = h("code", "ak-val", masked); val.setAttribute("data-secret", ""); row.appendChild(val);
    var eye = btn("ak-btn ak-eye", "Show"), copy = btn("ak-btn ak-copy", "Copy");
    copy.disabled = true; eye.disabled = !o.reveal_allowed;
    row.appendChild(eye); row.appendChild(copy);
    var value = "", timer = 0;
    function hide() {
      clearTimeout(timer); value = "";
      val.textContent = masked; val.classList.remove("shown");
      eye.textContent = "Show"; copy.disabled = true;
    }
    hideShown = hide;
    eye.addEventListener("click", function () {
      if (value) return hide();
      call("POST", "/api/keychain/reveal", { kind: "aedk", id: "aedk" }).then(function (d) {
        value = d.value || ""; val.textContent = value; val.classList.add("shown");
        eye.textContent = "Hide"; copy.disabled = false;
        timer = setTimeout(hide, revealMs());
      }).catch(function (e) { val.textContent = "Not shown: " + e.message; });
    });
    copy.addEventListener("click", function () {
      if (!value || !navigator.clipboard) return;
      navigator.clipboard.writeText(value).then(function () { copy.textContent = "Copied"; setTimeout(function () { copy.textContent = "Copy"; }, 1500); }, function () {});
    });
  }

  function progress(steps, st, root) {
    if (st.state !== "confirmed" && st.state !== "done") { steps.innerHTML = ""; return; }
    var ring = st.keyring_uploaded === true ? "done" : st.keyring_uploaded === false ? "not yet" : "not needed";
    var mind = st.state === "done" ? "done" : st.mind_uploaded === false ? "not yet, will retry" : "in progress…";
    steps.innerHTML = "";
    ["New key created", "Old key turned off at " + clock(st.old_key_off_at), "Keyring backed up: " + ring, "Memory backed up: " + mind]
      .forEach(function (t) { steps.appendChild(h("li", "", t)); });
    if (st.state === "confirmed" && st.mind_uploaded !== false) {
      setTimeout(function () {
        if (!document.body.contains(steps)) return;
        fetch("/api/aedk/rotation", { cache: "no-store" }).then(function (r) { return r.json(); })
          .then(function (s) { progress(steps, s, root); }).catch(function () {});
      }, 1500);
    }
  }

  function keyringNames() {
    return fetch("/api/keychain").then(function (r) { return r.json(); }).then(function (d) {
      return (d.brains || []).concat(d.capabilities || []).map(function (x) { return x.label || x.slot; })
        .concat(((d.github || {}).accounts || []).map(function (a) { return "GitHub " + a.name; }));
    }).catch(function () { return []; });
  }

  function safety(root, box, note, steps, o) {
    box.appendChild(h("h3", "", "Keep it safe"));
    box.appendChild(h("p", "", "Regenerate if the key may have leaked: a new one is issued and every older one is refused. " +
      "Replace if you already regenerated it on another machine."));
    var acts = h("div", "ak-acts"); box.appendChild(acts);
    var regen = btn("ak-btn ak-regen", "Regenerate key"), repl = btn("ak-btn ak-replace", "Replace key");
    acts.appendChild(regen); acts.appendChild(repl);

    regen.addEventListener("click", function () { regenPanel(root, box, note, steps, "Regenerate now"); });

    repl.addEventListener("click", function () {
      var old = box.querySelector(".ak-form");
      if (old) return old.querySelector("input").focus();
      var form = h("form", "ak-form"); box.insertBefore(form, steps);
      var input = h("input"); input.type = "password"; input.name = "key"; input.autocomplete = "off";
      input.placeholder = "Key regenerated on another machine (aedkp_… or aedk_…)";
      var save = btn("ak-btn go", "Use this key"); save.type = "submit";
      var cancel = btn("ak-btn", "Cancel");
      form.appendChild(input); form.appendChild(save); form.appendChild(cancel);
      cancel.addEventListener("click", function () { form.remove(); });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var key = input.value.trim(); if (!key) return input.focus();
        save.disabled = true; note.textContent = "The service is checking the key…";
        call("POST", "/api/aedk/replace", { key: key }).then(function () {
          input.value = "";
          return load(root, true).then(function () {
            var notes = root.querySelectorAll(".ak-note");
            if (notes[1]) notes[1].textContent = "This machine now uses the new key. No memory was moved.";
          });
        }).catch(function (err) { save.disabled = false; note.textContent = "Not replaced: " + err.message; });
      });
      input.focus();
    });
  }

  /* The one confirm step for a new key, whether asked for as "regenerate" or
     as "make my backup private": both make the key on this machine. */
  function regenPanel(root, box, note, steps, label) {
    var shown = box.querySelector(".ak-regen-panel");
    if (shown) { shown.scrollIntoView({ block: "nearest" }); return; }
    var panel = h("div", "ak-regen-panel"); box.insertBefore(panel, steps);
    panel.appendChild(h("p", "", WARN));
    var row = h("div", "ak-acts"); panel.appendChild(row);
    var go = btn("ak-btn go ak-regen-go", label), cancel = btn("ak-btn", "Cancel");
    row.appendChild(go); row.appendChild(cancel);
    cancel.addEventListener("click", function () { panel.remove(); });
    panel.scrollIntoView({ block: "nearest" });
    go.addEventListener("click", function () {
      go.disabled = true; note.textContent = "Making a new key and telling the service its token…";
      call("POST", "/api/aedk/regenerate", { confirm: true }).then(function (d) {
        panel.remove(); hideShown();
        return keyringNames().then(function (names) {
          return load(root, true).then(function () {
            // The panel was redrawn: the second note is the one under the key.
            var notes = root.querySelectorAll(".ak-note");
            if (notes[1]) notes[1].textContent =
              "The old key is turned off. Show the new key and save it in your password manager now. " +
              (d.private === false
                ? "The service does not take keys made on this machine yet, so it issued this one itself and has seen it. "
                : "Nobody else holds it, so nobody can give it back to you. ") +
              "These were inside the backup, so change them at their providers if the old key was exposed: " +
              (names.join(", ") || "no keys attached") + ".";
          });
        });
      }).catch(function (err) { go.disabled = false; note.textContent = "Not changed: " + err.message + " Nothing else was changed."; });
    });
  }

  function privacy(root, keyBox, note, steps, o) {
    var words = o.private ? PRIVATE_YES : PRIVATE_NO;
    var box = h("div", "ak-box ak-privacy"); root.appendChild(box);
    box.appendChild(h("h3", "", words[0]));
    box.appendChild(h("p", "", words[1]));
    box.appendChild(h("p", "", words[2]));
    if (o.private || !o.reveal_allowed) return;
    var acts = h("div", "ak-acts"); box.appendChild(acts);
    var make = btn("ak-btn go ak-make-private", "Make my backup private");
    acts.appendChild(make);
    make.addEventListener("click", function () { regenPanel(root, keyBox, note, steps, "Make it private now"); });
  }

  function open() {
    var menu = document.getElementById("aeMenu");
    if (menu) menu.classList.remove("show");
    var anchor = document.getElementById("aeAnchor");
    if (anchor) anchor.classList.remove("open");
    var gear = document.getElementById("aeGear");
    if (gear) gear.setAttribute("aria-expanded", "false");
    if (!window.AeOpenCanvas) { window.location.href = "/key"; return; }
    mount(window.AeOpenCanvas("mayaViewAedelgardKey"));
    window.scrollTo(0, 0);
  }

  /* The last item of the cog menu, and it stays last when other scripts add theirs. */
  function cogItem() {
    var menu = document.getElementById("aeMenu");
    if (!menu || document.getElementById("aspAedelgardKey")) return;
    var item = h("div", "ae-item"); item.id = "aspAedelgardKey"; item.setAttribute("role", "menuitem");
    var ico = h("div", "ae-ico", "✦"), it = h("div", "ae-it");
    it.appendChild(h("b", "", "Aedelgard key"));
    it.appendChild(h("span", "", "your key, what it includes, backup and sync"));
    item.appendChild(ico); item.appendChild(it);
    item.addEventListener("click", open);
    function place() {
      var runes = menu.querySelector(".ae-mrunes");
      var last = runes ? runes.previousElementSibling : menu.lastElementChild;
      if (last !== item) menu.insertBefore(item, runes || null);
    }
    place();
    if (window.MutationObserver) new MutationObserver(place).observe(menu, { childList: true });
  }

  window.AeAedelgardKey = { open: open, mount: mount };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", cogItem);
  else cogItem();
})();
