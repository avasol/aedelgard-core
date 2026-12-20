/* THE PERSONA PICKER — pick who your mind is from a hand of persona cards.
 *
 * Fed by GET /api/soul/gallery and POST /api/soul/choose
 * (tower/soul_routes.py, harness/soul_gallery.py). A preview writes nothing;
 * "Use this persona" replaces SOUL.md, and the body saves the soul it had
 * first, so every choice can be undone from the "Saved personas" row. Each
 * card shows what it adds to every prompt; "None" adds nothing.
 *
 * Until the persona waiver is signed (POST /api/soul/waiver, once per body,
 * shared with the welcome's persona step), the page shows the waiver alone:
 * no cards, no side panel. Its checkbox deals the hand, and unticking it
 * puts the hand away again (the persona in use stays as it is).
 *
 * A signal script (docs/SPEC_signal_convoy.md §0): one IIFE, no dependencies,
 * its own CSS on the livery tokens. aedelgard-nav.js opens it as the Persona
 * door through window.AeSoulPicker.mount(el).
 */
(function () {
  "use strict";

  var SERIF = "'Palatino Linotype','Book Antiqua',Palatino,Georgia,serif";
  var CSS = [
    ".sp{display:grid;grid-template-columns:minmax(0,1fr) minmax(280px,360px);gap:22px;align-items:start;color:var(--ink);font-size:13px;min-width:0}",
    ".sp button{font:inherit;color:inherit;cursor:pointer}",
    ".sp-main{display:flex;flex-direction:column;gap:16px;min-width:0}",
    ".sp-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}",
    ".sp-eyebrow{font-size:11px;letter-spacing:.2em;text-transform:uppercase;color:var(--amber)}",
    ".sp h2{margin:2px 0 4px;font-size:30px;color:var(--ink-strong);font-weight:600;font-family:" + SERIF + "}",
    ".sp p{margin:0 0 4px;color:var(--muted);line-height:1.45}",
    ".sp-how{height:32px;padding:0 14px;border-radius:9px;border:1px solid rgba(var(--amber-rgb),.6);background:none;color:var(--ink-strong)!important;white-space:nowrap}",
    ".sp-how:hover,.sp-how:focus-visible{background:rgba(var(--amber-rgb),.1);outline:none}",
    ".sp-explain{background:var(--surface-1);border:1px solid rgba(var(--amber-rgb),.35);border-radius:12px;padding:12px 14px;color:var(--ink);line-height:1.5}",
    ".sp-explain p{color:var(--ink)}",
    ".sp-waiver{background:var(--surface-1);border:1px solid rgba(var(--amber-rgb),.5);border-radius:12px;padding:12px 14px;display:flex;flex-direction:column;gap:6px}",
    ".sp-waiver[hidden]{display:none}",
    ".sp-waiver p{color:var(--ink);font-family:" + SERIF + ";font-style:italic;font-size:14px;line-height:1.5}",
    ".sp-waiver small{color:var(--muted);font-size:12px;line-height:1.45}",
    /* unsigned: the waiver alone; the cards come with the signature */
    ".sp-plain{grid-template-columns:minmax(0,1fr)}",
    ".sp-plain .sp-grid,.sp-plain .sp-side,.sp-plain .sp-box{display:none}",
    ".sp-wtext{display:flex;flex-direction:column;gap:6px}",
    ".sp-wtext[hidden]{display:none}",
    ".sp-wbox{display:flex;align-items:center;gap:8px;color:var(--ink-strong);cursor:pointer;font-family:" + SERIF + ";font-size:15px}",
    ".sp-wbox input{width:16px;height:16px;accent-color:var(--amber);margin:0;cursor:pointer}",
    ".sp-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:16px}",
    /* a card: a portrait, a name, and a line in gold */
    ".sp-card{position:relative;padding:0;border:1px solid rgba(var(--amber-rgb),.35);border-radius:14px;overflow:hidden;text-align:center;" +
      "background:var(--surface-2);display:flex;flex-direction:column;transition:transform .22s,box-shadow .22s,border-color .22s;min-width:0}",
    ".sp-card:hover,.sp-card:focus-visible{transform:translateY(-3px);border-color:rgba(var(--amber-rgb),.75);outline:none}",
    ".sp-card[aria-pressed=true]{border-color:var(--amber);box-shadow:0 0 0 1px var(--amber),0 0 22px -6px rgba(var(--amber-rgb),.9)}",
    ".sp-art{position:relative;aspect-ratio:6/5;background:radial-gradient(circle,rgba(var(--amber-rgb),.18),var(--surface-1) 70%);" +
      "display:flex;align-items:center;justify-content:center;font-size:44px}",
    ".sp-art img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}",
    ".sp-art::after{content:'';position:absolute;left:0;right:0;bottom:0;height:35%;background:linear-gradient(transparent,var(--surface-2))}",
    ".sp-now{position:absolute;top:8px;right:8px;z-index:2;font-size:9.5px;letter-spacing:.14em;text-transform:uppercase;" +
      "background:rgba(10,8,6,.8);color:var(--amber);border:1px solid rgba(var(--amber-rgb),.6);padding:1px 8px;border-radius:8px}",
    ".sp-name{display:block;padding:6px 10px 0;color:var(--ink-strong);font-family:" + SERIF + ";font-size:18px;font-weight:600;line-height:1.2}",
    ".sp-tag{display:block;padding:4px 12px 14px;color:var(--amber);font-family:" + SERIF + ";font-style:italic;font-size:12.5px;line-height:1.4}",
    /* the side panel: the chosen card, large */
    ".sp-side{position:sticky;top:12px;border:1px solid rgba(var(--amber-rgb),.35);border-radius:16px;overflow:hidden;background:var(--surface-1);min-width:0}",
    ".sp-side .sp-art{font-size:80px}",
    ".sp-side .sp-art::after{background:linear-gradient(transparent,var(--surface-1))}",
    ".sp-sbody{padding:4px 20px 20px;display:flex;flex-direction:column;gap:8px}",
    ".sp-stitle{margin:0;font-family:" + SERIF + ";font-size:30px;line-height:1.15;color:var(--ink-strong);font-weight:600}",
    ".sp-stag{font-family:" + SERIF + ";font-style:italic;font-size:16px;color:var(--amber);line-height:1.45}",
    ".sp-scost{font-size:12.5px;color:var(--muted)}",
    ".sp .sp-btn{height:44px;padding:0 16px;border-radius:10px;border:1px solid var(--amber);background:linear-gradient(#f5b94e,#e0952a);" +
      "color:#1a1208!important;font-weight:600;font-family:" + SERIF + ";font-size:19px;margin-top:6px}",
    ".sp-btn[disabled]{opacity:.5;cursor:default}",
    ".sp .sp-ghost{height:40px;border-radius:10px;border:1px solid rgba(var(--ink-rgb),.5);background:none;color:var(--ink-strong)!important;font-size:15px}",
    ".sp-ghost:hover,.sp-ghost:focus-visible{border-color:var(--amber);outline:none}",
    ".sp-preview{max-height:40vh;overflow:auto;padding:12px 14px;border-radius:10px;background:var(--surface-2);border:1px solid var(--line);overflow-wrap:anywhere;line-height:1.5}",
    ".sp-preview pre{white-space:pre-wrap}",
    ".sp-note{color:var(--ink-strong);line-height:1.45}",
    ".sp-box{background:var(--surface-1);border:1px solid var(--line);border-radius:14px;padding:16px 18px;min-width:0}",
    ".sp-box .sp-grid{padding-top:6px}",
    ".sp-arch{text-align:left;padding:12px;border-radius:12px;border:1px solid var(--line);background:var(--surface-2);display:flex;flex-direction:column;gap:6px;min-width:0}",
    ".sp-arch:hover,.sp-arch:focus-visible{border-color:rgba(var(--amber-rgb),.5);outline:none}",
    ".sp-arch[aria-pressed=true]{border-color:var(--amber);box-shadow:0 0 0 1px var(--amber)}",
    ".sp-arch b{color:var(--ink-strong);font-size:13.5px}",
    ".sp-arch small{color:var(--muted);font-size:11.5px}",
    ".sp-arch .sp-tag{align-self:flex-start;font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--amber);border:1px solid rgba(var(--amber-rgb),.5);border-radius:8px;padding:1px 6px}",
    "@media (max-width:900px){.sp{grid-template-columns:minmax(0,1fr)}.sp-side{position:static}}",
    "@media (prefers-reduced-motion:reduce){.sp-card{transition:none}.sp-card:hover,.sp-card:focus-visible,.sp-card[aria-pressed=true]{transform:none}}",
  ].join("");

  var NONE_TEXT = "No persona. Nothing is added to the prompt: your mind speaks in the plain voice of its " +
    "model, under the constitution and with all its tools and memory.";
  var HOW = ["Your persona is the SOUL.md text that rides at the top of every prompt, in its stable, cached part.",
    "With prompt caching, the first reply writes it to the cache and every reply after that reads it back at " +
    "a fraction of the normal input price, so a persona stays in your cached prefix at marginal cost.",
    "A brain without prompt caching pays full price for it on every reply. None adds nothing at all."];

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function md(text) {
    var f = window._aeLocal && window._aeLocal.md;
    if (f) return f(text);
    var d = document.createElement("div"); d.textContent = text;
    return "<pre>" + d.innerHTML + "</pre>";
  }
  function when(iso) { return String(iso || "").replace("T", " "); }
  function cost(n) { return "+" + Number(n || 0).toLocaleString() + " tokens"; }

  /* The first plain line of a soul, for the "Your own" card. */
  function firstLine(text) {
    var ls = String(text || "").split("\n").map(function (l) { return l.trim().replace(/^_+|_+$/g, ""); })
      .filter(function (l) { return l && l[0] !== "#" && l.indexOf("---") !== 0; });
    var s = ls[0] || "A persona your mind grew or you wrote.";
    return s.length > 90 ? s.slice(0, 88) + "…" : s;
  }

  /* The art, or the sigil when a card has no picture (or it fails to load). */
  function art(t, nowTag) {
    var a = h("div", "sp-art", t.sigil || "✦");
    if (t.art) {
      var img = new Image(); img.alt = ""; img.loading = "lazy"; img.src = t.art;
      img.addEventListener("error", function () { img.remove(); });
      a.appendChild(img);
    }
    if (nowTag) a.appendChild(h("span", "sp-now", "current"));
    return a;
  }

  function card(t, isNow) {
    var b = h("button", "sp-card"); b.type = "button"; b.dataset.id = t.id;
    b.setAttribute("aria-pressed", "false");
    if (isNow) b.setAttribute("aria-current", "true");
    b.appendChild(art(t, isNow));
    b.appendChild(h("span", "sp-name", t.title));
    b.appendChild(h("span", "sp-tag", t.tagline));
    return b;
  }

  function mount(host) {
    if (!document.getElementById("spStyle")) {
      var st = document.createElement("style"); st.id = "spStyle"; st.textContent = CSS;
      document.head.appendChild(st);
    }
    var root = h("div", "sp"); root.id = "soulPicker"; host.appendChild(root);
    var state = { g: null, pick: null };

    var main = h("div", "sp-main"); root.appendChild(main);
    var head = h("div", "sp-head"); main.appendChild(head);
    var hl = h("div", ""); head.appendChild(hl);
    hl.appendChild(h("div", "sp-eyebrow", "Persona"));
    hl.appendChild(h("h2", "", "Pick a persona"));
    hl.appendChild(h("p", "", "Changes take effect on your next reply. Your current persona is saved automatically."));
    var now = h("p", "sp-note", "Reading the persona…"); hl.appendChild(now);
    var how = h("button", "sp-how", "How tokens work ⓘ"); how.type = "button"; how.id = "spHow";
    how.setAttribute("aria-expanded", "false"); head.appendChild(how);
    var explain = h("div", "sp-explain"); explain.id = "spExplain"; explain.hidden = true; main.appendChild(explain);
    HOW.forEach(function (s) { explain.appendChild(h("p", "", s)); });
    how.addEventListener("click", function () {
      explain.hidden = !explain.hidden; how.setAttribute("aria-expanded", String(!explain.hidden));
    });

    var waiver = h("div", "sp-waiver"); waiver.id = "spWaiver"; waiver.hidden = true; main.appendChild(waiver);
    var grid = h("div", "sp-grid"); main.appendChild(grid);
    var saved = h("div", "sp-box"); main.appendChild(saved);

    var side = h("aside", "sp-side"); side.id = "spSide"; root.appendChild(side);
    var sideArt = h("div", ""); side.appendChild(sideArt);
    var sb = h("div", "sp-sbody"); side.appendChild(sb);
    var title = h("h3", "sp-stitle", "Pick a card"); title.id = "spTitle"; sb.appendChild(title);
    var stag = h("div", "sp-stag", "Pick a card to meet them."); sb.appendChild(stag);
    var scost = h("div", "sp-scost", ""); sb.appendChild(scost);
    var use = h("button", "sp-btn", "Use this persona"); use.id = "spUse"; use.type = "button"; use.disabled = true;
    sb.appendChild(use);
    var view = h("button", "sp-ghost", "View SOUL.md"); view.id = "spView"; view.type = "button"; view.disabled = true;
    view.setAttribute("aria-expanded", "false"); sb.appendChild(view);
    var preview = h("div", "sp-preview"); preview.id = "spPreview"; preview.hidden = true; sb.appendChild(preview);
    var note = h("div", "sp-note", ""); note.id = "spNote"; sb.appendChild(note);
    view.addEventListener("click", function () {
      preview.hidden = !preview.hidden; view.setAttribute("aria-expanded", String(!preview.hidden));
      view.textContent = preview.hidden ? "View SOUL.md" : "Hide SOUL.md";
    });

    // The waiver: its words while the box is unticked, the box itself always.
    var wText = h("div", "sp-wtext"); waiver.appendChild(wText);
    var wLabel = h("label", "sp-wbox"); waiver.appendChild(wLabel);
    var wBox = document.createElement("input"); wBox.type = "checkbox"; wBox.id = "spSign";
    wLabel.appendChild(wBox); wLabel.appendChild(document.createTextNode(" I'm in it for the character."));
    wBox.addEventListener("change", function () {
      var on = wBox.checked; wBox.disabled = true;
      fetch("/api/soul/waiver", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on: on }) })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (d) { state.g.waiver_signed = d.waiver_signed; drawWaiver(state.g); })
        .catch(function () { wBox.checked = !on; })
        .then(function () { wBox.disabled = false; });
    });

    function drawWaiver(g) {
      var on = !!g.waiver_signed;
      root.classList.toggle("sp-plain", !on);
      waiver.hidden = false; wBox.checked = on; wText.hidden = on;
      wText.textContent = "";
      wText.appendChild(h("div", "sp-eyebrow", "Persona waiver"));
      (g.waiver_text || []).forEach(function (s) { wText.appendChild(h("p", "", s)); });
      if (g.waiver_note) wText.appendChild(h("small", "", g.waiver_note));
    }

    function label(g) {
      var c = g.current, t = g.templates.filter(function (x) { return x.id === c.template; })[0];
      if (t) return "Now: " + t.title + " (" + cost(c.tokens) + ").";
      if (c.archive) return "Now: your saved persona from " + when(g.archive.filter(function (a) { return a.name === c.archive; })[0].saved) +
        " (" + cost(c.tokens) + ").";
      return "Now: your mind's own persona (" + cost(c.tokens) + ").";
    }

    function select(kind, item) {
      state.pick = { kind: kind, item: item };
      root.querySelectorAll(".sp-card,.sp-arch").forEach(function (b) {
        b.setAttribute("aria-pressed", String(b === item._el));
      });
      var c = state.g.current;
      var isNow = kind === "own" || (kind === "template" ? c.template === item.id : c.archive === item.name);
      var shown = kind === "archive"
        ? { title: "Saved " + when(item.saved), sigil: "✦", art: "/static/personas/own.webp",
            tagline: firstLine(item.content) }
        : item;
      sideArt.innerHTML = ""; sideArt.appendChild(art(shown, false));
      title.textContent = shown.title;
      stag.textContent = shown.tagline;
      scost.textContent = kind === "template" && item.id === "none" ? NONE_TEXT + " +0 tokens."
        : "Adds " + cost(item.tokens).slice(1) + " to each prompt, from the cached prefix.";
      if (item.content) preview.innerHTML = md(item.content);
      else preview.textContent = NONE_TEXT;
      view.disabled = false;
      use.disabled = isNow;
      use.textContent = isNow ? "This is the current persona"
        : (kind === "template" ? (item.id === "none" ? "Use no persona" : "Use " + item.title) : "Restore this persona");
      note.textContent = "";
    }

    function draw(g) {
      state.g = g; now.textContent = label(g); drawWaiver(g);
      grid.innerHTML = "";
      g.templates.forEach(function (t) {
        var b = card(t, g.current.template === t.id); t._el = b;
        b.addEventListener("click", function () { select("template", t); });
        grid.appendChild(b);
      });
      if (g.current.template == null && g.current.archive == null) {
        var own = { id: "own", title: "Your own", sigil: "✦", art: "/static/personas/own.webp",
                    tokens: g.current.tokens, tagline: firstLine(g.current.content), content: g.current.content };
        var ob = card(own, true); own._el = ob;
        ob.addEventListener("click", function () { select("own", own); });
        grid.appendChild(ob);
      }
      saved.innerHTML = "";
      saved.style.display = g.archive.length ? "" : "none";
      saved.appendChild(h("div", "sp-eyebrow", "Saved personas"));
      saved.appendChild(h("p", "", "Personas this body set aside when you chose another. Pick one to read it or bring it back."));
      var sg = h("div", "sp-grid"); saved.appendChild(sg);
      g.archive.forEach(function (a) {
        var b = h("button", "sp-arch"); b.type = "button"; b.dataset.name = a.name; a._el = b;
        b.setAttribute("aria-pressed", "false");
        if (g.current.archive === a.name) b.appendChild(h("span", "sp-tag", "current"));
        b.appendChild(h("b", "", "Saved " + when(a.saved)));
        b.appendChild(h("small", "", firstLine(a.content) + " · " + cost(a.tokens)));
        b.addEventListener("click", function () { select("archive", a); });
        sg.appendChild(b);
      });
    }

    use.addEventListener("click", function () {
      var p = state.pick; if (!p || p.kind === "own") return;
      var body = p.kind === "template" ? { template: p.item.id } : { archive: p.item.name };
      use.disabled = true; note.textContent = "Writing…";
      fetch("/api/soul/choose", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
        .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.error || r.status); return d; }); })
        .then(function (d) {
          draw(d);
          var msg = p.kind === "template"
            ? (p.item.id === "none" ? "No persona from the next reply: +0 tokens." : p.item.title + " is now your mind's persona, from its next reply.")
            : "Your saved persona from " + when(p.item.saved) + " is restored, from the next reply.";
          var a = d.archive.filter(function (x) { return x.name === d.archived; })[0];
          if (a) msg += " The persona it had before is saved under Saved " + when(a.saved) + ".";
          var again = p.kind === "template"
            ? d.templates.filter(function (x) { return x.id === p.item.id; })[0]
            : d.archive.filter(function (x) { return x.name === p.item.name; })[0];
          if (again) select(p.kind, again);
          note.textContent = msg;
        })
        .catch(function (e) { use.disabled = false; note.textContent = "Not changed: " + e.message; });
    });

    fetch("/api/soul/gallery").then(function (r) { return r.json(); })
      .then(draw)
      .catch(function () { now.textContent = "The body did not answer. Open the card again to retry."; });
  }

  window.AeSoulPicker = { mount: mount };
})();
