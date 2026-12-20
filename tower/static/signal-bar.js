/**
 * THE SIGNAL BAR — the top bar says what is going on, not what can be set.
 *
 * One row: Mind / Memory / Knowledge on the left, the cog on the far right,
 * and between them a strip of signals. A signal is quiet while all is well (an
 * icon, a name) and speaks only when something changed: whose move it is, a
 * stalled drone, a memory write queue, an unsealed vault.
 *
 * It adds almost no polling of its own. The page already knows these things:
 * this file WATCHES the elements the existing code keeps current (the status
 * line, the context rail, the shadow dot) and re-states them as chips. The
 * requests it makes itself are slow and few: /api/palace-stats, and the
 * /api/usage read that fills the brain menu's limits gauge.
 *
 * Harness settings (thinking level, livery) move into the cog.
 *
 * THE ENGINE BLOCK. Which brain and which drone carry the mind changes a few
 * times a day: that is the engine, not the news. On a wide screen the two
 * pickers stand at the foot of the sidebar (their menus open upward), with the
 * versions and the runes beneath. On a narrow screen the sidebar is a drawer,
 * so they return to the bar, where they can be seen and switched.
 */
(function () {
  "use strict";
  var top = document.getElementById("brainTop");
  if (!top || document.getElementById("sigLead")) return;

  var $ = function (id) { return document.getElementById(id); };
  var ICON = {
    you: '<path d="M12 4v9M12 17.5v.5"/><circle cx="12" cy="12" r="9"/>',
    mind: '<path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/>',
    idle: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 9.5"/>',
    watch: '<path d="M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12s-3.5 6.5-9.5 6.5S2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.6"/>',
    off: '<path d="M4 4l16 16"/><path d="M8.5 16.5a5 5 0 0 1 7 0M5 13a10 10 0 0 1 3-2M16 11a10 10 0 0 1 3 2M12 20h.01"/>',
    drone: '<rect x="5" y="8" width="14" height="10" rx="2"/><path d="M12 8V4.5M9 13h.01M15 13h.01M2.5 12v3M21.5 12v3"/>',
    heading: '<circle cx="12" cy="12" r="9"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>',
    memory: '<ellipse cx="12" cy="6.5" rx="7" ry="2.5"/><path d="M5 6.5v11c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-11M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5"/>',
    vault: '<rect x="5" y="10.5" width="14" height="9.5" rx="1.8"/><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>',
    vaultOpen: '<rect x="5" y="10.5" width="14" height="9.5" rx="1.8"/><path d="M8.5 10.5V8a3.5 3.5 0 0 1 6.6-1.6"/>',
  };
  function ico(name) {
    return '<svg class="ae-ico" viewBox="0 0 24 24" aria-hidden="true">' + ICON[name] + "</svg>";
  }
  function chip(id, iconName, label) {
    var b = document.createElement("button");
    b.type = "button"; b.id = id; b.className = "sig-chip";
    b.innerHTML = ico(iconName) + '<span class="sig-text"></span>';
    b.setAttribute("aria-label", label);
    return b;
  }
  function paint(el, state, iconName, text, title) {
    if (el.dataset.state === state && el.dataset.text === text) { el.title = title || ""; return; }
    el.dataset.state = state; el.dataset.text = text;
    el.querySelector("svg").innerHTML = ICON[iconName];
    el.querySelector(".sig-text").textContent = text;
    el.title = title || "";
    el.setAttribute("aria-label", (title || text || el.getAttribute("aria-label")));
  }
  function watch(node, fn, opts) {
    if (!node) return;
    new MutationObserver(fn).observe(node, opts || { childList: true, characterData: true, subtree: true, attributes: true });
    fn();
  }

  // ── the lead chip: whose move it is ───────────────────────────────────────
  var lead = chip("sigLead", "idle", "State");
  lead.setAttribute("aria-live", "polite");
  top.insertBefore(lead, top.firstChild);
  // Which foreground channel is holding the brain right now, if any. The page
  // and the earlier signal scripts poll /api/activity when the pulse stream is
  // down, so this one does too — but it reads only the channel list, and it
  // says nothing when the list is empty: a plain "Mind working" is enough.
  var activeChannels = [];
  function setActiveChannels(list) {
    var clean = [], i, v;
    if (list && typeof list === "object" && typeof list.length === "number") {
      for (i = 0; i < list.length; i++) {
        v = list[i];
        if (typeof v !== "string") continue;
        v = v.trim();
        if (v) clean.push(v);
      }
    }
    if (clean.join("\u0000") === activeChannels.join("\u0000")) return false;
    activeChannels = clean;
    return true;
  }
  function paintLead() {
    var whose = ($("slWhose") || {}).textContent || "";
    var offline = ($("slDot") || { classList: { contains: function () { return false; } } }).classList.contains("offline");
    var ready = $("slReady"), notReady = !!(ready && ready.classList.contains("not-ready"));
    var detail = ready ? ready.textContent : "";
    if (offline) return paint(lead, "offline", "off", "Body unreachable", "The page cannot reach the body.");
    if (/^Your move/.test(whose)) return paint(lead, "you", "you", whose, "Waiting on you. Click for the status report.");
    if (/^My move/.test(whose)) {
      if (activeChannels.length > 0) {
        var names = activeChannels.join(", ");
        return paint(lead, "mind", "mind", "Mind working \u00b7 " + names, "Active on: " + names + ". " + whose);
      }
      return paint(lead, "mind", "mind", "Mind working", whose);
    }
    if (notReady) return paint(lead, "warn", "you", detail || "Not ready", "The body reports it is not fully ready. Click for the status report.");
    if (/^Watching|^Wake armed/.test(whose)) return paint(lead, "watch", "watch", whose, "The mind will act on its own. Click for the status report.");
    if (/^Nothing waiting/.test(whose)) return paint(lead, "idle", "idle", "Nothing waiting", detail || "Click for the status report.");
    paint(lead, "unknown", "you", whose || "Reading state…", "Click for the status report.");
  }
  // The same state, said twice more. The tab's title says when it is your
  // move, so it is seen from another tab. And the flame at the heart of the
  // keystone lives: it breathes while the mind works, beats slowly while it
  // waits on you, and goes out when the body cannot be reached.
  var baseTitle = document.title;
  function echoLead() {
    var state = lead.dataset.state || "";
    document.body.setAttribute("data-pulse", state);
    document.title = state === "you" ? "\u25cf Your move \u2014 " + baseTitle : baseTitle;
  }
  watch($("statusLine"), function () { paintLead(); echoLead(); });
  // The channel list comes from two places: the pulse when the stream is alive,
  // and /api/activity when it is not. Either way, a change is repainted once.
  function hearActivity(activity) {
    if (!activity || typeof activity !== "object") return;
    if (setActiveChannels(activity.active_channels)) { paintLead(); echoLead(); }
  }
  function loadActivity() {
    if (window.AE_PULSE_LIVE === true) return;      // the pulse already carries activity
    fetch("/api/activity", { headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(hearActivity)
      .catch(function () {});
  }
  window.addEventListener("ae:pulse", function (e) { hearActivity(e && e.detail ? e.detail.activity : null); });
  loadActivity();
  setInterval(function () { if (!document.hidden) loadActivity(); }, 2500);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) loadActivity(); });
  lead.addEventListener("click", function () { var more = $("slMore"); if (more) more.click(); });

  // ── brain: the model, and how full its context is ─────────────────────────
  var brain = $("brainPill");
  // The page asks the body which brain it is, and that takes a moment. Until
  // it answers, show the brain this browser last saw, dimmed as unconfirmed;
  // whatever the body then says replaces it, "brain unknown" included.
  var brainLabel = $("brainLabel"), BRAIN_KEY = "ae.brain";
  if (brain && brainLabel) {
    try {
      var last = localStorage.getItem(BRAIN_KEY);
      if (last && brainLabel.textContent.trim() === "\u2026") {
        brainLabel.textContent = last;
        brain.setAttribute("data-unconfirmed", "1");
      }
    } catch (e) {}
    var seenFirst = false;
    watch(brainLabel, function () {
      if (!seenFirst) { seenFirst = true; return; }       // our own write above
      var name = brainLabel.textContent.trim();
      brain.removeAttribute("data-unconfirmed");
      if (name && name !== "\u2026" && name !== "brain unknown") {
        try { localStorage.setItem(BRAIN_KEY, name); } catch (e) {}
      }
    }, { childList: true, characterData: true, subtree: true });
  }
  if (brain) {
    var meter = document.createElement("span");
    meter.className = "sig-meter"; meter.id = "sigCtx";
    meter.innerHTML = "<b></b>";
    brain.insertBefore(meter, brain.querySelector(".chip-caret"));
    watch($("ctxFill"), function () {
      var pct = parseFloat(($("ctxFill").style.height || "0").replace("%", "")) || 0;
      meter.firstChild.style.width = Math.max(0, Math.min(100, pct)) + "%";
      meter.dataset.level = pct >= 85 ? "bad" : (pct >= 60 ? "warn" : "ok");
      // say it in the rail's own figures, so the two can never disagree
      var tok = ($("ctxTok") || {}).textContent || "", max = ($("ctxMax") || {}).textContent || "";
      meter.title = tok && max ? "Context right now: " + tok + " / " + max + " tokens" : "Context right now";
    }, { attributes: true, attributeFilter: ["style"] });
  }

  // ── the meters: what the brain allows, and what is being used ─────────────
  // Providers meter requests and tokens per rolling minute, and every plan has
  // a daily request cap; the context window is the ceiling a conversation runs
  // into first. The body already counts all of this (the lifetime ledger), so
  // this panel only re-states its figures: three bars for the windows that
  // matter — the context in use, the last minute's requests and tokens — and
  // beneath them the cache-hit share and today's requests. It stands in the
  // brain menu, beside the picker, so a choice and its ceiling read together.
  var drop = $("brainDrop"), gauge = null, pillNote = "";
  function big(n) {
    n = Number(n || 0);
    if (n >= 1e9) return (n / 1e9).toFixed(1) + "B";
    if (n >= 1e6) return (n / 1e6).toFixed(1) + "M";
    if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
    return String(Math.round(n));
  }
  function pct1(n) { return String(Math.round(Number(n || 0) * 10) / 10) + "%"; }
  if (drop) {
    var sheet = document.createElement("style");
    sheet.id = "sigLimitsCss";
    sheet.textContent = [
      // The panel keeps its layout while the menu is closed — clipped to
      // nothing, unhittable, and hidden from sight — so the gauge is measured
      // and painted once instead of jolting on every opening. The gauge itself
      // stays readable there, which is how the chip's own summary is filled in
      // before the menu has ever been opened.
      "#brainDrop:not(.show){display:block;height:0;padding:0;border:0;box-shadow:none;overflow:hidden;visibility:hidden;pointer-events:none}",
      "#brainDrop:not(.show) #sigLimitsGauge{visibility:visible}",
      "#sigLimitsGauge{font-family:'JetBrains Mono',monospace;font-size:10.5px;color:#cbbfa8;margin:0 0 10px}",
      "#sigLimitsGauge .sig-lg-head{font-size:10.5px;color:#7e7567;letter-spacing:.08em;text-transform:uppercase;margin-bottom:6px}",
      "#sigLimitsGauge .sig-lg-row{display:flex;justify-content:space-between;align-items:baseline;gap:8px;line-height:1.6}",
      "#sigLimitsGauge .sig-lg-val{color:#e8dfce}",
      "#sigLimitsGauge .sig-lg-bar{height:4px;border-radius:2px;background:rgba(var(--amber-rgb),.14);overflow:hidden;margin:2px 0 7px}",
      "#sigLimitsGauge .sig-lg-bar b{display:block;height:100%;width:0;border-radius:2px;background:var(--amber);transition:width .3s ease}",
      "#sigLimitsGauge .sig-lg-bar[data-level=warn] b{background:#d8a75a}",
      "#sigLimitsGauge .sig-lg-bar[data-level=bad] b{background:#e0686a}",
      "#sigLimitsGauge .sig-lg-foot{display:flex;justify-content:space-between;gap:8px}",
      "#sigLimitsGauge .sig-lg-foot b{color:#e8dfce;font-weight:600}",
    ].join("");
    (document.head || document.documentElement).appendChild(sheet);
    gauge = document.createElement("div");
    gauge.id = "sigLimitsGauge"; gauge.className = "sig-lg";
    gauge.setAttribute("role", "group");
    gauge.setAttribute("aria-label", "Brain limits and today's rolling rates");
    gauge.innerHTML = [
      '<div class="sig-lg-head">Limits &amp; rates</div>',
      '<div class="sig-lg-row"><span>Context Window</span><span class="sig-lg-val" data-k="ctx">\u2014</span></div>',
      '<div class="sig-lg-bar" data-k="ctx"><b></b></div>',
      '<div class="sig-lg-row"><span>60s RPM</span><span class="sig-lg-val" data-k="rpm">\u2014</span></div>',
      '<div class="sig-lg-bar" data-k="rpm"><b></b></div>',
      '<div class="sig-lg-row"><span>60s TPM</span><span class="sig-lg-val" data-k="tpm">\u2014</span></div>',
      '<div class="sig-lg-bar" data-k="tpm"><b></b></div>',
      '<div class="sig-lg-foot"><span>Cache Hit <b data-k="hit">\u2014</b></span>',
      '<span>RPD Today <b data-k="rpd">\u2014</b></span></div>',
    ].join("");
    drop.insertBefore(gauge, drop.querySelector(".bd-head") || drop.firstChild);
  }
  function setBar(key, usage, limit) {
    var bar = gauge.querySelector('.sig-lg-bar[data-k="' + key + '"]');
    if (!bar) return;
    var pct = limit > 0 ? Math.max(0, Math.min(100, usage / limit * 100)) : 0;
    bar.firstChild.style.width = pct + "%";
    bar.dataset.level = pct >= 85 ? "bad" : (pct >= 60 ? "warn" : "ok");
  }
  function setVal(key, text) {
    var el = gauge.querySelector('.sig-lg-val[data-k="' + key + '"]') ||
             gauge.querySelector('.sig-lg-foot [data-k="' + key + '"]');
    if (el) el.textContent = text;
  }
  function noteTitle() {
    if (!brain || !pillNote) return;
    var title = brain.getAttribute("title") || "";
    if (title.indexOf(pillNote) === -1) {
      brain.setAttribute("title", title ? title + "\n" + pillNote : pillNote);
    }
  }
  if (brain) new MutationObserver(noteTitle).observe(brain, { attributes: true, attributeFilter: ["title"] });
  function paintLimits(u) {
    if (!gauge) return;
    var life = u.lifetime || {}, rates = u.rates || life.rates || {}, lim = u.limits || life.limits || {};
    // occupancy is the prompt side only: output joins the NEXT prompt as history
    var used = Number(u.input || 0) + Number(u.cache_read || 0) + Number(u.cache_write || 0);
    var window = Number(lim.context_window || 0);
    setVal("ctx", window ? big(used) + " / " + big(window) : big(used));
    setBar("ctx", used, window);
    var rpm = Number(rates.rpm_60s || 0), rpmMax = Number(lim.rpm_limit || 0);
    setVal("rpm", rpmMax ? rpm + " / " + rpmMax : String(rpm));
    setBar("rpm", rpm, rpmMax);
    var tpm = Number(rates.tpm_60s || 0), tpmMax = Number(lim.tpm_limit || 0);
    setVal("tpm", tpmMax ? big(tpm) + " / " + big(tpmMax) : big(tpm));
    setBar("tpm", tpm, tpmMax);
    setVal("hit", rates.cache_hit_pct_today == null ? "\u2014" : pct1(rates.cache_hit_pct_today));
    var rpd = Number(rates.rpd_today || 0), rpdMax = Number(lim.rpd_limit || 0);
    setVal("rpd", rpdMax ? fmt(rpd) + " / " + fmt(rpdMax) : fmt(rpd));
    // the same minute, said once more on the chip that made the choice
    var peaks = "";
    if (Number(rates.peak_rpm_today || 0) > rpm) peaks = " (peak " + rates.peak_rpm_today + ")";
    pillNote = rpmMax ? "RPM " + rpm + " / " + rpmMax + peaks : "RPM " + rpm;
    if (rpmMax) pillNote += " \u00b7 TPM " + big(tpm) + " / " + big(tpmMax);
    else pillNote += " \u00b7 TPM " + big(tpm);
    noteTitle();
  }
  function loadLimits() {
    if (!gauge) return;
    fetch("/api/usage", { headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (u) { paintLimits(u || {}); gauge.dataset.ready = "1"; })
      .catch(function () { gauge.dataset.ready = "1"; });
  }
  loadLimits();
  setInterval(function () { if (!document.hidden) loadLimits(); }, 30000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) loadLimits(); });

  // ── drone and heading keep their pickers; they gain an icon ───────────────
  var drone = $("dronePill");
  if (drone) drone.insertAdjacentHTML("afterbegin", ico("drone"));
  var dial = $("compassDial");
  if (dial) dial.insertAdjacentHTML("beforebegin", '<span class="sig-dial-ico">' + ico("heading") + "</span>");

  // ── memory: quiet unless the palace needs an eye ──────────────────────────
  var mem = chip("sigMemory", "memory", "Memory");
  var vault = chip("sigVault", "vault", "Vault");
  var gear = $("aeGear");
  top.insertBefore(mem, gear);
  top.insertBefore(vault, gear);
  // the drone's progress chip is a signal of its own: it stands beside the
  // drone, not inside the heading picker where it used to be tucked
  var tide = $("tideChip");
  if (tide) top.insertBefore(tide, mem);
  function fmt(n) { return Number(n || 0).toLocaleString("en-US"); }
  function paintMemory(s) {
    var base = fmt(s.drawers) + " drawers · " + fmt(s.kg_active) + " facts";
    if (s.queue_warn) return paint(mem, "warn", "memory", fmt(s.queue_pending) + " queued", base + ". " + fmt(s.queue_pending) + " writes are waiting to be filed.");
    if (s.chroma_warn) return paint(mem, "warn", "memory", "Index large", base + ". The index is " + Math.round(s.chroma_mb) + " MB.");
    paint(mem, "ok", "memory", "", base + ". Memory is healthy.");
  }
  function loadMemory() {
    if (window.AE_PULSE_LIVE === true) return;      // the pulse already carries the palace
    fetch("/api/palace-stats", { headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(paintMemory)
      .catch(function () { paint(mem, "unknown", "memory", "", "Memory state could not be read."); });
  }
  loadMemory();
  setInterval(function () { if (!document.hidden) loadMemory(); }, 120000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) loadMemory(); });
  // the pulse says the same thing, once per change instead of once per tab
  window.addEventListener("ae:pulse", function (e) {
    var s = e && e.detail ? e.detail.palace : null;
    if (s && typeof s === "object") { try { paintMemory(s); } catch (err) {} }
  });
  function openDoor(pillar, door) {
    var tab = document.querySelector('.triad-tab[data-pillar="' + pillar + '"]');
    if (tab) tab.click();
    var d = document.querySelector('#mayaSidebar [data-door="' + door + '"]');
    if (d) d.click();
  }
  mem.addEventListener("click", function () { openDoor("memory", "palace"); });

  // ── vault: quiet while sealed ─────────────────────────────────────────────
  watch($("shadowDot"), function () {
    var dot = $("shadowDot");
    var shown = dot.style.display !== "none";
    // the page says how long a gap is still healthy; 2100 s (35 m) when it cannot
    var secs = parseInt((dot.dataset && dot.dataset.staleAfterS) || "", 10);
    if (!(secs > 0)) secs = 2100;
    var mins = Math.max(1, Math.round(secs / 60));
    if (shown && dot.classList.contains("err")) return paint(vault, "bad", "vaultOpen", "Seal failed", "The last backup seal failed. Click to open the vault.");
    if (shown && dot.classList.contains("stale")) return paint(vault, "warn", "vaultOpen", "Unsealed", "Changes have been unsealed for over " + mins + " minutes. Click to open the vault.");
    paint(vault, "ok", "vault", "", "Vault: nothing waiting to be sealed.");
  }, { attributes: true });
  vault.addEventListener("click", function () { openDoor("memory", "backup"); });

  // ── the livery: one chooser, used by the cog and by the runes ─────────────
  var liveries = { list: [], active: "obsidian-gold", repaint: function () {} };
  function chooseLivery(id) {
    var nav = window.AedelgardUniformNav;
    if (!nav || !nav.setLivery) return Promise.resolve();
    return nav.setLivery(id).then(function (d) {
      liveries.active = (d && d.active_skin) || id;
      liveries.repaint();
    });
  }
  fetch("/api/next-ui/livery", { headers: { Accept: "application/json" } })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      liveries.list = d.skins || []; liveries.active = d.active || "obsidian-gold";
      liveries.repaint();
    })
    .catch(function () { liveries.failed = true; liveries.repaint(); });

  // ── the engine block: brain and drone at the foot of the sidebar ──────────
  var side = $("mayaSidebar"), brainField = $("brainField"), droneField = $("droneField");
  var brainDrop = $("brainDrop");
  if (side && brainField && droneField) {
    var engine = document.createElement("div");
    engine.id = "aeEngine"; engine.className = "ae-engine";
    engine.setAttribute("aria-label", "Engine: brain and drone");
    var foot = document.createElement("div");
    foot.className = "ae-engine-foot";
    var here = document.createElement("div");
    here.className = "ae-engine-meta"; here.id = "aeEngineMeta";
    here.innerHTML = '<i class="ae-engine-dot" aria-hidden="true"></i><span></span>';
    var meta = $("aeGearMeta");
    here.lastChild.textContent = "this machine" + (meta && meta.textContent.trim() ? " · " + meta.textContent.trim() : "");
    here.title = "Your mind lives on this machine. Nothing leaves it except what you send to your brain and drone; the line under each says where.";
    foot.appendChild(here);
    var runes = document.querySelector("#aeMenu .ae-mrunes");
    if (runes) {
      var mark = document.createElement("div");
      mark.className = "ae-engine-runes";
      mark.textContent = runes.textContent;
      mark.title = runes.title;
      // an easter egg on an easter egg: a click on the runes changes the livery
      mark.addEventListener("click", function () {
        var ids = liveries.list.map(function (sk) { return sk.id; });
        if (!ids.length) return;
        chooseLivery(ids[(ids.indexOf(liveries.active) + 1) % ids.length]);
      });
      foot.appendChild(mark);
    }
    engine.appendChild(foot);
    side.appendChild(engine);

    // the dot is the page's own reachability reading, re-stated
    watch($("slDot"), function () {
      here.dataset.online = $("slDot").classList.contains("offline") ? "no" : "yes";
    }, { attributes: true, attributeFilter: ["class"] });

    // wide: the pickers stand in the engine block; narrow: they return to the bar
    var wide = window.matchMedia("(min-width: 861px)");
    var place = function () {
      if (wide.matches) {
        engine.insertBefore(brainField, foot);
        engine.insertBefore(droneField, foot);
        if (brainDrop) engine.insertBefore(brainDrop, foot);
      } else {
        var before = $("headingField");
        top.insertBefore(brainField, before);
        top.insertBefore(droneField, before);
        if (brainDrop) top.appendChild(brainDrop);
      }
      document.body.classList.toggle("ae-engine-docked", wide.matches);
    };
    place();
    if (wide.addEventListener) wide.addEventListener("change", place); else wide.addListener(place);
    // menus open upward from the block: they need to know how tall it stands
    var measure = function () { side.style.setProperty("--engine-h", engine.offsetHeight + "px"); };
    measure();
    if (window.ResizeObserver) new ResizeObserver(measure).observe(engine);
  }

  // ── the cog: harness settings live here ───────────────────────────────────
  var menu = $("aeMenu"), think = $("thinkToggle"), thinkDrop = $("thinkDrop");
  if (menu) {
    var box = document.createElement("div");
    box.id = "aeHarness"; box.className = "ae-harness";
    box.innerHTML =
      '<div class="ae-hrow" id="aeHarnessThinking"><span class="ae-hlabel">Thinking</span></div>' +
      '<div class="ae-hrow" id="aeHarnessLivery"><span class="ae-hlabel">Livery</span><div class="ae-liveries" id="aeLiveries" role="radiogroup" aria-label="Livery"></div></div>';
    var meta = $("aeGearMeta");
    menu.insertBefore(box, meta ? meta.nextSibling : menu.firstChild);
    var head = document.createElement("div");
    head.className = "ae-mhead ae-mhead-go"; head.textContent = "setup";
    menu.insertBefore(head, box.nextSibling);
    var title = menu.querySelector(".ae-mhead");
    if (title && title !== head) title.insertAdjacentHTML("afterend", '<div class="ae-mhead ae-mhead-harness">harness</div>');
    if (think && thinkDrop) {
      var row = $("aeHarnessThinking");
      row.appendChild(think);
      row.appendChild(thinkDrop);
    }
    box.addEventListener("click", function (e) { e.stopPropagation(); });

    // The Settings & help door belongs to no pillar, so the cog is its way in.
    var settingsDoor = document.querySelector('#mayaSidebar [data-door="settings_help"]');
    if (settingsDoor) {
      var open = document.createElement("div");
      open.className = "ae-item"; open.id = "aeOpenSettings"; open.setAttribute("role", "menuitem");
      open.innerHTML = '<div class="ae-ico">\u2699</div><div class="ae-it"><b>Settings &amp; help</b>' +
        '<span>livery, command guard, feedback and body status</span></div>';
      open.addEventListener("click", function () { menu.classList.remove("show"); settingsDoor.click(); });
      var runes = menu.querySelector(".ae-mrunes");
      menu.insertBefore(open, runes || null);
    }

    var host = $("aeLiveries");
    liveries.repaint = function () {
      if (liveries.failed) { $("aeHarnessLivery").hidden = true; return; }
      host.textContent = "";
      liveries.list.forEach(function (sk) {
        var b = document.createElement("button");
        b.type = "button"; b.className = "ae-livery";
        b.setAttribute("role", "radio");
        b.setAttribute("aria-checked", sk.id === liveries.active ? "true" : "false");
        b.dataset.livery = sk.id;
        b.title = sk.name || sk.id;
        var sw = document.createElement("i");
        sw.style.background = sk["--bg"]; sw.style.borderColor = sk["--amber"];
        var dot = document.createElement("u");
        dot.style.background = sk["--amber"];
        sw.appendChild(dot);
        var name = document.createElement("span");
        name.textContent = sk.name || sk.id;
        b.appendChild(sw); b.appendChild(name);
        b.addEventListener("click", function () { chooseLivery(sk.id); });
        host.appendChild(b);
      });
    };
    liveries.repaint();
  }
})();
