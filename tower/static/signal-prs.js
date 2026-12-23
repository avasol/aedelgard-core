/**
 * THE WATCHED PULL REQUESTS: a strip over the conversation, and their lives.
 *
 * While the mind watches pull requests on GitHub or Azure DevOps, a strip sits on top of the
 * conversation column and stays there while tool calls scroll beneath it. It
 * names each pull request and how it stands. When GitHub reports something new,
 * the strip says so for a few seconds. Opened, it lies over the tool calls: one
 * lifeline per pull request, drawn to time, with a mark for everything GitHub
 * reported (opened, pushed, checks, reviews, comments, merged), and the same
 * entries as a list with links to GitHub.
 *
 * This is the harness speaking, not the mind: no model is asked, nothing here
 * enters the prompt, and every word comes from harness/pr_life.py, which writes
 * down only what GitHub (or Azure DevOps, through harness/azure_life.py) said
 * and seals each entry to the one before it. A seal
 * that does not hold is said out loud.
 *
 * It opens no stream and polls nothing: it reads 'prs' from the page's one
 * pulse ('ae:pulse', signal-pulse.js). With nothing watched, it is not there.
 */
(function () {
  "use strict";
  var col = document.querySelector(".chatcol");
  if (!col || document.getElementById("aePrs")) return;

  var NEWS_MS = 12000;      // how long the strip says what just happened
  var GAP_PX = 19;          // least distance between two marks

  var CSS = [
    "#aePrs{position:relative;z-index:30;flex:none;font:500 12.5px/1.4 var(--sans);color:var(--ink-dim);--pr-ok:var(--ok,#7fc98a);--pr-bad:var(--bad,#e0686a);--pr-run:var(--amber)}",
    "body.ae-prs-on .panel-toggle{top:48px}",           // the Helm's button stands clear of the strip
    "#aePrs[data-open]{z-index:75}",                    // over the tool calls' own bubbles
    "#aePrs[hidden],#aePrs [hidden]{display:none!important}",
    "#aePrs button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;text-align:left}",
    "#aePrs :focus-visible{outline:2px solid var(--amber);outline-offset:2px;border-radius:3px}",
    ".pr-strip{display:flex;align-items:center;gap:14px;height:38px;padding:0 20px;background:var(--surface-1);border-bottom:1px solid var(--line);overflow:hidden}",
    ".pr-label{flex:none;color:var(--muted)}",
    ".pr-segs{flex:1;min-width:0;display:flex;gap:20px;overflow-x:auto;scrollbar-width:none}",
    ".pr-segs::-webkit-scrollbar{display:none}",
    "#aePrs .pr-seg{flex:none;display:flex;align-items:center;gap:7px;height:37px;white-space:nowrap}",
    ".pr-seg b{font-weight:600;color:var(--ink-strong)}",
    "#aePrs .pr-seg:hover b{text-decoration:underline;text-underline-offset:3px}",
    ".pr-sign{flex:none;width:12px;height:12px;color:var(--muted)}",
    "[data-tone=ok]>.pr-sign,[data-tone=ok] .pr-say{color:var(--pr-ok)}[data-tone=bad]>.pr-sign,[data-tone=bad] .pr-say{color:var(--pr-bad)}[data-tone=run]>.pr-sign,[data-tone=run] .pr-say{color:var(--pr-run)}",
    ".pr-news{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink-strong);animation:prIn .28s ease-out}",
    "#aePrs .pr-open{flex:none;display:flex;align-items:center;gap:8px;height:37px;color:var(--muted)}",
    "#aePrs .pr-open:hover{color:var(--ink-strong)}",
    ".pr-open svg{width:12px;height:12px;transition:transform .18s ease}[data-open] .pr-open svg{transform:rotate(180deg)}",
    ".pr-ago{font-variant-numeric:tabular-nums}",
    ".pr-panel{position:absolute;top:100%;left:0;right:0;max-height:min(64vh,640px);overflow-y:auto;background:var(--surface-2);border-bottom:1px solid var(--line);box-shadow:0 28px 50px -18px rgba(0,0,0,.65);padding:4px 20px 12px;scrollbar-width:thin}",
    ".pr-row{padding:14px 0 12px;border-bottom:1px solid var(--line)}.pr-row:last-of-type{border-bottom:0}",
    ".pr-top{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}",
    ".pr-title{color:var(--ink-strong);font-size:14px;font-weight:600;text-decoration:none;overflow-wrap:anywhere}.pr-title:hover{text-decoration:underline;text-underline-offset:3px}",
    ".pr-id{color:var(--muted)}.pr-top .pr-say{margin-left:auto}",
    ".pr-line{position:relative;height:16px;margin:13px 8px 3px}",
    ".pr-span{position:absolute;top:7px;height:2px;background:rgba(var(--ink-rgb),.22)}",
    ".pr-span[data-tone=ok]{background:var(--pr-ok)}.pr-span[data-tone=bad]{background:var(--pr-bad)}",
    ".pr-span[data-tone=run]{background:repeating-linear-gradient(90deg,var(--pr-run) 0 5px,transparent 5px 9px)}",
    "#aePrs .pr-mark{position:absolute;top:0;width:16px;height:16px;margin-left:-8px;color:var(--ink-dim)}",
    ".pr-mark svg{display:block;width:16px;height:16px;background:var(--surface-2);border-radius:50%}",
    ".pr-mark[data-tone=ok]{color:var(--pr-ok)!important}.pr-mark[data-tone=bad]{color:var(--pr-bad)!important}.pr-mark[data-tone=run]{color:var(--pr-run)!important}",
    ".pr-mark:hover svg,.pr-mark[data-on] svg{transform:scale(1.35)}",
    ".pr-ends{display:flex;justify-content:space-between;color:var(--muted);font-size:11.5px;font-variant-numeric:tabular-nums}",
    "#aePrs .pr-more{color:var(--ink-dim);margin-top:7px;text-decoration:underline;text-decoration-color:var(--line);text-underline-offset:3px}#aePrs .pr-more:hover{color:var(--ink-strong)}",
    ".pr-list{list-style:none;margin:8px 0 0;padding:0}",
    ".pr-list li{display:grid;grid-template-columns:112px 16px minmax(0,1fr);gap:8px;align-items:center;padding:3px 0}",
    ".pr-list li[data-on]{background:rgba(var(--amber-rgb),.12)}",
    ".pr-list time{color:var(--muted);font-variant-numeric:tabular-nums}",
    ".pr-list svg{width:14px;height:14px}.pr-list a{color:var(--ink);text-decoration:none;overflow-wrap:anywhere}.pr-list a:hover{text-decoration:underline}",
    ".pr-list [data-tone=ok] svg{color:var(--pr-ok)}.pr-list [data-tone=bad] svg{color:var(--pr-bad)}.pr-list [data-tone=run] svg{color:var(--pr-run)}",
    ".pr-warn{margin-top:7px;color:var(--pr-bad)}",
    ".pr-foot{margin:10px 0 0;color:var(--muted);font-size:12px}",
    "@keyframes prIn{from{opacity:0;transform:translateY(-5px)}}",
    "@media (max-width:860px){.pr-label,.pr-ago{display:none}.pr-strip,.pr-panel{padding-left:12px;padding-right:12px}.pr-top .pr-say{margin-left:0;width:100%}.pr-list li{grid-template-columns:84px 16px minmax(0,1fr)}}",
    "@media (prefers-reduced-motion:reduce){.pr-news{animation:none}.pr-open svg{transition:none}}"
  ].join("");

  // what each kind of entry says, its tone, and its mark (shape as well as colour)
  var RING = '<circle cx="8" cy="8" r="4"/>', DISC = '<circle cx="8" cy="8" r="4.5" fill="currentColor"/>';
  var KIND = {
    "opened": ["opened", "", RING], "reopened": ["reopened", "", RING],
    "pushed": ["pushed", "", '<path d="M8 3.5v9"/>'],
    "draft": ["turned back into a draft", "", RING], "ready": ["marked ready for review", "", RING],
    "checks running": ["checks started", "run", '<circle cx="8" cy="8" r="4" stroke-dasharray="3 2.3"/>'],
    "check failed": ["check failed", "bad", '<path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/>'],
    "checks passed": ["passed", "ok", '<path d="M3.5 8.5l3 3 6-7"/>'],
    "approved": ["approved", "ok", DISC],
    "changes requested": ["asked for changes", "bad", '<path d="M8 3.5l5 9H3z"/>'],
    "reviewed": ["reviewed", "", '<path d="M3.5 4.5h9v6h-5l-2.5 2v-2H3.5z"/>'],
    "commented": ["commented", "", '<path d="M3.5 4.5h9v6h-5l-2.5 2v-2H3.5z"/>'],
    "merged": ["merged", "ok", '<path d="M8 2.5L13.5 8 8 13.5 2.5 8z" fill="currentColor"/>'],
    "closed": ["closed without merging", "", '<path d="M4 4h8v8H4z"/>']
  };
  var CHECKS = { "pushed": "", "checks running": "run", "check failed": "bad", "checks passed": "ok" };  // these colour the line

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function icon(paths, cls) {                         // paths: only the constants above
    var t = document.createElement("template");
    t.innerHTML = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + paths + "</svg>";
    if (cls) t.content.firstChild.setAttribute("class", cls);
    return t.content.firstChild;
  }
  function link(url, cls, text) {                     // GitHub's own https links only
    var ok = /^https:\/\//.test(url || ""), a = el(ok ? "a" : "span", cls, text);
    if (ok) { a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer"; }
    return a;
  }
  var HOST = { github: "GitHub", azure: "Azure DevOps" };
  function host(pr) { return HOST[pr.source] || "GitHub"; }
  function hosts() {                                  // "GitHub", "Azure DevOps", or both, in the order shown
    var seen = [];
    prs.forEach(function (p) { if (seen.indexOf(host(p)) === -1) seen.push(host(p)); });
    return seen.length ? seen.join(" and ") : "GitHub";
  }
  function kind(e) { return KIND[e.kind] || [e.kind, "", RING]; }
  function name(pr) { return pr.key.split("/").pop().replace("#", " #"); }
  function when(ms) {
    var d = new Date(ms), t = ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2);
    return d.toDateString() === new Date().toDateString() ? t : d.toLocaleDateString("en-GB", { day: "numeric", month: "short" }) + " " + t;
  }
  function ago(iso) {
    var s = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000));
    return s < 60 ? s + " s ago" : s < 3600 ? Math.floor(s / 60) + " min ago" : "at " + when(Date.parse(iso));
  }
  function fact(e) {                                  // one entry in words
    var say = kind(e)[0];
    if (e.kind === "check failed") return e.text + " failed";
    if (e.kind === "checks passed") return e.text + " passed";
    if (e.kind === "pushed") return "new commit " + e.text;
    if (e.by && e.by !== "?") say = /^(opened|merged)$/.test(e.kind) ? say + " by " + e.by : e.by + " " + say;
    return say + (e.kind === "commented" && e.text ? " on " + e.text : "");
  }
  function reviews(pr) {                              // each reviewer's latest word counts
    var by = {}, all;
    pr.entries.forEach(function (e) { if (e.kind === "approved" || e.kind === "changes requested") by[e.by] = e.kind; });
    all = Object.keys(by).map(function (k) { return by[k]; });
    return all.indexOf("changes requested") !== -1 ? "changes requested" : all.length ? "approved" : "";
  }
  function stand(pr) {                                // [tone, words, mark]: how it stands now
    var c = pr.checks || {}, n = (c.passed || 0) + (c.failed || 0) + (c.running || 0);
    if (!pr.state) return ["", "waiting for " + host(pr), RING];
    if (pr.state === "merged") return ["ok", "merged " + when(Date.parse(pr.ended)), KIND.merged[2]];
    if (pr.state === "closed") return ["", "closed " + when(Date.parse(pr.ended)), KIND.closed[2]];
    var draft = pr.state === "draft" ? "draft, " : "", word = reviews(pr), rest = word ? ", " + word : "";
    if (c.failed) return ["bad", draft + c.failed + " of " + n + " checks failed" + (c.running ? ", " + c.running + " running" : "") + rest, KIND["check failed"][2]];
    if (c.running) return ["run", draft + c.passed + " of " + n + " checks passed" + rest, KIND["checks running"][2]];
    if (n) return [word === "changes requested" ? "" : "ok", draft + (n === 1 ? "its check passed" : "all " + n + " checks passed") + rest, KIND["checks passed"][2]];
    return ["", draft + "no checks" + rest, RING];
  }

  var style = el("style"); style.textContent = CSS; document.head.appendChild(style);
  var box = el("section"); box.id = "aePrs"; box.hidden = true; box.setAttribute("aria-label", "Watched pull requests, as GitHub or Azure DevOps reports them");
  var strip = el("div", "pr-strip"), segs = el("div", "pr-segs"), news = el("div", "pr-news"), open = el("button", "pr-open");
  var agoText = el("span", "pr-ago"), panel = el("div", "pr-panel");
  news.setAttribute("role", "status"); news.hidden = true; panel.hidden = true; panel.id = "aePrsPanel";
  open.type = "button"; open.setAttribute("aria-label", "Pull request history"); open.setAttribute("aria-expanded", "false"); open.setAttribute("aria-controls", panel.id);
  open.appendChild(agoText); open.appendChild(icon('<path d="M3 6l5 5 5-5"/>'));
  var label = el("span", "pr-label", "From GitHub");
  strip.appendChild(label); strip.appendChild(segs); strip.appendChild(news); strip.appendChild(open);
  box.appendChild(strip); box.appendChild(panel);
  col.insertBefore(box, col.firstChild);

  var prs = [], drawn = "", known = null, listed = {}, newsTimer = null;

  function show(on) {
    panel.hidden = !on;
    open.setAttribute("aria-expanded", on ? "true" : "false");
    if (on) { box.setAttribute("data-open", ""); drawPanel(); } else box.removeAttribute("data-open");
  }
  open.addEventListener("click", function () { show(panel.hidden); });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !panel.hidden && box.contains(document.activeElement)) { show(false); open.focus(); }
  });
  document.addEventListener("pointerdown", function (e) { if (!panel.hidden && !box.contains(e.target)) show(false); });

  function drawStrip() {
    segs.textContent = "";
    prs.forEach(function (pr) {
      var s = stand(pr), b = el("button", "pr-seg");
      b.type = "button"; b.dataset.tone = s[0]; b.dataset.source = pr.source || "github";
      b.title = (pr.title || pr.key) + " (" + host(pr) + ")";
      b.appendChild(icon(s[2], "pr-sign")); b.appendChild(el("b", null, name(pr))); b.appendChild(el("span", "pr-say", s[1]));
      b.addEventListener("click", function () {
        listed[pr.key] = true; show(true);
        var row = panel.querySelector('[data-pr="' + pr.key + '"]');
        if (row) row.scrollIntoView({ block: "nearest" });
      });
      segs.appendChild(b);
    });
  }
  

  // ── the lifeline: time runs left to right, from opened to now (or its end) ──
  function times(pr) {                                // an entry without GitHub's time sits before what followed it
    var out = [], next = pr.ended ? Date.parse(pr.ended) : Date.now(), i, e;
    for (i = pr.entries.length - 1; i >= 0; i--) {
      e = pr.entries[i];
      out[i] = e.at ? Date.parse(e.at) : Math.min(Date.parse(e.seen), next);
      next = out[i];
    }
    return out;
  }
  function lifeline(pr, at, light) {
    var line = el("div", "pr-line"), n = pr.entries.length, i, j, tone = "";
    var order = at.map(function (_, k) { return k; }).sort(function (a, b) { return at[a] - at[b] || a - b; });
    var t0 = at[order[0]], t1 = Math.max(pr.ended ? Date.parse(pr.ended) : Date.now(), at[order[n - 1]]);
    var gap = Math.min(GAP_PX / Math.max(1, panel.clientWidth - 56) * 100, 100 / Math.max(1, n - 1)), x = [];
    for (j = 0; j < n; j++) x[j] = Math.max(j ? x[j - 1] + gap : 0, t1 > t0 ? (at[order[j]] - t0) / (t1 - t0) * 100 : 0);
    for (j = n - 1, i = 100; j >= 0; j--, i -= gap) x[j] = Math.min(x[j], i);       // pushed off the end: back in
    order.forEach(function (k, j) {
      var e = pr.entries[k], to = j + 1 < n ? x[j + 1] : (pr.ended ? x[j] : 100), span = el("i", "pr-span"), m = el("button", "pr-mark");
      if (e.kind in CHECKS && !(tone === "bad" && e.kind === "checks running")) tone = CHECKS[e.kind];
      span.dataset.tone = tone; span.style.left = x[j] + "%"; span.style.width = Math.max(0, to - x[j]) + "%";
      line.appendChild(span);
      m.type = "button"; m.dataset.tone = kind(e)[1]; m.style.left = x[j] + "%";
      m.title = when(at[k]) + "  " + fact(e); m.setAttribute("aria-label", m.title);
      m.appendChild(icon(kind(e)[2]));
      m.addEventListener("click", function () { light(e.id); });
      line.appendChild(m);
    });
    return { node: line, from: t0, to: t1 };
  }

  function drawPanel() {
    var top = panel.scrollTop;
    panel.textContent = "";
    prs.forEach(function (pr) {
      var row = el("div", "pr-row"), head = el("div", "pr-top"), s = stand(pr), at = times(pr);
      row.dataset.pr = pr.key; row.dataset.source = pr.source || "github"; head.dataset.tone = s[0];
      head.appendChild(link(pr.url, "pr-title", pr.title || name(pr)));
      if (pr.title) head.appendChild(el("span", "pr-id", name(pr) + (pr.author ? " by " + pr.author : "") + (pr.source === "azure" ? " · Azure DevOps" : "")));
      head.appendChild(el("span", "pr-say", s[1]));
      row.appendChild(head);
      if (pr.entries.length) {
        var list = el("ol", "pr-list"), more = el("button", "pr-more"), life = lifeline(pr, at, light), ends = el("div", "pr-ends");
        row.appendChild(life.node);
        ends.appendChild(el("span", null, (pr.total > pr.entries.length ? "since " : "") + when(life.from)));
        ends.appendChild(el("span", null, pr.ended ? when(life.to) : "now")); row.appendChild(ends);
        pr.entries.forEach(function (e, i) {
          var li = el("li"); li.dataset.tone = kind(e)[1]; li.dataset.id = e.id;
          li.appendChild(el("time", null, (e.at ? "" : "seen ") + when(e.at ? at[i] : Date.parse(e.seen))));
          li.appendChild(icon(kind(e)[2])); li.appendChild(link(e.url, null, fact(e)));
          list.insertBefore(li, list.firstChild);     // newest first
        });
        if (pr.total > pr.entries.length) list.appendChild(el("li", null, "")).appendChild(el("span", null, "The earlier " + (pr.total - pr.entries.length) + " are kept in the record."));
        more.type = "button";
        var fold = function (on) {
          listed[pr.key] = on; list.hidden = !on; more.setAttribute("aria-expanded", on ? "true" : "false");
          more.textContent = on ? "Hide the entries" : "Show " + (pr.total === 1 ? "the entry" : "all " + pr.entries.length + " entries");
        };
        more.addEventListener("click", function () { fold(list.hidden); });
        fold(!!listed[pr.key]);
        row.appendChild(more); row.appendChild(list);
      }
      function light(id) {
        fold(true);
        [].forEach.call(list.children, function (li) {
          if (li.dataset.id === id) { li.setAttribute("data-on", ""); li.scrollIntoView({ block: "nearest" }); } else li.removeAttribute("data-on");
        });
      }
      if (pr.broken) row.appendChild(el("div", "pr-warn", "Entry " + pr.broken + " of this record was changed after it was written. Go by " + host(pr) + "'s page, not this one."));
      if (pr.error) row.appendChild(el("div", "pr-warn", pr.error + ". This is how it stood at " + when(Date.parse(pr.checked)) + "."));
      panel.appendChild(row);
    });
    var broken = prs.some(function (p) { return p.broken; });
    panel.appendChild(el("p", "pr-foot", "Written by the harness from " + hosts().split(" and ").join("'s and ") + "'s reports. No model is asked." + (broken ? "" : " Every seal holds.")));
    panel.scrollTop = top;
  }

  // ── listening ─────────────────────────────────────────────────────────────
  function tellNews(list) {                           // [{pr, e}], what arrived since the last pulse
    var last = list[list.length - 1];
    news.textContent = name(last.pr) + ": " + fact(last.e) + (list.length > 1 ? " (and " + (list.length - 1) + " more)" : "");
    segs.hidden = true; news.hidden = false;
    clearTimeout(newsTimer);
    newsTimer = setTimeout(function () { news.hidden = true; segs.hidden = false; }, NEWS_MS);
  }
  function tick() {
    var newest = prs.reduce(function (m, p) { return p.checked > m ? p.checked : m; }, "");
    var lost = window.AE_PULSE_LIVE === false;
    var say = lost ? "live feed lost" : newest ? "heard " + ago(newest) : "";
    if (agoText.textContent !== say) agoText.textContent = say;
  }
  function hear(board) {
    prs = (board && board.prs) || [];
    box.hidden = !prs.length;
    document.body.classList.toggle("ae-prs-on", !box.hidden);
    if (!prs.length) { show(false); known = known || {}; return; }
    var seen = {}, fresh = [];
    prs.forEach(function (pr) {
      pr.entries.forEach(function (e) {
        var id = pr.key + " " + e.id; seen[id] = true;
        if (known && known[pr.key] && !known[id]) fresh.push({ pr: pr, e: e });
      });
      if (pr.state) seen[pr.key] = true;              // its first appearance is not news, what follows is
    });
    known = seen;
    var now = JSON.stringify(prs.map(function (p) { var c = {}; for (var k in p) if (k !== "checked") c[k] = p[k]; return c; }));
    label.textContent = "From " + hosts();
    if (now !== drawn) { drawn = now; drawStrip(); if (!panel.hidden) drawPanel(); }
    if (fresh.length) tellNews(fresh);
    tick();
  }
  var last;
  window.addEventListener("ae:pulse", function (e) {
    var d = e && e.detail;
    if (!d || !d.prs || d.prs === last) return;
    last = d.prs;
    try { hear(last); } catch (err) {}
  });
  setInterval(function () { if (!document.hidden && prs.length) tick(); }, 1000);
})();
