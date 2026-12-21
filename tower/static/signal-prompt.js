/* THE PROMPT MANAGER — the prompt as the body assembles it now, drawn to scale.
 *
 * Every figure comes from GET /api/prompt/anatomy (harness/prompt_anatomy.py):
 *   exact      characters, hashes, the provider's usage counts for calls made
 *   estimated  tokens per layer, always written with a leading "≈"
 * Nothing on this page is typed in by hand, and nothing asks a model.
 *
 * A signal script (docs/SPEC_signal_convoy.md §0): one IIFE, no dependencies,
 * its own CSS on the livery tokens. aedelgard-nav.js hands it the Prompt
 * Studio door through window.AePromptManager.mount(el).
 */
(function () {
  "use strict";

  var HUES = { tools: 215, constitution: 36, scars: 8, soul: 328, extensions: 268,
               memory: 190, project_context: 158, body_truths: 96, skills_index: 232, armory_index: 20, core: 48,
               budget: 0, heading: 60, wake_up: 176, first_run: 300, daily_context: 204, clock: 0 };
  /* Cache series colors are livery-independent on purpose: a semantic green for
     reads can never collide with the violet write bars, whatever the skin does
     to the amber token. */
  var CACHE = { read: "#6ec98f", write: "#c98bd9", input: "#e0917f", reply: "var(--muted)" };
  var CSS = [
    ".pm{display:flex;flex-direction:column;gap:14px;color:var(--ink);font-size:13px}",
    ".pm button{font:inherit;color:inherit;cursor:pointer}",
    ".pm-card{background:var(--surface-1);border:1px solid var(--line);border-radius:14px;padding:16px 18px}",
    ".pm-eyebrow{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--amber)}",
    ".pm-head{display:flex;gap:14px;align-items:flex-start;flex-wrap:wrap}",
    ".pm-head h2{margin:4px 0 2px;font-size:20px;color:var(--ink-strong);font-weight:600}",
    ".pm-head p{margin:0;color:var(--muted)}",
    ".pm-actions{margin-left:auto;display:flex;gap:8px;flex-wrap:wrap}",
    ".pm-btn{height:32px;padding:0 12px;border-radius:9px;border:1px solid var(--line);background:var(--surface-2);display:inline-flex;align-items:center;gap:6px;text-decoration:none;color:var(--ink)}",
    ".pm-btn:hover,.pm-btn:focus-visible{border-color:rgba(var(--amber-rgb),.6);color:var(--ink-strong);outline:none}",
    ".pm-btn.primary{background:var(--amber);color:var(--bg);border-color:var(--amber);font-weight:600}",
    ".pm-btn[disabled]{opacity:.45;cursor:default}",
    ".pm-sets{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:14px}",
    ".pm-set{text-align:left;padding:12px;border-radius:12px;border:1px solid var(--line);background:var(--surface-2);display:flex;flex-direction:column;gap:7px;min-width:0;transition:border-color .2s,transform .2s,box-shadow .3s}",
    ".pm-set:hover{transform:translateY(-1px);border-color:rgba(var(--amber-rgb),.45)}",
    ".pm-set[aria-pressed=true]{border-color:var(--amber);box-shadow:0 0 0 1px var(--amber),0 8px 28px -14px rgba(var(--amber-rgb),.9)}",
    ".pm-set b{font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:var(--ink-strong)}",
    ".pm-set small{color:var(--muted);line-height:1.35;font-size:11.5px}",
    ".pm-set .pm-num{font-variant-numeric:tabular-nums;color:var(--amber);font-size:12px}",
    ".pm-mini{display:flex;height:6px;border-radius:3px;overflow:hidden;background:rgba(var(--ink-rgb),.06)}",
    ".pm-mini i{display:block;height:100%;transition:flex-grow .5s cubic-bezier(.2,.8,.2,1)}",
    ".pm-row{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}",
    ".pm-row .pm-big{font-size:22px;color:var(--ink-strong);font-variant-numeric:tabular-nums;font-weight:600}",
    ".pm-row .pm-dim{color:var(--muted)}",
    ".pm-chip{display:inline-flex;align-items:center;gap:6px;height:24px;padding:0 9px;border-radius:12px;border:1px solid var(--line);font-size:11.5px;color:var(--ink-dim,var(--muted))}",
    ".pm-chip i{width:7px;height:7px;border-radius:50%;background:var(--muted)}",
    ".pm-chip.ok i{background:#7fc98a;box-shadow:0 0 8px #7fc98a}.pm-chip.warn i{background:#e0917f;box-shadow:0 0 8px #e0917f}",
    ".pm-bar{display:flex;height:64px;margin-top:14px;border-radius:10px;overflow:hidden;background:rgba(var(--ink-rgb),.04);gap:2px}",
    ".pm-seg{flex:0 1 0;min-width:0;border:0;padding:0;position:relative;overflow:hidden;background:hsl(var(--h) 46% 46%);transition:flex-grow .6s cubic-bezier(.2,.8,.2,1),opacity .4s,filter .2s}",
    ".pm-seg::after{content:'';position:absolute;inset:0;background:linear-gradient(180deg,rgba(255,255,255,.22),rgba(255,255,255,0) 45%,rgba(0,0,0,.28))}",
    ".pm-seg span{position:absolute;left:8px;bottom:6px;z-index:1;font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;color:rgba(255,255,255,.92);white-space:nowrap;text-shadow:0 1px 2px rgba(0,0,0,.6)}",
    ".pm-seg:hover,.pm-seg:focus-visible{filter:brightness(1.25);outline:none}",
    ".pm-seg[aria-pressed=true]{box-shadow:inset 0 0 0 2px var(--ink-strong);filter:brightness(1.2)}",
    ".pm-seg.dyn{background:repeating-linear-gradient(135deg,hsl(var(--h) 40% 40%) 0 6px,hsl(var(--h) 40% 30%) 6px 12px)}",
    ".pm-seg.off{opacity:.0}",
    ".pm.warm .pm-seg.stable::before{content:'';position:absolute;inset:0;z-index:1;background:linear-gradient(100deg,transparent 30%,rgba(255,255,255,.28) 50%,transparent 70%);transform:translateX(-120%);animation:pm-sheen 5.5s ease-in-out infinite}",
    "@keyframes pm-sheen{0%,55%{transform:translateX(-120%)}100%{transform:translateX(120%)}}",
    "@media (prefers-reduced-motion:reduce){.pm *{animation:none!important;transition:none!important}}",
    ".pm-brackets{display:flex;gap:2px;margin-top:6px;font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}",
    ".pm-brackets div{flex:0 1 0;min-width:0;border-top:1px solid var(--line);padding-top:5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;transition:flex-grow .6s cubic-bezier(.2,.8,.2,1)}",
    ".pm-brackets .fresh{border-top-style:dashed;text-align:right;min-width:max-content;padding-left:10px}",
    ".pm-window{margin-top:14px}.pm-window .pm-mini{height:8px}",
    ".pm-cols{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:14px}",
    ".pm-list{display:flex;flex-direction:column;gap:2px;margin-top:10px}",
    ".pm-item{display:grid;grid-template-columns:10px minmax(0,1fr) auto auto 38px;gap:10px;align-items:center;padding:7px 8px;border-radius:9px;border:1px solid transparent;background:none;text-align:left;width:100%}",
    ".pm-item:hover{background:rgba(var(--ink-rgb),.04)}",
    ".pm-item[aria-pressed=true]{border-color:rgba(var(--amber-rgb),.5);background:rgba(var(--amber-rgb),.07)}",
    ".pm-item .sw{width:10px;height:22px;border-radius:3px;background:hsl(var(--h) 46% 46%)}",
    ".pm-item.dyn .sw{background:repeating-linear-gradient(135deg,hsl(var(--h) 40% 44%) 0 3px,hsl(var(--h) 40% 30%) 3px 6px)}",
    ".pm-item .nm{color:var(--ink-strong);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}",
    ".pm-item .nm small{display:block;color:var(--muted);font-size:11px}",
    ".pm-item .n{font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap}",
    ".pm-item .n small{display:block;color:var(--muted);font-size:11px}",
    ".pm-item.off .nm,.pm-item.off .n{opacity:.45}",
    ".pm-item.over .n.ch,.pm-item.over .n.ch small,.pm-facts .over b{color:#e0715f}",
    ".pm-seg.over{box-shadow:inset 0 -5px 0 #e0715f}",
    ".pm-note.pm-gap{margin-bottom:12px}",
    ".pm-group{margin:12px 0 2px;font-size:10.5px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}",
    ".pm-switch{width:34px;height:20px;border-radius:10px;border:1px solid var(--line);background:var(--surface-3);position:relative;padding:0;flex:none}",
    ".pm-switch::after{content:'';position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:var(--muted);transition:transform .2s,background .2s}",
    ".pm-switch[aria-checked=true]{background:rgba(var(--amber-rgb),.25);border-color:rgba(var(--amber-rgb),.6)}",
    ".pm-switch[aria-checked=true]::after{transform:translateX(14px);background:var(--amber)}",
    ".pm-switch[disabled]{opacity:.5;cursor:default}",
    ".pm-lock{width:34px;text-align:center;color:var(--muted);font-size:10px;letter-spacing:.08em}",
    ".pm-insp h3{margin:4px 0 2px;font-size:16px;color:var(--ink-strong)}",
    ".pm-facts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin:12px 0}",
    ".pm-facts div{background:var(--surface-2);border:1px solid var(--line);border-radius:9px;padding:8px 10px;min-width:0}",
    ".pm-facts b{display:block;color:var(--ink-strong);font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}",
    ".pm-facts small{color:var(--muted);font-size:10.5px;letter-spacing:.06em;text-transform:uppercase}",
    ".pm-text{margin:10px 0 0;max-height:420px;overflow:auto;background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:12px;font:12px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--ink);white-space:pre-wrap;word-break:break-word}",
    ".pm-meas{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:12px}",
    ".pm-meas div{border-left:3px solid var(--c);padding-left:10px}",
    ".pm-meas b{display:block;font-size:20px;color:var(--ink-strong);font-variant-numeric:tabular-nums;font-weight:600}",
    ".pm-meas small{color:var(--muted)}",
    ".pm-hist{display:flex;align-items:flex-end;gap:3px;height:54px;margin-top:14px}",
    ".pm-hist div{flex:1 1 0;min-width:3px;max-width:18px;display:flex;flex-direction:column-reverse;border-radius:2px;overflow:hidden}",
    ".pm-hist i{display:block}",
    ".pm-legend{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:10px;font-size:11px;color:var(--muted)}",
    ".pm-legend span{display:inline-flex;align-items:center;gap:5px}",
    ".pm-legend i{width:9px;height:9px;border-radius:2px;background:var(--c)}",
    ".pm-note{color:var(--muted);font-size:11.5px;line-height:1.5;margin:10px 0 0}",
    ".pm-where p{margin:6px 0 0;line-height:1.55;color:var(--ink)}.pm-where p b{color:var(--ink-strong)}",
    ".pm-where .pm-to[data-reach=remote]{color:var(--amber)}.pm-where .pm-to[data-reach=local],.pm-where .pm-to[data-reach=network]{color:var(--ok)}",
    ".pm-pending{position:sticky;bottom:10px;z-index:5;display:flex;gap:12px;align-items:center;flex-wrap:wrap;background:var(--surface-3);border:1px solid var(--amber);border-radius:12px;padding:10px 14px;box-shadow:0 14px 40px -18px rgba(0,0,0,.9)}",
    ".pm-pending p{margin:0;flex:1 1 260px;color:var(--ink-strong)}.pm-pending p small{display:block;color:var(--muted)}",
    "@media (max-width:980px){.pm-cols{grid-template-columns:1fr}.pm-sets{grid-template-columns:repeat(2,minmax(0,1fr))}.pm-facts,.pm-meas{grid-template-columns:repeat(2,minmax(0,1fr))}}",
    "@media (max-width:560px){.pm-item{grid-template-columns:10px minmax(0,1fr) auto 38px}.pm-item .n.ch{display:none}.pm-seg span{display:none}}"
  ].join("\n");

  var root = null, data = null, staged = null, selected = "constitution", timer = null, texts = {}, insp = null;
  var where = { brain: null, drone: null };   // harness/word_route.py, via /api/model and /api/drone

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function num(n) { return n == null ? "—" : Number(n).toLocaleString("en-US"); }
  function tok(n) { return n == null ? "not measured" : "≈ " + num(n) + " tok"; }
  function hue(id) { return HUES[id] == null ? 40 : HUES[id]; }
  /* The server's canonical cache-mode descriptor (implicit / explicit / none).
     An older body that reports no mode is read as explicit caching. */
  function cacheMode() { return (data && data.cache && data.cache.mode) || "explicit"; }

  /* ---- the state the page is showing: what is applied, or what is staged ---- */
  function included(row) {
    if (!row.switchable) return row.included;
    return staged && staged[row.id] != null ? staged[row.id] : row.included;
  }
  function dirty() {
    if (!staged || !data) return [];
    return data.layers.filter(function (r) { return r.switchable && staged[r.id] != null && staged[r.id] !== r.included; });
  }
  function quicksetOf(map) {
    var hit = null;
    data.quicksets.forEach(function (q) {
      var same = data.layers.every(function (r) {
        return !r.switchable || (q.layers.indexOf(r.id) !== -1) === map(r);
      });
      if (same) hit = q.id;
    });
    return hit;
  }
  function sumTokens(pred) {
    return data.layers.reduce(function (a, r) { return a + (pred(r) && r.est_tokens ? r.est_tokens : 0); }, 0);
  }

  /* ---- where it goes: the plain statement a newcomer reads first ---- */
  function drawWhere() {
    var card = el("div", "pm-card pm-where"), b = where.brain, d = where.drone;
    card.id = "pmWhere";
    card.appendChild(el("div", "pm-eyebrow", "What leaves this computer"));
    var to = function (w) {
      var s = el("b", "pm-to", w && w.line ? w.line : "destination unknown");
      s.dataset.reach = (w && w.reach) || "unknown";
      return s;
    };
    var away = b && b.reach === "remote";
    card.appendChild(el("p", "", "A model knows only what it is sent. Every turn, including the ones the mind starts on its own, sends the brain the prompt below, the recent conversation, your message and the results of any tool it ran."));
    var p1 = el("p");
    p1.appendChild(document.createTextNode("Brain: "));
    p1.appendChild(to(b));
    p1.appendChild(document.createTextNode(away ? ". The company there can read all of it." : ({ local: ". None of it leaves this computer.", network: ". None of it leaves your network." })[b && b.reach] || "."));
    card.appendChild(p1);
    card.appendChild(el("p", "", "Stays on this computer: the rest of your history, the memory palace (only what is recalled goes), your files (only what the mind opens goes), and your keys (each goes only to its own service)."));
    if (d && d.line) {
      var p2 = el("p");
      p2.appendChild(document.createTextNode("Drone: "));
      p2.appendChild(to(d));
      p2.appendChild(document.createTextNode(". A drone job carries its brief and the files it works on."));
      card.appendChild(p2);
    }
    card.appendChild(el("p", "pm-note", "Tools that reach the web send their queries to those services. Switch a layer off below and it is no longer sent."));
    return card;
  }
  function loadWhere() {
    var get = function (u) { return fetch(u).then(function (r) { return r.ok ? r.json() : {}; }).catch(function () { return {}; }); };
    return Promise.all([get("/api/model"), get("/api/drone")]).then(function (r) {
      var next = { brain: r[0].words || null, drone: (r[1].selected && r[1].words) || null };
      if (JSON.stringify(next) !== JSON.stringify(where)) { where = next; draw(); }
    });
  }

  /* ---- drawing ---- */
  function segment(id, title, chars, cls, on, over) {
    var b = el("button", "pm-seg " + cls + (on ? "" : " off") + (over ? " over" : ""));
    b.type = "button";
    b.dataset.id = id;
    b.style.setProperty("--h", hue(id));
    b.style.flexGrow = on ? Math.max(chars || 0, 1) : 0;
    b.setAttribute("aria-pressed", String(selected === id));
    b.setAttribute("aria-label", title + ", " + num(chars) + " characters");
    b.title = title + " · " + num(chars) + " chars" + (over ? " · over its budget" : "");
    b.appendChild(el("span", "", title));
    b.addEventListener("click", function () { select(id); });
    return b;
  }

  function drawHead() {
    var card = el("div", "pm-card"), head = el("div", "pm-head"), left = el("div");
    left.appendChild(el("div", "pm-eyebrow", "Prompt manager"));
    left.appendChild(el("h2", "", "What rides to the model"));
    left.appendChild(el("p", "", "Measured by the body as it assembles the prompt. Sizes are exact; tokens marked ≈ are estimates."));
    var acts = el("div", "pm-actions"), copy = el("button", "pm-btn", "Copy prompt"), dl = el("a", "pm-btn", "Download");
    copy.type = "button"; copy.id = "pmCopyAll";
    copy.addEventListener("click", function () { fetchText("all").then(function (t) { copyText(t, copy, "Copy prompt"); }); });
    dl.href = "/api/prompt/download"; dl.id = "pmDownloadAll"; dl.setAttribute("download", "");
    acts.appendChild(copy); acts.appendChild(dl);
    head.appendChild(left); head.appendChild(acts); card.appendChild(head);

    var sets = el("div", "pm-sets"), now = quicksetOf(included);
    sets.setAttribute("role", "group"); sets.setAttribute("aria-label", "Quicksets");
    data.quicksets.forEach(function (q) {
      var b = el("button", "pm-set"), mini = el("div", "pm-mini");
      b.type = "button"; b.dataset.quickset = q.id;
      b.setAttribute("aria-pressed", String(now === q.id));
      var on = function (r) { return !r.switchable ? r.included : q.layers.indexOf(r.id) !== -1; };
      data.layers.forEach(function (r) {
        if (r.side !== "stable" || !r.chars || !on(r)) return;
        var i = el("i"); i.style.flexGrow = r.chars; i.style.background = "hsl(" + hue(r.id) + " 46% 46%)";
        mini.appendChild(i);
      });
      var pad = el("i"); pad.style.flexGrow = data.layers.reduce(function (a, r) {
        return a + (r.side === "stable" && r.chars && !on(r) ? r.chars : 0); }, 0);
      mini.appendChild(pad);
      b.appendChild(el("b", "", q.title));
      b.appendChild(mini);
      b.appendChild(el("span", "pm-num", tok(sumTokens(function (r) { return r.side === "stable" && on(r); })) + " stable"));
      b.appendChild(el("small", "", q.summary));
      b.addEventListener("click", function () {
        staged = {};
        data.layers.forEach(function (r) { if (r.switchable) staged[r.id] = q.layers.indexOf(r.id) !== -1; });
        draw();
      });
      sets.appendChild(b);
    });
    card.appendChild(sets);
    return card;
  }

  function drawStrata() {
    var card = el("div", "pm-card"), row = el("div", "pm-row");
    var stable = data.layers.filter(function (r) { return r.side === "stable"; });
    var dyn = data.layers.filter(function (r) { return r.side === "dynamic"; });
    var sChars = stable.reduce(function (a, r) { return a + (included(r) && r.chars ? r.chars : 0); }, 0);
    var dChars = dyn.reduce(function (a, r) { return a + (included(r) && r.chars ? r.chars : 0); }, 0);
    card.appendChild(el("div", "pm-eyebrow", "The system prompt, to scale"));
    row.appendChild(el("span", "pm-big", num(sChars + dChars + data.tools.chars)));
    row.appendChild(el("span", "pm-dim", "characters, exact"));
    row.appendChild(el("span", "pm-dim", "· " + tok(sumTokens(included) + (data.tools.est_tokens || 0))));
    var c = data.cache, mode = cacheMode(), chip = el("span", "pm-chip"), dot = el("i");
    chip.id = "pmCacheChip"; chip.appendChild(dot);
    var changed = dirty().some(function (r) { return r.side === "stable"; }) || c.prefix === "changed";
    chip.classList.add(changed ? "warn" : (c.warm && c.prefix === "unchanged" ? "ok" : "idle"));
    chip.appendChild(el("span", "", changed ? "Prefix differs from the last call: " + (mode === "implicit" ? "the provider caches it again on its own" : mode === "none" ? "and this brain keeps no cache to reuse" : "the next call writes it again")
      : c.prefix === "unknown" ? "No call yet in this run to compare the prefix with"
      : c.warm ? "Prefix unchanged since the last call" : mode === "implicit" ? "Prefix unchanged since the last call; the provider holds it in its own window" : mode === "none" ? "Prefix unchanged since the last call; nothing is cached on this brain" : "Prefix unchanged, cache window passed"));
    row.appendChild(chip);
    var clock = el("span", "pm-dim"); clock.id = "pmWarm"; row.appendChild(clock);
    card.appendChild(row);

    var bar = el("div", "pm-bar"); bar.id = "pmBar";
    bar.appendChild(segment("tools", "Tool definitions", data.tools.chars, "stable", data.tools.chars > 0));
    stable.forEach(function (r) { bar.appendChild(segment(r.id, r.title, r.chars, "stable", included(r) && r.chars > 0, r.over)); });
    dyn.forEach(function (r) { bar.appendChild(segment(r.id, r.title, r.chars, "dyn", included(r) && r.chars > 0)); });
    card.appendChild(bar);
    var br = el("div", "pm-brackets"), a = el("div", "", "Stable prefix · cacheable"), b = el("div", "fresh", "Rebuilt every turn");
    a.style.flexGrow = sChars + data.tools.chars; b.style.flexGrow = Math.max(dChars, 1);
    br.appendChild(a); br.appendChild(b); card.appendChild(br);

    var u = (data.last_call && data.last_call.usage) || {}, win = data.context_window;
    var used = (u.input_tokens || 0) + (u.cache_read || 0) + (u.cache_write || 0);
    if (win && used) {
      var w = el("div", "pm-window"), m = el("div", "pm-mini"), f = el("i"), rest = el("i");
      f.style.flexGrow = used; f.style.background = "var(--amber)"; rest.style.flexGrow = Math.max(win - used, 0);
      m.appendChild(f); m.appendChild(rest); w.appendChild(m);
      w.appendChild(el("p", "pm-note", "Last call filled " + num(used) + " of " + num(win) + " tokens of the context window ("
        + (used / win * 100).toFixed(1) + "%), counted by the provider. That is the system prompt, the tools and "
        + num(data.conversation.messages) + " messages of conversation."));
      card.appendChild(w);
    }
    return card;
  }

  // The daily logs are cut, not told: config/prompt_budget.json "caps", in characters.
  function capOne(n) { return n ? num(n) : "no cap"; }
  function capLabel(c) {
    return c.today && c.today === c.yesterday ? "cut at " + num(c.today) + " chars a day"
      : "today " + capOne(c.today) + " · yesterday " + capOne(c.yesterday);
  }

  function drawList() {
    var card = el("div", "pm-card");
    card.appendChild(el("div", "pm-eyebrow", "Layers, in the order they ride"));
    var list = el("div", "pm-list"); list.id = "pmList";
    function item(id, title, source, chars, est, cls, row) {
      var wrap = el("div", "pm-item " + cls + (row && !included(row) ? " off" : "") + (row && row.over ? " over" : ""));
      wrap.dataset.id = id; wrap.setAttribute("role", "button"); wrap.tabIndex = 0;
      wrap.setAttribute("aria-pressed", String(selected === id));
      wrap.style.setProperty("--h", hue(id));
      var nm = el("span", "nm", title); nm.appendChild(el("small", "", source));
      var ch = el("span", "n ch", chars == null ? "—" : num(chars));
      ch.appendChild(el("small", "", row && row.budget ? (row.over ? "over " : "of ") + num(row.budget) + " B budget"
        : row && row.cap ? capLabel(row.cap) : "chars"));
      var tk = el("span", "n", est == null ? "—" : "≈ " + num(est)); tk.appendChild(el("small", "", "tokens"));
      wrap.appendChild(el("span", "sw")); wrap.appendChild(nm); wrap.appendChild(ch); wrap.appendChild(tk);
      if (row && row.switchable) {
        var sw = el("button", "pm-switch"); sw.type = "button"; sw.setAttribute("role", "switch");
        sw.dataset.toggle = id; sw.setAttribute("aria-checked", String(included(row)));
        sw.setAttribute("aria-label", "Include " + title);
        sw.addEventListener("click", function (e) {
          e.stopPropagation(); staged = staged || {}; staged[id] = !included(row); draw();
        });
        wrap.appendChild(sw);
      } else {
        wrap.appendChild(el("span", "pm-lock", row && row.locked ? "ALWAYS" : ""));
      }
      wrap.addEventListener("click", function () { select(id); });
      wrap.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(id); } });
      return wrap;
    }
    list.appendChild(el("div", "pm-group", "Stable prefix"));
    list.appendChild(item("tools", "Tool definitions", data.tools.count + " tools, sent with every call", data.tools.chars, data.tools.est_tokens, "", null));
    data.layers.forEach(function (r) {
      if (r.side === "dynamic" && !list.querySelector(".pm-group.d")) list.appendChild(el("div", "pm-group d", "Rebuilt every turn"));
      list.appendChild(item(r.id, r.title, r.source, r.chars, r.est_tokens, r.side === "dynamic" ? "dyn" : "", r));
    });
    card.appendChild(list);
    var cal = data.calibration;
    card.appendChild(el("p", "pm-note", "Token estimates: " + cal.basis + (cal.ratio ? " (ratio " + cal.ratio + ")." : ".")
      + " Switching a layer off removes its text from the prompt; it does not switch off any tool or harness gate."));
    return card;
  }

  function drawInspector() {
    var card = el("div", "pm-card pm-insp"); card.id = "pmInspector";
    var r = selected === "tools"
      ? { id: "tools", title: "Tool definitions", source: data.tools.count + " tools", side: "stable", chars: data.tools.chars, est_tokens: data.tools.est_tokens, sha12: null }
      : data.layers.filter(function (x) { return x.id === selected; })[0];
    if (!r) { card.appendChild(el("p", "pm-note", "Select a layer to read it.")); return card; }
    card.appendChild(el("div", "pm-eyebrow", r.side === "dynamic" ? "Rebuilt every turn" : "Stable prefix"));
    var h = el("h3", "", r.title); h.id = "pmInspTitle"; card.appendChild(h);
    card.appendChild(el("p", "pm-note", "Source: " + r.source));
    var facts = el("div", "pm-facts");
    [["Characters", num(r.chars)], ["Bytes", num(r.bytes)], ["Tokens", r.est_tokens == null ? "—" : "≈ " + num(r.est_tokens)],
     ["Hash", r.sha12 || "—"]].concat(r.budget ? [["Budget, bytes", num(r.budget) + (r.over ? " · over" : "")]] : [])
     .concat(r.cap ? [["Today's cap, chars", capOne(r.cap.today)], ["Yesterday's cap, chars", capOne(r.cap.yesterday)]] : []).forEach(function (f) {
      var d = el("div", r.over && f[0] === "Budget, bytes" ? "over" : ""); d.appendChild(el("b", "", f[1])); d.appendChild(el("small", "", f[0])); facts.appendChild(d);
    });
    card.appendChild(facts);
    if (r.over) card.appendChild(el("p", "pm-note pm-gap", "This layer is " + num(r.bytes - r.budget) + " bytes over its budget. It still rides whole; the mind is told in a Budget note at the end of the stable prefix. Budgets live in config/prompt_budget.json."));
    if (r.cap) card.appendChild(el("p", "pm-note pm-gap", "Cut, not told. This layer is rebuilt every turn and never cached, so the body cuts it: "
      + "the newest part of today rides, older entries are shortened, then dropped with a pointer to the file in memory/. "
      + "Yesterday rides as a digest under its own cap. The files on disk are never changed. Caps live in config/prompt_budget.json under \"caps\"."));
    var acts = el("div", "pm-actions"), copy = el("button", "pm-btn", "Copy"), dl = el("button", "pm-btn", "Download");
    acts.style.marginLeft = "0"; copy.type = dl.type = "button"; copy.id = "pmCopyLayer"; dl.id = "pmDownloadLayer";
    var pre = el("pre", "pm-text", r.chars === 0 ? "This layer has nothing to say right now." : r.chars == null ? "Not read while switched off." : "Reading…");
    pre.id = "pmText"; pre.tabIndex = 0;
    copy.addEventListener("click", function () { fetchText(r.id).then(function (t) { copyText(t, copy, "Copy"); }); });
    dl.addEventListener("click", function () {
      fetchText(r.id).then(function (t) {
        var a = el("a"); a.href = URL.createObjectURL(new Blob([t], { type: "text/plain" }));
        a.download = "aedelgard-prompt-" + r.id + (r.id === "tools" ? ".json" : ".txt");
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
      });
    });
    acts.appendChild(copy); acts.appendChild(dl);
    // A layer that is one Markdown file in config/ opens as that file, in the Markdown reader.
    var file = /^config\/([^\/\s*+]+\.md)$/.exec(r.source || "");
    if (file && window.AeMarkdown) {
      var op = el("button", "pm-btn", "Open file"); op.type = "button"; op.id = "pmOpenFile";
      op.addEventListener("click", function () {
        fetch("/api/mind/file?area=config&name=" + encodeURIComponent(file[1]), { cache: "no-store" })
          .then(function (res) { if (!res.ok) throw new Error(String(res.status)); return res.json(); })
          .then(function (d) { window.AeMarkdown.open({ text: d.content || "", name: file[1] }); })
          .catch(function () { op.textContent = "Could not open"; });
      });
      acts.appendChild(op);
    }
    card.appendChild(acts); card.appendChild(pre);
    if (r.chars) fetchText(r.id).then(function (t) { if (selected === r.id) pre.textContent = t; }, function () { pre.textContent = "Could not read this layer."; });
    return card;
  }

  function drawMeasured() {
    var card = el("div", "pm-card"), lc = data.last_call;
    card.appendChild(el("div", "pm-eyebrow", "The last call, counted by the provider"));
    if (!lc || !Object.keys(lc.usage || {}).length) {
      card.appendChild(el("p", "pm-note", "No traced call yet. These numbers appear after the first reply."));
      return card;
    }
    var u = lc.usage, mode = cacheMode(), m = el("div", "pm-meas"); m.id = "pmMeasured";
    [["Read from cache", u.cache_read, CACHE.read, "tokens"],
     ["Written to cache", u.cache_write, CACHE.write, mode === "implicit" ? "not billed" : "tokens"],
     ["Sent uncached", u.input_tokens, CACHE.input, "tokens"],
     ["Reply", u.output_tokens, CACHE.reply, "tokens"]].forEach(function (f) {
      var d = el("div"); d.style.setProperty("--c", f[2]);
      d.appendChild(el("b", "", num(f[1] || 0))); d.appendChild(el("small", "", f[0] + " · " + f[3])); m.appendChild(d);
    });
    card.appendChild(m);
    var series = mode === "implicit" ? [["Read from cache", CACHE.read], ["Sent uncached", CACHE.input]]
      : mode === "none" ? [["Sent uncached", CACHE.input]]
      : [["Read from cache", CACHE.read], ["Written to cache", CACHE.write], ["Sent uncached", CACHE.input]];
    var leg = el("div", "pm-legend"); leg.id = "pmHistLegend";
    series.forEach(function (s) {
      var w = el("span"), sw = el("i"); sw.style.setProperty("--c", s[1]);
      w.appendChild(sw); w.appendChild(document.createTextNode(s[0])); leg.appendChild(w);
    });
    card.appendChild(leg);
    var hist = el("div", "pm-hist"); hist.id = "pmHistory";
    var max = data.history.reduce(function (a, h) { return Math.max(a, h.read + h.write + h.input); }, 1);
    data.history.forEach(function (h) {
      var col = el("div"); col.title = (h.ts || "").replace("T", " ").slice(0, 19) + " UTC · read " + num(h.read) + " · written " + num(h.write) + " · uncached " + num(h.input);
      [[h.read, CACHE.read], [h.write, CACHE.write], [h.input, CACHE.input]].forEach(function (p) {
        var i = el("i"); i.style.height = (p[0] / max * 54) + "px"; i.style.background = p[1]; col.appendChild(i);
      });
      hist.appendChild(col);
    });
    card.appendChild(hist);
    card.appendChild(el("p", "pm-note", (lc.model || "") + " · " + (lc.ts || "").replace("T", " ").slice(0, 19) + " UTC · the last "
      + data.history.length + " calls, oldest on the left." + (mode === "implicit"
        ? " Green bars are cache reads served from the provider's implicit cache; coral bars are cold, uncached input. Implicit caching does not bill or report separate prefix writes."
        : mode === "none" ? " Caching is not active on this brain: every bar is uncached input, sent at the full rate."
        : " Green bars are cache reads, violet bars are prefix writes, coral bars are uncached input. A tall violet bar is a call that had to write the prefix again.")));
    return card;
  }

  /* The request inspector: arm it, and the body keeps exactly what it
     assembles for the next call. Only what was really captured is shown. */
  function drawCapture() {
    var card = el("div", "pm-card"); card.id = "pmCapture";
    card.appendChild(el("div", "pm-eyebrow", "Request inspector"));
    var row = el("div", "pm-row"), arm = el("button", "pm-btn", insp && insp.armed ? "Armed: waiting for the next call" : "Capture the next call");
    arm.type = "button"; arm.id = "pmArm"; arm.disabled = !!(insp && insp.armed);
    arm.addEventListener("click", function () {
      arm.disabled = true;
      fetch("/api/next-ui/inspector", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "arm", ttl_seconds: 300 }) })
        .then(function (r) { return r.json(); }).then(function (j) { insp = j; draw(); }).catch(function () { arm.disabled = false; });
    });
    row.appendChild(arm);
    row.appendChild(el("span", "pm-dim", "Keeps the system blocks of the next call exactly as assembled, secrets masked. Arming lasts 5 minutes."));
    card.appendChild(row);
    var cap = insp && insp.capture, blocks = cap && cap.assembly_trace && cap.assembly_trace.system_blocks;
    if (!blocks) { card.appendChild(el("p", "pm-note", "Nothing captured yet.")); return card; }
    var chars = blocks.reduce(function (a, b) { return a + String((b && b.text) || "").length; }, 0);
    var when = cap.captured_at ? new Date(cap.captured_at * 1000).toLocaleString() : "";
    var note = el("p", "pm-note", "Captured " + when + ": " + blocks.length + " system block" + (blocks.length > 1 ? "s" : "") + ", "
      + num(chars) + " characters, " + blocks.filter(function (b) { return b && b.cache_control; }).length + " marked for the cache.");
    note.id = "pmCaptureNote"; card.appendChild(note);
    var json = JSON.stringify(cap, null, 2), acts = el("div", "pm-actions"), copy = el("button", "pm-btn", "Copy capture"), dl = el("button", "pm-btn", "Download capture");
    acts.style.marginLeft = "0"; copy.type = dl.type = "button"; copy.id = "pmCopyCapture"; dl.id = "pmDownloadCapture";
    copy.addEventListener("click", function () { copyText(json, copy, "Copy capture"); });
    dl.addEventListener("click", function () {
      var a = el("a"); a.href = URL.createObjectURL(new Blob([json], { type: "application/json" }));
      a.download = "aedelgard-request-capture.json"; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
    });
    acts.appendChild(copy); acts.appendChild(dl); card.appendChild(acts);
    return card;
  }

  function drawPending() {
    var d = dirty();
    if (!d.length) return null;
    var bar = el("div", "pm-pending"), p = el("p"); bar.id = "pmPending";
    var rewrite = d.some(function (r) { return r.side === "stable"; });
    var qs = quicksetOf(included), newStable = sumTokens(function (r) { return r.side === "stable" && included(r); }) + (data.tools.est_tokens || 0);
    p.textContent = (qs ? "Quickset " + qs.toUpperCase() : "Custom mix") + ": " + d.length + " layer" + (d.length > 1 ? "s" : "") + " will change.";
    p.appendChild(el("small", "", rewrite
      ? "The stable prefix changes, so the next call writes about " + num(newStable) + " tokens to the cache instead of reading them."
      : "Only the part rebuilt every turn changes. The cached prefix is untouched."));
    if (d.some(function (r) { return r.id === "scars" && r.chars > 0 && !included(r); }))
      p.appendChild(el("small", "", "Scars will not be read. The harness gates behind them still apply."));
    var no = el("button", "pm-btn", "Discard"), yes = el("button", "pm-btn primary", "Apply");
    no.type = yes.type = "button"; no.id = "pmDiscard"; yes.id = "pmApply";
    no.addEventListener("click", function () { staged = null; draw(); });
    yes.addEventListener("click", function () {
      yes.disabled = true;
      var body = {}; data.layers.forEach(function (r) { if (r.switchable) body[r.id] = included(r); });
      fetch("/api/prompt/layers", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ included: body }) })
        .then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
        .then(function (j) { data = j; staged = null; texts = {}; draw(); })
        .catch(function () { yes.disabled = false; yes.textContent = "Could not apply. Try again"; });
    });
    bar.appendChild(p); bar.appendChild(no); bar.appendChild(yes);
    return bar;
  }

  function draw() {
    if (!root || !data) return;
    var keep = root.querySelector("#pmText"), scroll = keep ? keep.scrollTop : 0;
    root.textContent = "";
    root.classList.toggle("warm", !!(data.cache.warm && data.cache.prefix === "unchanged") && !dirty().length);
    root.appendChild(drawWhere());
    root.appendChild(drawHead());
    root.appendChild(drawStrata());
    var cols = el("div", "pm-cols"); cols.appendChild(drawList()); cols.appendChild(drawInspector());
    root.appendChild(cols);
    root.appendChild(drawMeasured());
    root.appendChild(drawCapture());
    var pending = drawPending(); if (pending) root.appendChild(pending);
    var pre = root.querySelector("#pmText"); if (pre) pre.scrollTop = scroll;
    tick();
  }

  function select(id) { selected = id; draw(); }

  function tick() {
    var out = root && root.querySelector("#pmWarm");
    if (!out || !data) return;
    var c = data.cache, mode = c.mode || "explicit";
    if (mode === "implicit") { out.textContent = "· implicit caching (provider-managed window)"; return; }
    if (mode === "none") { out.textContent = "· caching not active on this brain"; return; }
    if (c.warm_until == null) return;
    var left = Math.floor(c.warm_until - Date.now() / 1000), ttl = c.ttl_seconds >= 3600 ? "1 h" : "5 min";
    out.textContent = left > 0
      ? "· cache window open for " + Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0") + " (the provider's " + ttl + " rule)"
      : "· the provider's " + ttl + " cache window has passed";
  }

  /* ---- reading ---- */
  function fetchText(id) {
    if (texts[id] != null) return Promise.resolve(texts[id]);
    return fetch("/api/prompt/layer/" + encodeURIComponent(id)).then(function (r) {
      if (!r.ok) throw new Error(); return r.json();
    }).then(function (j) { texts[id] = j.text; return j.text; });
  }
  function copyText(text, btn, label) {
    var done = function (ok) { btn.textContent = ok ? "Copied" : "Copy failed"; setTimeout(function () { btn.textContent = label; }, 1400); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); });
    } else { done(false); }
  }
  function load() {
    return fetch("/api/prompt/anatomy").then(function (r) {
      if (!r.ok) throw new Error(String(r.status)); return r.json();
    }).then(function (j) { data = j; texts = {}; draw(); loadInspector(); loadWhere(); });
  }
  function loadInspector() {
    return fetch("/api/next-ui/inspector").then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { if (j && JSON.stringify(j) !== JSON.stringify(insp)) { insp = j; draw(); } }).catch(function () {});
  }

  function mount(target) {
    if (!document.getElementById("pmStyle")) {
      var st = el("style"); st.id = "pmStyle"; st.textContent = CSS; document.head.appendChild(st);
    }
    root = el("div", "pm"); root.id = "promptManager";
    root.appendChild(el("p", "pm-note", "Measuring the prompt…"));
    target.textContent = ""; target.appendChild(root);
    staged = null;
    load().catch(function () {
      if (root) root.textContent = "The body could not measure its prompt just now.";
    });
    clearInterval(timer);
    var n = 0;
    timer = setInterval(function () {
      if (!root || !root.isConnected) { clearInterval(timer); return; }
      tick();
      if (++n % 20 === 0 && !document.hidden && !dirty().length) load().catch(function () {});
      else if (insp && insp.armed && n % 3 === 0) loadInspector();
    }, 1000);
  }

  window.AePromptManager = { mount: mount };
})();
