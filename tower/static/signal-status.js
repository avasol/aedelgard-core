/* STATUS — how the Body is running, drawn in the shell (the cog > Status).
 *
 * Four vitals (awake, version, readiness, what waits on the person), the prompt
 * cache over the newest ledger calls, the updates this Body has applied, what
 * is happening now, and memory and vault. Read once when the door opens: GET
 * /api/vitals, /api/usage/recent, /api/usage, /api/approvals, /api/whatsnew/log,
 * /api/status/problems and one /api/pulse snapshot. After that the page
 * asks nothing: activity, readiness, vault and palace follow 'ae:pulse'
 * (signal-pulse.js). A value the Body did not report is shown as not reported.
 *
 * This is the only place release notes are read (docs/SPEC_quiet_window.md, as
 * amended 2026-11-27): the list is shown when the door is opened and nothing
 * announces it.
 *
 * A signal script: one IIFE, no dependencies, its own CSS on the livery tokens.
 * Everything the Body reports is written as text, never as markup.
 */
(function () {
  "use strict";

  var CSS = [
    ".st{display:flex;flex-direction:column;gap:16px;min-width:0;color:var(--ink);font-size:13px}",
    ".st-vitals{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}",
    ".st-k{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}",
    ".st-v{font-family:var(--mono,ui-monospace,monospace);font-size:20px;color:var(--ink-strong);margin:6px 0 2px;overflow-wrap:anywhere}",
    ".st-s{color:var(--muted);font-size:11.5px;line-height:1.45;overflow-wrap:anywhere}",
    ".st .ok{color:var(--ok)}.st .warn{color:var(--warn)}.st .bad{color:var(--bad)}",
    ".st-head{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}",
    ".st-head label{display:flex;align-items:center;gap:6px;color:var(--muted);font-size:11.5px}",
    ".st-head select{font:inherit;font-size:12px;color:var(--ink);background:var(--surface-3);border:1px solid var(--line);border-radius:6px;padding:3px 6px}",
    ".st-nums{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:12px 0}",
    ".st-nums .st-v{font-size:22px;margin:0}",
    ".st-chart{position:relative;height:120px;border-bottom:1px solid var(--line);background:linear-gradient(to bottom,var(--line) 1px,transparent 1px) 0 0/100% 50%}",
    ".st-bars{position:absolute;inset:0;display:flex;align-items:flex-end;gap:2px}",
    ".st-bar{flex:1 1 0;min-width:0;min-height:3px;border-radius:2px 2px 0 0;background:var(--ok)}",
    ".st-bar[data-kind=cold]{background:var(--warn)}",
    ".st-bar[data-kind=none]{background:rgba(var(--ink-rgb),.28)}",
    ".st-axis,.st-legend{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;color:var(--muted);font-size:11px;margin-top:6px}",
    ".st-legend{justify-content:flex-start}",
    ".st-legend i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;background:var(--ok)}",
    ".st-legend i.cold{background:var(--warn)}.st-legend i.none{background:rgba(var(--ink-rgb),.28)}",
    ".st-scroll{max-height:232px;overflow:auto;margin-top:12px;border:1px solid var(--line);border-radius:8px}",
    ".st-rows{width:100%;border-collapse:collapse;font-family:var(--mono,ui-monospace,monospace);font-size:11.5px}",
    ".st-rows th,.st-rows td{padding:5px 9px;text-align:right;white-space:nowrap;border-top:1px solid var(--line)}",
    ".st-rows th{position:sticky;top:0;background:var(--surface-2);color:var(--muted);font-weight:400;border-top:0}",
    ".st-rows th:nth-child(-n+3),.st-rows td:nth-child(-n+3){text-align:left}",
    ".st-two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;align-items:start}",
    ".st-stack{display:flex;flex-direction:column;gap:14px;min-width:0}",
    ".st-update{padding:9px 0;border-top:1px solid var(--line)}",
    ".st-update:first-of-type{border-top:0}",
    ".st-update summary,.st-update>.st-line{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}",
    ".st-update summary{cursor:pointer;list-style:none}",
    ".st-update summary::-webkit-details-marker{display:none}",
    ".st-ver{font-family:var(--mono,ui-monospace,monospace);color:var(--amber)}",
    ".st-nm{flex:1 1 12ch;min-width:0;color:var(--ink-strong);overflow-wrap:anywhere}",
    ".st-update:not(details) .st-nm{color:var(--muted)}",
    ".st-dt{color:var(--muted);font-size:11.5px;white-space:nowrap}",
    ".st-update ul{margin:8px 0 2px;padding-left:18px;color:var(--ink);line-height:1.5}",
    ".st-update li{margin:0 0 5px;overflow-wrap:anywhere}",
    ".st-problem{display:grid;grid-template-columns:auto auto minmax(0,1fr);gap:10px;padding:6px 0;border-top:1px solid var(--line);font-family:var(--mono,ui-monospace,monospace);font-size:11.5px;line-height:1.5}",
    ".st-problem:first-of-type{border-top:0}",
    ".st-problem span{color:var(--muted);white-space:nowrap}.st-problem div{color:var(--ink);overflow-wrap:anywhere}",
    ".st-kv{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-top:1px solid var(--line)}",
    ".st-kv:first-of-type{border-top:0}",
    ".st-kv span{color:var(--muted)}.st-kv b{font-weight:500;color:var(--ink-strong);text-align:right;overflow-wrap:anywhere}",
    ".ae-ver[role=button]{cursor:pointer}",
    "@media (max-width:760px){.st-vitals,.st-nums{grid-template-columns:repeat(2,minmax(0,1fr))}.st-two{grid-template-columns:minmax(0,1fr)}}"
  ].join("");

  var MISSING = "Not reported";

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function style() {
    if (document.getElementById("stStyle")) return;
    var st = document.createElement("style"); st.id = "stStyle"; st.textContent = CSS; document.head.appendChild(st);
  }
  // One read. A source that fails answers null, and its figures read "Not reported".
  function getJSON(url) {
    return fetch(url, { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .catch(function () { return null; });
  }
  function num(n) { return Number(n || 0).toLocaleString("en-US"); }
  function tokens(n) { n = Number(n || 0); return n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n); }
  function pct(part, whole) { return whole ? Math.round(100 * part / whole) + "%" : "0%"; }
  function two(n) { return (n < 10 ? "0" : "") + n; }
  function clock(d) { return two(d.getHours()) + ":" + two(d.getMinutes()); }
  function day(d) { return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" }); }
  function moment(seconds) { var d = new Date(seconds * 1000); return day(d) + " " + clock(d); }
  function span(seconds) {
    var m = Math.max(0, Math.floor(seconds / 60));
    return Math.floor(m / 1440) + "d " + Math.floor(m % 1440 / 60) + "h " + (m % 60) + "m";
  }
  function promptOf(c) { return (c.input || 0) + (c.cache_read || 0) + (c.cache_write || 0); }

  function mount(host) {
    style();
    var root = h("div", "st"); root.id = "aeStatus"; host.appendChild(root);
    var cell = {};                                   // every figure on the page, by name
    function put(key, text, tone) {
      var e = cell[key];
      if (!e) return;
      e.textContent = text == null || text === "" ? MISSING : text;
      e.classList.remove("ok", "warn", "bad");
      if (tone) e.classList.add(tone);
    }
    function figure(parent, cls, key) {
      var e = h("div", cls, "…"); e.setAttribute("data-st", key); cell[key] = e; parent.appendChild(e); return e;
    }

    var head = h("div"); root.appendChild(head);
    head.appendChild(h("h2", "mwc-title", "Status"));
    var lede = h("p", "mwc-note", "Reading the Body…"); head.appendChild(lede);

    // ── the vitals row ───────────────────────────────────────────────────────
    var vitals = h("div", "st-vitals"); root.appendChild(vitals);
    [["Awake", "awake", "awakeSub"], ["Version", "version", "versionSub"],
     ["Readiness", "ready", "readySub"], ["Waiting on you", "waiting", "waitingSub"]].forEach(function (v) {
      var box = h("div", "mwc-step"); vitals.appendChild(box);
      box.appendChild(h("div", "st-k", v[0]));
      figure(box, "st-v", v[1]); figure(box, "st-s", v[2]);
    });

    // ── the prompt cache over the newest calls ───────────────────────────────
    var cache = h("div", "mwc-card"); root.appendChild(cache);
    var cHead = h("div", "st-head"); cache.appendChild(cHead);
    var eyebrow = h("div", "mwc-eyebrow", "Prompt cache"); cHead.appendChild(eyebrow);
    var pick = h("label", "", "Channel "), select = h("select"); select.id = "stChannel";
    pick.appendChild(select); cHead.appendChild(pick);
    var modeLine = h("p", "mwc-note", "Cache mode: "); cache.appendChild(modeLine);
    var mode = h("span", "", "…"); mode.setAttribute("data-st", "mode"); cell.mode = mode; modeLine.appendChild(mode);
    var cBody = h("div"); cache.appendChild(cBody);

    function drawCache(calls) {
      cBody.textContent = "";
      eyebrow.textContent = "Prompt cache · last " + calls.length + (calls.length === 1 ? " call" : " calls");
      if (!calls.length) {
        var none = h("p", "mwc-note", "No calls recorded yet. The chart appears after the first reply.");
        none.setAttribute("data-st", "empty"); cBody.appendChild(none);
        return;
      }
      var hits = 0, cold = 0, read = 0, prompt = 0, largest = 0;
      calls.forEach(function (c) {
        var p = promptOf(c);
        if (c.cache_read > 0) hits++;
        if (c.cold) cold++;
        read += c.cache_read || 0; prompt += p; largest = Math.max(largest, p);
      });
      var nums = h("div", "st-nums"); cBody.appendChild(nums);
      [["hitCalls", pct(hits, calls.length), "of calls read from cache (" + hits + " of " + calls.length + ")", ""],
       ["hitTokens", pct(read, prompt), "of prompt tokens served from cache", ""],
       ["cold", String(cold), "cold starts: the prefix was written, not read", cold ? "warn" : ""],
       ["maxPrompt", tokens(largest), "largest prompt in this window", ""]].forEach(function (n) {
        var box = h("div"); nums.appendChild(box);
        var v = h("div", "st-v " + n[3], n[1]); v.setAttribute("data-st", n[0]); box.appendChild(v);
        box.appendChild(h("div", "st-s", n[2]));
      });
      // the chart: one bar per call, oldest on the left, as tall as the share of its prompt read from cache
      // (a cold start: the share it wrote instead)
      var chart = h("div", "st-chart"), bars = h("div", "st-bars"); chart.appendChild(bars); cBody.appendChild(chart);
      chart.setAttribute("role", "img");
      chart.setAttribute("aria-label", hits + " of " + calls.length + " calls read from cache; " + cold + " cold starts");
      calls.slice().reverse().forEach(function (c) {
        var p = promptOf(c), share = p ? (c.cache_read || 0) / p : 0, bar = h("div", "st-bar");
        bar.setAttribute("data-kind", c.cold ? "cold" : share > 0 ? "hit" : "none");
        bar.style.height = Math.round((c.cold && p ? (c.cache_write || 0) / p : share) * 100) + "%";
        bar.title = stamp(c.ts) + " · " + (c.channel || "no channel") + " · " + num(c.cache_read) + " of " + num(p) + " read from cache";
        bars.appendChild(bar);
      });
      var axis = h("div", "st-axis"); cBody.appendChild(axis);
      axis.appendChild(h("span", "", "oldest · " + stamp(calls[calls.length - 1].ts)));
      axis.appendChild(h("span", "", "newest · " + stamp(calls[0].ts)));
      var legend = h("div", "st-legend"); cBody.appendChild(legend);
      [["", "share of the prompt read from cache"], ["cold", "cold start: share of the prompt written instead"], ["none", "no cache read"]].forEach(function (l) {
        var item = h("span"); item.appendChild(h("i", l[0])); item.appendChild(document.createTextNode(l[1])); legend.appendChild(item);
      });
      var scroll = h("div", "st-scroll"), table = h("table", "st-rows"), thead = h("thead"), tbody = h("tbody"), hr = h("tr");
      ["Time", "Channel", "Model", "Prompt", "Cached", "Written", "Out"].forEach(function (t) { hr.appendChild(h("th", "", t)); });
      thead.appendChild(hr); table.appendChild(thead); table.appendChild(tbody); scroll.appendChild(table); cBody.appendChild(scroll);
      calls.forEach(function (c) {
        var tr = h("tr"); tbody.appendChild(tr);
        tr.appendChild(h("td", "", stamp(c.ts)));
        tr.appendChild(h("td", "", c.channel || "—"));
        tr.appendChild(h("td", "", c.model || "—"));
        tr.appendChild(h("td", "", num(promptOf(c))));
        tr.appendChild(h("td", c.cold ? "warn" : c.cache_read > 0 ? "ok" : "", num(c.cache_read) + (c.cold ? " · cold" : "")));
        tr.appendChild(h("td", "", num(c.cache_write)));
        tr.appendChild(h("td", "", num(c.output)));
      });
    }
    function stamp(ts) {
      var d = new Date(ts);
      return isFinite(d.getTime()) ? clock(d) + ":" + two(d.getSeconds()) : "—";
    }

    // ── updates, beside now and memory & vault ───────────────────────────────
    var twoCol = h("div", "st-two"); root.appendChild(twoCol);
    var updates = h("div", "mwc-card"), uBody = h("div"); twoCol.appendChild(updates);
    updates.appendChild(h("div", "mwc-eyebrow", "Updates")); updates.appendChild(uBody);
    var stack = h("div", "st-stack"); twoCol.appendChild(stack);

    function drawUpdates(list) {
      uBody.textContent = "";
      if (!list || !list.length) {
        var none = h("p", "mwc-note", list ? "No updates recorded yet. The list starts with the first update this Body applies from now on."
                                           : "The Body did not report its updates.");
        none.setAttribute("data-st", "noUpdates"); uBody.appendChild(none);
        return;
      }
      list.forEach(function (u, i) {
        var lines = u.lines || [], when = new Date(u.applied_at);
        var row = h(lines.length ? "details" : "div", "st-update"), line = h(lines.length ? "summary" : "div", "st-line");
        if (lines.length && !i) row.open = true;                       // the newest is open
        line.appendChild(h("span", "st-ver", u.version));
        line.appendChild(h("span", "st-nm", lines.length ? u.name || "" : "Notes did not ship with this version"));
        line.appendChild(h("span", "st-dt", isFinite(when.getTime()) ? "applied " + day(when) + " " + clock(when) : ""));
        row.appendChild(line);
        if (lines.length) {
          var ul = h("ul"); row.appendChild(ul);
          lines.forEach(function (text) { ul.appendChild(h("li", "", text)); });
        }
        uBody.appendChild(row);
      });
    }

    function panel(title, rows) {
      var c = h("div", "mwc-card"); stack.appendChild(c);
      c.appendChild(h("div", "mwc-eyebrow", title));
      rows.forEach(function (r) {
        var kv = h("div", "st-kv"); c.appendChild(kv);
        kv.appendChild(h("span", "", r[0]));
        var b = h("b", "", "…"); b.setAttribute("data-st", r[1]); cell[r[1]] = b; kv.appendChild(b);
      });
    }
    panel("Now", [["Brain", "brain"], ["Drone", "drone"], ["Heartbeat", "heartbeat"], ["Calls today", "calls"]]);
    panel("Memory & vault", [["Palace", "palace"], ["Write queue", "queue"], ["Vault", "vault"], ["Threads held", "threads"]]);

    function drawActivity(a) {
      if (!a) { put("brain"); put("drone"); put("heartbeat"); return; }
      put("brain", a.brain_busy ? "Working" : "Idle", a.brain_busy ? "" : "ok");
      put("drone", num(a.drone_running) + " running · " + num(a.drone_waiting) + " waiting");
      var hb = a.heartbeat || {};
      put("heartbeat", hb.enabled ? "every " + num(hb.interval) + " min" : "Off");
    }
    function drawReadiness(r) {
      if (!r) { put("ready"); put("readySub", "The Body did not report its readiness."); return; }
      var checks = r.checks || [], failed = checks.filter(function (c) { return !c.ok; });
      put("ready", r.ready ? "Ready" : "Not ready", r.ready ? "ok" : "bad");
      put("readySub", failed.length
        ? failed.map(function (c) { return c.name + ": " + (c.detail || "failed"); }).join(" · ")
        : checks.map(function (c) { return c.name; }).join(" · ") || "No checks reported.");
    }
    function drawPalace(p) {
      if (!p) { put("palace"); put("queue"); return; }
      put("palace", num(p.drawers) + " drawers · " + num(Math.round(p.palace_mb || 0)) + " MB");
      put("queue", num(p.queue_pending) + " pending", p.queue_warn ? "warn" : "ok");
    }
    function drawVault(s) {
      if (!s) { put("vault"); return; }
      if (!s.aedk_present) { put("vault", "No cloud vault: this Body runs on your own key"); return; }
      var last = s.last_push_at ? "Last backup " + moment(s.last_push_at) : "Never backed up";
      var text = last + (s.dirty ? " · changes not yet backed up" : " · up to date");
      put("vault", text + (s.continuous ? "" : " · automatic backup paused"), s.dirty || !s.continuous ? "warn" : "ok");
    }
    function drawPulse(state) {
      state = state || {};
      if ("activity" in state) drawActivity(state.activity);
      if ("readiness" in state) drawReadiness(state.readiness);
      if ("palace" in state) drawPalace(state.palace);
      if ("shadow" in state) drawVault(state.shadow);
    }

    // ── recent problems: quiet when there are none ───────────────────────────
    var trouble = h("div", "mwc-card"), tBody = h("div"); root.appendChild(trouble);
    trouble.appendChild(h("div", "mwc-eyebrow", "Recent problems")); trouble.appendChild(tBody);
    function drawProblems(list) {
      tBody.textContent = "";
      if (!list || !list.length) {
        var none = h("p", "mwc-note", list ? "No warnings or errors in the current log." : "The Body did not report its log.");
        none.setAttribute("data-st", "noProblems"); tBody.appendChild(none);
        return;
      }
      list.forEach(function (p) {
        var row = h("div", "st-problem"); row.setAttribute("data-level", p.level || "");
        row.appendChild(h("b", p.level === "WARNING" ? "warn" : "bad", p.level || ""));
        row.appendChild(h("span", "", p.when || ""));
        row.appendChild(h("div", "", p.text || ""));
        tBody.appendChild(row);
      });
      tBody.appendChild(h("p", "mwc-note", "Warnings and errors from the Body's log, newest first, with secrets redacted."));
    }

    var views = h("p", "mwc-note", "Developer view: "), delta = h("button", "tb-btn", "Delta inspector");
    delta.type = "button"; delta.setAttribute("data-st-open", "/delta");
    delta.addEventListener("click", function () { if (window.AeOpenPage) window.AeOpenPage("/delta"); });
    views.appendChild(delta); root.appendChild(views);

    // ── the one read ─────────────────────────────────────────────────────────
    var readAt = Date.now(), uptime = null;
    function tick() { if (uptime != null) put("awake", span(uptime + (Date.now() - readAt) / 1000)); }

    function onPulse(e) {
      if (!document.body.contains(root)) { stop(); return; }
      drawPulse(e.detail);
    }
    var timer = setInterval(function () { if (document.body.contains(root)) tick(); else stop(); }, 30000);
    function stop() { clearInterval(timer); window.removeEventListener("ae:pulse", onPulse); }
    window.addEventListener("ae:pulse", onPulse);

    Promise.all([getJSON("/api/vitals"), getJSON("/api/usage/recent?n=50"), getJSON("/api/usage"),
                 getJSON("/api/approvals"), getJSON("/api/pulse"), getJSON("/api/whatsnew/log"),
                 getJSON("/api/status/problems")]).then(function (got) {
      if (!document.body.contains(root)) return;
      var v = got[0], calls = (got[1] && got[1].calls) || [], usage = got[2] || {}, approvals = got[3], pulse = got[4] || {};
      readAt = Date.now();

      if (v) {
        uptime = Number(v.uptime_s || 0); tick();
        var again = v.restarts_7d == null ? "" : " · " + (v.restarts_7d === 1 ? "1 restart" : v.restarts_7d + " restarts") + " in the last 7 days";
        put("awakeSub", v.started_at ? "since " + moment(v.started_at) + again : "");
        put("version", v.mind);
        put("versionSub", [v.shell ? "shell " + v.shell : "", v.install ? v.install + " install" : ""].filter(Boolean).join(" · "));
        put("threads", v.threads == null ? "" : num(v.threads) + " · " + num(v.messages) + " messages");
      } else { ["awake", "awakeSub", "version", "versionSub", "threads"].forEach(function (k) { put(k); }); }

      if (approvals) {
        var waiting = (approvals.pending || []).length;
        put("waiting", String(waiting), waiting ? "warn" : "");
        put("waitingSub", waiting ? (waiting === 1 ? "1 approval is" : waiting + " approvals are") + " pending in the conversation" : "No approvals pending");
      } else { put("waiting"); put("waitingSub", "The Body did not answer."); }

      put("mode", (usage.cache && (usage.cache.label || usage.cache.mode)) || "");
      var rates = usage.lifetime && usage.lifetime.rates;
      put("calls", rates ? num(rates.rpd_today) + " · peak " + num(rates.peak_rpm_today) + " a minute" : "");

      var channels = [];
      calls.forEach(function (c) { if (c.channel && channels.indexOf(c.channel) < 0) channels.push(c.channel); });
      [["", "All channels"]].concat(channels.map(function (c) { return [c, c]; })).forEach(function (o) {
        var opt = h("option", "", o[1]); opt.value = o[0]; select.appendChild(opt);
      });
      select.addEventListener("change", function () {
        drawCache(select.value ? calls.filter(function (c) { return c.channel === select.value; }) : calls);
      });
      drawCache(calls);
      drawUpdates(got[5] && got[5].updates);
      drawProblems(got[6] && got[6].problems);

      drawPulse({ activity: pulse.activity, readiness: pulse.readiness, palace: pulse.palace, shadow: pulse.shadow });
      lede.textContent = "Read from this Body at " + clock(new Date(readAt)) +
        ". Activity, readiness, memory and vault follow the Body as it changes; open the door again to re-read the rest.";
      root.setAttribute("data-read", "1");
    });
  }

  // ── the ways in: the cog's menu, and the version label in the sidebar ──────
  function openStatus() {
    var door = document.querySelector('#mayaSidebar [data-door="status"]');
    if (door) door.click();
  }
  function ways() {
    if (!document.querySelector('#mayaSidebar [data-door="status"]')) return;
    style();
    var menu = document.getElementById("aeMenu");
    if (menu && !document.getElementById("aeOpenStatus")) {
      var item = h("div", "ae-item"), text = h("div", "ae-it");
      item.id = "aeOpenStatus"; item.setAttribute("role", "menuitem");
      item.appendChild(h("div", "ae-ico", "⌖"));
      text.appendChild(h("b", "", "Status")); text.appendChild(h("span", "", "uptime, version, prompt cache, updates, problems, memory and vault"));
      item.appendChild(text);
      item.addEventListener("click", function () { menu.classList.remove("show"); openStatus(); });
      menu.insertBefore(item, document.getElementById("aeOpenSettings") || menu.querySelector(".ae-mrunes"));
    }
    var ver = document.querySelector("#mayaSidebar .ae-ver");
    if (ver && ver.getAttribute("role") !== "button") {
      ver.setAttribute("role", "button"); ver.setAttribute("tabindex", "0"); ver.setAttribute("aria-label", "Open Status");
      ver.addEventListener("click", openStatus);
      ver.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openStatus(); } });
    }
  }

  window.AeStatusMount = mount;
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ways);
  else ways();
})();
