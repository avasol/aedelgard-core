/* THE FIRST-RUN QUESTIONS — asked once, when a new mind first opens the chat.
 *
 * The body says whether they are due (GET /api/first-run): only on a mind
 * nobody has spoken to yet, and only until they are answered or skipped. Every
 * step can be skipped, and a skipped step leaves the setting as it was. Each
 * answer is written through the route that setting already has:
 *
 *   the soul              GET  /api/soul/gallery, POST /api/soul/choose
 *   Steward and Dreamer   GET/POST /api/scheduler/rhythms (the body's own words)
 *   the look              GET  /api/next-ui/livery, written by aedelgard-nav.js
 *   the Aedelgard key     GET/POST /api/backup/preferences; offered once, to
 *                         someone who holds no key, with a plain "Not now"
 *   shown                 POST /api/first-run {done: true}
 *
 * A step whose read the body does not answer is left out. The same settings
 * stay where they always were: Identity & Soul, Steward & Dreamer, Settings &
 * help and the Aedelgard key under the cog.
 *
 * A signal script (docs/SPEC_signal_convoy.md section 0): one IIFE, no
 * dependencies, its own CSS on the livery tokens, nothing fetched from another
 * host. What the body reports is written as text.
 */
(function () {
  "use strict";

  var PRICE = "$3/month founding rate";

  var CSS = [
    "#aeWelcome{position:fixed;inset:0;z-index:3200;overflow:auto;background:var(--bg);color:var(--ink);font-size:14px;line-height:1.5}",
    ".wl{box-sizing:border-box;max-width:820px;margin:0 auto;padding:28px 20px 40px;display:flex;flex-direction:column;gap:16px;min-width:0}",
    ".wl button,.wl select{font:inherit;color:inherit}",
    ".wl button{cursor:pointer}",
    ".wl-top{display:flex;align-items:center;gap:12px}",
    ".wl-eyebrow{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--amber)}",
    ".wl-count{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}",
    ".wl-link{margin-left:auto;background:none;border:0;padding:6px 0;color:var(--muted);text-decoration:underline}",
    ".wl-title{margin:0;font-size:24px;font-weight:600;color:var(--ink-strong)}",
    ".wl p{margin:0 0 8px;color:var(--muted);max-width:72ch}",
    ".wl-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px}",
    ".wl-two{display:grid;grid-template-columns:1fr 1fr;gap:12px;align-items:start}",
    ".wl-soul,.wl-skin{text-align:left;padding:12px;border-radius:12px;border:1px solid var(--line);background:var(--surface-2);display:flex;flex-direction:column;gap:6px;min-width:0}",
    ".wl-soul:hover,.wl-skin:hover,.wl-soul:focus-visible,.wl-skin:focus-visible{border-color:rgba(var(--amber-rgb),.5);outline:none}",
    ".wl-soul[aria-pressed=true],.wl-skin[aria-pressed=true]{border-color:var(--amber);box-shadow:0 0 0 1px var(--amber)}",
    ".wl-soul b,.wl-skin b{color:var(--ink-strong);font-size:14px}",
    ".wl-soul small{color:var(--muted);font-size:12px;line-height:1.4}",
    ".wl-tag{align-self:flex-start;font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--amber);border:1px solid rgba(var(--amber-rgb),.5);border-radius:8px;padding:1px 6px}",
    ".wl-dots{display:flex;gap:6px}",
    ".wl-dots i{width:22px;height:22px;border-radius:50%;border:1px solid var(--line)}",
    ".wl-card{background:var(--surface-1);border:1px solid var(--line);border-radius:14px;padding:16px 18px;min-width:0}",
    ".wl-card.off{opacity:.75}",
    ".wl-head{display:flex;align-items:center;gap:12px;margin-bottom:8px}",
    ".wl-name{font-size:17px;font-weight:600;color:var(--ink-strong)}",
    ".wl-switch{margin-left:auto;height:32px;min-width:64px;padding:0 14px;border-radius:16px;background:transparent;border:1px solid rgba(var(--ink-rgb),.3);color:var(--muted)}",
    ".wl-switch[aria-checked=true]{border-color:var(--amber);color:var(--amber)}",
    ".wl h4{margin:12px 0 4px;font-size:10.5px;font-weight:500;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}",
    ".wl-card p{color:var(--ink);font-size:13px}",
    ".wl-select{width:100%;height:34px;padding:0 8px;border-radius:8px;background:var(--surface-2);color:var(--ink-strong);border:1px solid var(--line)}",
    ".wl-select option{background:var(--surface-2);color:var(--ink)}",
    ".wl-list{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:8px}",
    ".wl-list b{color:var(--ink-strong)}",
    ".wl-foot{display:flex;align-items:center;gap:10px;flex-wrap:wrap}",
    ".wl-note{color:var(--ink-strong);font-size:13px;flex:1;min-width:0}",
    ".wl-btn{height:38px;padding:0 16px;border-radius:9px;border:1px solid var(--line);background:transparent;color:var(--ink)}",
    ".wl-btn.go{border-color:var(--amber);background:var(--amber);color:var(--bg);font-weight:600}",
    ".wl-btn[disabled]{opacity:.5;cursor:default}",
    "@media (max-width:720px){.wl-two{grid-template-columns:1fr}.wl-title{font-size:20px}}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function btn(cls, text, id) {
    var b = h("button", cls, text); b.type = "button";
    if (id) b.id = id;
    return b;
  }
  function getJSON(url) {
    return fetch(url, { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .catch(function () { return null; });
  }
  function postJSON(url, body) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error((d && d.error) || String(r.status));
          return d;
        });
      });
  }
  function price(m) { return "$" + m.input_per_1m + " in / $" + m.output_per_1m + " out per 1M"; }

  /* Each step: a title, a lede, draw(body, ui) and, where it has an answer to
     write, apply() and undo(). ui.next is the Continue button. */

  function soulStep(g) {
    var pick = null;
    return {
      title: "Who should your mind be?",
      lede: "A soul is who your mind is and how it speaks. You can read any of them in full later and " +
            "change at any time; the soul it had is saved first.",
      draw: function (body, ui) {
        var grid = h("div", "wl-grid"); body.appendChild(grid);
        g.templates.forEach(function (t) {
          var b = btn("wl-soul"); b.dataset.id = t.id;
          b.setAttribute("aria-pressed", String(pick === t));
          if (g.current && g.current.template === t.id) b.appendChild(h("span", "wl-tag", "default"));
          b.appendChild(h("b", "", t.title)); b.appendChild(h("small", "", t.tagline));
          b.addEventListener("click", function () {
            pick = t;
            grid.querySelectorAll(".wl-soul").forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
            ui.next.textContent = "Use " + t.title;
          });
          grid.appendChild(b);
        });
        if (pick) ui.next.textContent = "Use " + pick.title;
      },
      apply: function () {
        if (!pick || (g.current && g.current.template === pick.id)) return Promise.resolve();
        return postJSON("/api/soul/choose", { template: pick.id }).then(function (d) { g.current = d.current || g.current; });
      }
    };
  }

  function rhythmStep(d) {
    var want = {};
    d.rhythms.forEach(function (r) { want[r.key] = { enabled: !!r.enabled, model: r.model || "" }; });
    return {
      title: "Should your mind work between conversations?",
      lede: "Both run on your model key on workdays. Either can be switched off now or later.",
      draw: function (body) {
        var two = h("div", "wl-two"); body.appendChild(two);
        d.rhythms.forEach(function (r) {
          var w = want[r.key], c = h("div", "wl-card"); c.id = "wlRhythm-" + r.key;
          var head = h("div", "wl-head"); head.appendChild(h("div", "wl-name", r.name));
          var sw = btn("wl-switch", "", "wlSwitch-" + r.key); sw.setAttribute("role", "switch");
          function paint() {
            sw.textContent = w.enabled ? "On" : "Off";
            sw.setAttribute("aria-checked", w.enabled ? "true" : "false");
            sw.setAttribute("aria-label", r.name + (w.enabled ? " is on" : " is off"));
            c.classList.toggle("off", !w.enabled);
          }
          sw.addEventListener("click", function () { w.enabled = !w.enabled; paint(); });
          paint(); head.appendChild(sw); c.appendChild(head);
          var ex = r.explain || {};
          [["What it does", ex.what], ["What keeping it on gives you", ex.gives], ["What it costs", ex.costs]]
            .forEach(function (row) {
              if (!row[1]) return;
              c.appendChild(h("h4", "", row[0])); c.appendChild(h("p", "", row[1]));
            });
          if ((d.models || []).length) {
            c.appendChild(h("h4", "", "Model"));
            var sel = h("select", "wl-select"); sel.id = "wlModel-" + r.key;
            sel.setAttribute("aria-label", "Model for the " + r.name);
            var own = h("option", "", "The brain's own" + (d.brain && d.brain.model ? " (" + d.brain.model + ")" : ""));
            own.value = ""; sel.appendChild(own);
            d.models.forEach(function (m) {
              var o = h("option", "", m.label + " · " + price(m)); o.value = m.id; sel.appendChild(o);
            });
            sel.value = w.model;
            sel.addEventListener("change", function () { w.model = sel.value; });
            c.appendChild(sel);
          }
          two.appendChild(c);
        });
      },
      apply: function () {
        var body = {};
        d.rhythms.forEach(function (r) {
          var w = want[r.key];
          if (w.enabled !== !!r.enabled) body[r.key + "_enabled"] = w.enabled;
          if (w.model !== (r.model || "")) body[r.key + "_model"] = w.model || null;
        });
        if (!Object.keys(body).length) return Promise.resolve();
        return postJSON("/api/scheduler/rhythms", body).then(function () {
          d.rhythms.forEach(function (r) { r.enabled = want[r.key].enabled; r.model = want[r.key].model || null; });
        });
      }
    };
  }

  function lookStep(l, nav) {
    var first = l.active, worn = l.active;
    function wear(id) { worn = id; return nav.setLivery(id); }
    return {
      title: "Pick a look.",
      lede: "The colours of every page. A look is applied as you pick it, so you can try each one.",
      draw: function (body) {
        var grid = h("div", "wl-grid"); body.appendChild(grid);
        l.skins.forEach(function (s) {
          var b = btn("wl-skin"); b.dataset.id = s.id;
          b.setAttribute("aria-pressed", String(s.id === worn));
          var dots = h("div", "wl-dots");
          ["--amber", "--ink", "--surface-3"].forEach(function (k) {
            var dot = h("i"); dot.style.background = String(s[k] || ""); dots.appendChild(dot);
          });
          b.appendChild(dots); b.appendChild(h("b", "", s.name || s.id));
          b.addEventListener("click", function () {
            grid.querySelectorAll(".wl-skin").forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
            wear(s.id).catch(function () {});
          });
          grid.appendChild(b);
        });
      },
      apply: function () { return Promise.resolve(); },
      undo: function () { return worn === first ? Promise.resolve() : wear(first); }
    };
  }

  function keyStep(flow) {
    return {
      title: "Optional: a backup off this machine.",
      lede: "Aedelgard is free and complete on your own model key, with its memory on this disk.",
      own: true,                       // this step draws its own two buttons
      draw: function (body, ui) {
        body.appendChild(h("p", "", "An Aedelgard key is a separate paid service (" + PRICE + "): your memory is " +
          "encrypted on this machine before it is backed up, and comes back on another machine from the same key. " +
          "Local use does not need it."));
        body.appendChild(h("p", "", "This is the only time you will be asked. The offer stays under the cog, " +
          "at Aedelgard key."));
        var no = btn("wl-btn go", "Not now", "wlNotNow");
        no.addEventListener("click", function () {
          no.disabled = true;
          // Declining is never blocked: if the body does not record it, move on anyway.
          postJSON("/api/backup/preferences", { mode: "dismissed" }).catch(function () {}).then(flow.forward);
        });
        ui.foot.appendChild(no);
        if (window.AeAedelgardKey && window.AeAedelgardKey.open) {
          var see = btn("wl-btn", "See what it includes", "wlSeeKey");
          see.addEventListener("click", function () { flow.finish(window.AeAedelgardKey.open); });
          ui.foot.appendChild(see);
        }
      }
    };
  }

  function mount(host, data, onClose) {
    if (!host) return;
    if (!document.getElementById("aeWelcomeCss")) {
      var st = h("style"); st.id = "aeWelcomeCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    data = data || {};
    var nav = window.AedelgardUniformNav, at = 0, busy = false;
    var flow = { forward: function () { at += 1; draw(); }, finish: finish };
    var steps = [];
    if (data.gallery && (data.gallery.templates || []).length) steps.push(soulStep(data.gallery));
    if (data.rhythms && (data.rhythms.rhythms || []).length) steps.push(rhythmStep(data.rhythms));
    if (data.livery && (data.livery.skins || []).length > 1 && nav && nav.setLivery) steps.push(lookStep(data.livery, nav));
    if (data.prefs && data.prefs.cloud_key_present === false) steps.push(keyStep(flow));

    var root = h("div", "wl"); host.appendChild(root);

    function finish(after) {
      if (busy) return;
      busy = true;
      postJSON("/api/first-run", { done: true }).catch(function () {}).then(function () {
        if (onClose) onClose();
        if (typeof after === "function") after();
      });
    }

    function closing() {
      root.appendChild(h("div", "wl-eyebrow", "Welcome"));
      var title = h("h2", "wl-title", "Your mind is ready."); title.id = "wlTitle"; root.appendChild(title);
      root.appendChild(h("p", "", "Everything here can be changed later. Each setting keeps its own place:"));
      var list = h("ul", "wl-list"); root.appendChild(list);
      [["Soul", "Identity & Soul, then Choose a soul."],
       ["Steward & Dreamer", "under Memory, with their models, their spend and the heartbeat."],
       ["Look", "the cog, then Settings & help."],
       ["Aedelgard key", "the cog, last item."]].filter(function (row) {
        return row[0] !== "Steward & Dreamer" || !!document.querySelector("[data-steward-dreamer=on]");
      }).forEach(function (row) {
        var li = h("li"); li.appendChild(h("b", "", row[0] + ": ")); li.appendChild(document.createTextNode(row[1]));
        list.appendChild(li);
      });
      var foot = h("div", "wl-foot"); root.appendChild(foot);
      var go = btn("wl-btn go", "Start talking", "wlStart");
      go.addEventListener("click", function () {
        finish(function () { var input = document.getElementById("input"); if (input) input.focus(); });
      });
      foot.appendChild(go);
      go.focus();
    }

    function draw() {
      root.textContent = "";
      if (at >= steps.length) return closing();
      var step = steps[at];
      var top = h("div", "wl-top"); root.appendChild(top);
      top.appendChild(h("div", "wl-eyebrow", "Welcome"));
      top.appendChild(h("div", "wl-count", (at + 1) + " of " + steps.length));
      var all = btn("wl-link", "Skip setup", "wlSkipAll"); top.appendChild(all);
      all.addEventListener("click", function () { finish(); });
      var title = h("h2", "wl-title", step.title); title.id = "wlTitle"; root.appendChild(title);
      root.appendChild(h("p", "", step.lede));
      var body = h("div"); root.appendChild(body);
      var foot = h("div", "wl-foot"); root.appendChild(foot);
      var ui = { foot: foot, next: null };
      if (!step.own) {
        var next = btn("wl-btn go", "Continue", "wlNext"), skip = btn("wl-btn", "Skip", "wlSkip");
        var note = h("span", "wl-note", ""); note.setAttribute("role", "status");
        ui.next = next;
        next.addEventListener("click", function () {
          next.disabled = skip.disabled = true; note.textContent = "";
          step.apply().then(flow.forward, function (e) {
            next.disabled = skip.disabled = false;
            note.textContent = "Not saved: " + e.message + ". Try again, or skip this for now.";
          });
        });
        skip.addEventListener("click", function () {
          next.disabled = skip.disabled = true;
          (step.undo ? step.undo() : Promise.resolve()).catch(function () {}).then(flow.forward);
        });
        foot.appendChild(next); foot.appendChild(skip); foot.appendChild(note);
      }
      step.draw(body, ui);
      host.scrollTop = 0;
    }
    draw();
  }

  function start() {
    getJSON("/api/first-run").then(function (s) {
      if (!s || s.due !== true || document.getElementById("aeWelcome")) return;
      return Promise.all([getJSON("/api/soul/gallery"), getJSON("/api/scheduler/rhythms"),
                          getJSON("/api/next-ui/livery"), getJSON("/api/backup/preferences")])
        .then(function (got) {
          var box = h("div"); box.id = "aeWelcome";
          box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true");
          box.setAttribute("aria-labelledby", "wlTitle");
          document.body.appendChild(box);
          mount(box, { gallery: got[0], rhythms: got[1], livery: got[2], prefs: got[3] },
                function () { box.remove(); });
        });
    });
  }

  window.AeWelcomeMount = mount;
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
