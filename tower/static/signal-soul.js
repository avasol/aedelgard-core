/* THE SOUL PICKER — choose who your mind is from ready-made souls.
 *
 * Fed by GET /api/soul/gallery and POST /api/soul/choose
 * (tower/soul_routes.py, harness/soul_gallery.py). A preview writes nothing;
 * "Use this soul" replaces SOUL.md, and the body saves the soul it had first,
 * so every choice can be undone from the "Saved souls" row.
 *
 * A signal script (docs/SPEC_signal_convoy.md §0): one IIFE, no dependencies,
 * its own CSS on the livery tokens. aedelgard-nav.js opens it from the
 * Identity & voice card through window.AeSoulPicker.mount(el).
 */
(function () {
  "use strict";

  var CSS = [
    ".sp{display:flex;flex-direction:column;gap:14px;color:var(--ink);font-size:13px;min-width:0}",
    ".sp button{font:inherit;color:inherit;cursor:pointer}",
    ".sp-box{background:var(--surface-1);border:1px solid var(--line);border-radius:14px;padding:16px 18px;min-width:0}",
    ".sp-eyebrow{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--amber)}",
    ".sp h2{margin:4px 0 6px;font-size:20px;color:var(--ink-strong);font-weight:600}",
    ".sp p{margin:0 0 6px;color:var(--muted);line-height:1.45}",
    ".sp-link{background:none;border:0;padding:0;color:var(--amber)!important;text-decoration:underline}",
    ".sp-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px}",
    ".sp-card,.sp-arch{text-align:left;padding:12px;border-radius:12px;border:1px solid var(--line);background:var(--surface-2);display:flex;flex-direction:column;gap:6px;min-width:0;transition:border-color .2s,transform .2s}",
    ".sp-card:hover,.sp-arch:hover,.sp-card:focus-visible,.sp-arch:focus-visible{border-color:rgba(var(--amber-rgb),.5);outline:none;transform:translateY(-1px)}",
    ".sp-card[aria-pressed=true],.sp-arch[aria-pressed=true]{border-color:var(--amber);box-shadow:0 0 0 1px var(--amber)}",
    ".sp-card b,.sp-arch b{color:var(--ink-strong);font-size:13.5px}",
    ".sp-card small,.sp-arch small{color:var(--muted);line-height:1.35;font-size:11.5px}",
    ".sp-now{align-self:flex-start;font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--amber);border:1px solid rgba(var(--amber-rgb),.5);border-radius:8px;padding:1px 6px}",
    ".sp-row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}",
    ".sp-btn{height:34px;padding:0 14px;border-radius:9px;border:1px solid var(--amber);background:var(--amber);color:var(--bg)!important;font-weight:600}",
    ".sp-btn[disabled]{opacity:.45;cursor:default}",
    ".sp-preview{max-height:46vh;overflow:auto;padding:12px 14px;border-radius:10px;background:var(--surface-2);border:1px solid var(--line);overflow-wrap:anywhere;line-height:1.5}",
    ".sp-preview pre{white-space:pre-wrap}",
    ".sp-note{color:var(--ink-strong)}",
  ].join("");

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

  function mount(host) {
    if (!document.getElementById("spStyle")) {
      var st = document.createElement("style"); st.id = "spStyle"; st.textContent = CSS;
      document.head.appendChild(st);
    }
    var root = h("div", "sp"); root.id = "soulPicker"; host.appendChild(root);
    var state = { g: null, pick: null };

    var head = h("div", "sp-box"); root.appendChild(head);
    head.appendChild(h("div", "sp-eyebrow", "Identity & voice"));
    head.appendChild(h("h2", "", "Choose a soul"));
    head.appendChild(h("p", "", "A soul is who your mind is and how it speaks. Choosing one replaces its SOUL.md " +
      "from the next reply. The soul it has now is saved first, so you can always come back to it."));
    var off = h("p", ""); head.appendChild(off);
    off.appendChild(document.createTextNode("Want no personality at all? Switch the Identity & voice layer off in the "));
    var ps = h("button", "sp-link", "Prompt Studio"); ps.type = "button"; off.appendChild(ps);
    off.appendChild(document.createTextNode("."));
    ps.addEventListener("click", function () {
      var d = document.querySelector("#mayaSidebar [data-door='prompt_studio']");
      if (d) d.click();
    });
    var now = h("p", "sp-note", "Reading the soul…"); head.appendChild(now);

    var grid = h("div", "sp-grid"); root.appendChild(grid);
    var saved = h("div", "sp-box"); root.appendChild(saved);
    var pane = h("div", "sp-box"); root.appendChild(pane);
    var title = h("h2", "", "Pick a soul to read it"); pane.appendChild(title);
    var preview = h("div", "sp-preview"); preview.id = "spPreview"; pane.appendChild(preview);
    var row = h("div", "sp-row"); row.style.marginTop = "10px"; pane.appendChild(row);
    var use = h("button", "sp-btn", "Use this soul"); use.id = "spUse"; use.type = "button"; use.disabled = true;
    row.appendChild(use);
    var note = h("span", "sp-note", ""); note.id = "spNote"; row.appendChild(note);

    function label(g) {
      var c = g.current, t = g.templates.filter(function (x) { return x.id === c.template; })[0];
      if (t) return "Now: " + t.title + ".";
      if (c.archive) return "Now: your saved soul from " + when(g.archive.filter(function (a) { return a.name === c.archive; })[0].saved) + ".";
      return c.content ? "Now: your mind's own soul (" + c.chars.toLocaleString() + " characters)." : "Now: no soul file.";
    }

    function select(kind, item) {
      state.pick = { kind: kind, item: item };
      root.querySelectorAll(".sp-card,.sp-arch").forEach(function (b) {
        b.setAttribute("aria-pressed", String(b === item._el));
      });
      title.textContent = kind === "template" ? item.title : "Saved " + when(item.saved);
      preview.innerHTML = md(item.content);
      var isNow = kind === "template" ? state.g.current.template === item.id : state.g.current.archive === item.name;
      use.disabled = isNow;
      use.textContent = isNow ? "This is the current soul" : (kind === "template" ? "Use this soul" : "Restore this soul");
      note.textContent = "";
    }

    function draw(g) {
      state.g = g; now.textContent = label(g);
      grid.innerHTML = "";
      g.templates.forEach(function (t) {
        var b = h("button", "sp-card"); b.type = "button"; b.dataset.id = t.id; t._el = b;
        b.setAttribute("aria-pressed", "false");
        if (g.current.template === t.id) { b.setAttribute("aria-current", "true"); b.appendChild(h("span", "sp-now", "current")); }
        b.appendChild(h("b", "", t.title)); b.appendChild(h("small", "", t.tagline));
        b.addEventListener("click", function () { select("template", t); });
        grid.appendChild(b);
      });
      saved.innerHTML = "";
      saved.style.display = g.archive.length ? "" : "none";
      saved.appendChild(h("div", "sp-eyebrow", "Saved souls"));
      saved.appendChild(h("p", "", "Souls this body set aside when you chose another. Pick one to read it or bring it back."));
      var sg = h("div", "sp-grid"); saved.appendChild(sg);
      g.archive.forEach(function (a) {
        var b = h("button", "sp-arch"); b.type = "button"; b.dataset.name = a.name; a._el = b;
        b.setAttribute("aria-pressed", "false");
        if (g.current.archive === a.name) b.appendChild(h("span", "sp-now", "current"));
        b.appendChild(h("b", "", "Saved " + when(a.saved)));
        b.appendChild(h("small", "", a.chars.toLocaleString() + " characters"));
        b.addEventListener("click", function () { select("archive", a); });
        sg.appendChild(b);
      });
    }

    use.addEventListener("click", function () {
      var p = state.pick; if (!p) return;
      var body = p.kind === "template" ? { template: p.item.id } : { archive: p.item.name };
      use.disabled = true; note.textContent = "Writing…";
      fetch("/api/soul/choose", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
        .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.error || r.status); return d; }); })
        .then(function (d) {
          draw(d);
          var msg = p.kind === "template"
            ? p.item.title + " is now your mind's soul, from its next reply."
            : "Your saved soul from " + when(p.item.saved) + " is restored, from the next reply.";
          var a = d.archive.filter(function (x) { return x.name === d.archived; })[0];
          if (a) msg += " The soul it had before is saved under Saved " + when(a.saved) + ".";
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
