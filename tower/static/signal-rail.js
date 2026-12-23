/**
 * THE ACTIVITY RAIL — everything that runs, one row each, in the sidebar.
 *
 * The top bar used to carry every live thing as a chip: whose move it is, the
 * call in hand, the newest event, Jev's verdicts, the drones, memory and the
 * vault, with the Dreamer floating bottom right. On a normal screen they cut
 * each other to "Convo..." and "P...", the heartbeat and an armed wake were not
 * shown at all while a turn ran, and the newest event was gone after eight
 * seconds. The sidebar under the doors stood empty.
 *
 * This file draws a rail there, in three lanes that scroll on their own:
 *
 *   Mind         the turn and its call in hand (a palace act that does not
 *                answer turns the row amber), the heartbeat with its countdown, an armed wake,
 *                approvals waiting on you, Jev, the newest events, and one row
 *                per wake source (GitHub, a kin letter, ...) saying what woke the
 *                mind and how it ended: acted, reported, silent, failed, capped
 *                or only logged (harness/wake_outcomes.py)
 *   Drones       one row per drone job on the tide: step, stall, claimed verdict
 *   Background   the Steward and the Dreamer (with Stop), the palace, the vault
 *
 * Each row has a state dot, a clock, one line of detail, and a short history
 * that opens in place. History is what this page saw since it opened, except
 * Jev's, which is the adjudicator's own trail, and the wakes', which are the
 * body's own outcome log.
 *
 * It opens no stream and polls nothing: it reads the page's one pulse
 * ('ae:pulse', signal-pulse.js) and the chat's tool events ('ae:tool'). While
 * the pulse is down it says so instead of showing old state as current.
 *
 * On a wide screen the rail docks and the bar chips it replaces are hidden
 * (body.ae-rail-docked); the bar keeps the lead chip and the heading. On a
 * narrow screen the sidebar is a drawer, so the chips stay in the bar.
 * It never edits another signal script; it only hides their chips by CSS.
 */
(function () {
  "use strict";
  var side = document.getElementById("mayaSidebar");
  if (!side || document.getElementById("aeRail")) return;

  var PALACE_SLOW_S = 60;            // a palace act this long without an answer reads as stuck
  var LATELY_MS = 10 * 60 * 1000;    // Jev's verdicts this recent light its row
  var KEEP_DONE_MS = 10 * 60 * 1000; // a finished drone or rhythm row stays this long
  var HIST = 6;                      // history lines kept per row

  var CSS = [
    "#aeRail{flex:1 1 auto;min-height:0;display:flex;flex-direction:column;gap:10px;margin:14px 0 10px;padding-top:12px;border-top:1px solid var(--line);font:500 12px/1.35 var(--sans);color:var(--ink-dim)}",
    "#aeRail[data-feed=lost] .rl-rows{opacity:.45}",
    ".rl-feed{font-size:11px;color:var(--amber);padding:0 4px}.rl-feed:empty{display:none}",
    ".rl-lane{display:flex;flex-direction:column;min-height:0;flex:0 1 auto}",
    ".rl-lane[data-many]{min-height:92px}",                 // a busy lane keeps two rows in sight
    ".rl-row[data-key=turn]{order:0}.rl-row[data-key=ap]{order:1}.rl-row[data-key=jev]{order:2}.rl-row[data-key=hb]{order:3}",
    ".rl-row[data-key=wake]{order:4}.rl-row[data-key=event]{order:5}.rl-row[data-key^='wk:']{order:6}.rl-row[data-key=palace]{order:50}.rl-row[data-key=vault]{order:51}",
    ".rl-head{display:flex;align-items:baseline;gap:6px;padding:0 4px 4px;font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;color:var(--faint,var(--muted))}",
    ".rl-head b{font-weight:600;color:var(--ink-dim)}",
    ".rl-count{margin-left:auto;letter-spacing:0;text-transform:none;font-size:11px}",
    ".rl-count.bad{color:var(--bad,#e0917f)}",
    ".rl-head button{font:inherit;letter-spacing:0;text-transform:none;font-size:11px;color:var(--ink-dim);background:none;border:0;padding:0;cursor:pointer;text-decoration:underline dotted}",
    ".rl-rows{overflow-y:auto;min-height:0;display:flex;flex-direction:column;gap:2px;scrollbar-width:thin}",
    ".rl-quiet{padding:2px 4px;color:var(--faint,var(--muted));font-size:11.5px}",
    ".rl-row{border-radius:8px;border:1px solid transparent}",
    ".rl-row[data-open]{border-color:var(--line);background:rgba(var(--ink-rgb),.03)}",
    ".rl-main{display:grid;grid-template-columns:10px minmax(0,1fr) auto;column-gap:7px;align-items:baseline;width:100%;box-sizing:border-box;padding:4px 6px;background:none;border:0;border-radius:8px;color:inherit;font:inherit;text-align:left;cursor:pointer}",
    ".rl-main:hover{background:rgba(var(--ink-rgb),.04)}",
    ".rl-dot{width:7px;height:7px;border-radius:50%;background:rgba(var(--ink-rgb),.25);align-self:center}",
    ".rl-row[data-state=run] .rl-dot{background:var(--amber);animation:rlBreathe 1.6s ease-in-out infinite}",
    ".rl-row[data-state=wait] .rl-dot{background:var(--ok,#7fc98a)}",
    ".rl-row[data-state=ok] .rl-dot{background:var(--ok,#7fc98a);opacity:.6}",
    ".rl-row[data-state=you] .rl-dot{background:var(--amber);box-shadow:0 0 0 3px rgba(var(--amber-rgb),.25)}",
    ".rl-row[data-state=warn] .rl-dot{background:#d8a75a;box-shadow:0 0 0 3px rgba(216,167,90,.22)}",
    ".rl-row[data-state=bad] .rl-dot{background:var(--bad,#e0686a);box-shadow:0 0 0 3px rgba(224,104,106,.22)}",
    ".rl-row[data-state=done]{opacity:.62}",
    ".rl-name{color:var(--ink-strong);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
    ".rl-time{font:500 11px/1.35 var(--mono,ui-monospace,monospace);color:var(--muted);white-space:nowrap}",
    ".rl-sub{grid-column:2/4;color:var(--muted);font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
    ".rl-sub:empty{display:none}",
    ".rl-row[data-open] .rl-name,.rl-row[data-open] .rl-sub{white-space:normal;overflow-wrap:anywhere}",   // opened: read it all
    ".rl-row[data-state=warn] .rl-sub{color:#d8a75a}.rl-row[data-state=bad] .rl-sub{color:var(--bad,#e0917f)}",
    ".rl-more{padding:0 8px 7px 23px;display:flex;flex-direction:column;gap:5px}",
    ".rl-more[hidden]{display:none}",
    ".rl-hist{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:2px;font-size:11px;color:var(--muted)}",
    ".rl-hist li{overflow-wrap:anywhere}.rl-hist time{font-family:var(--mono,ui-monospace,monospace);color:var(--faint,var(--muted));margin-right:6px}",
    ".rl-acts{display:flex;gap:6px}",
    ".rl-act{font:inherit;font-size:11px;color:inherit;background:var(--surface-2);border:1px solid var(--line);border-radius:6px;padding:1px 8px;cursor:pointer}",
    ".rl-act:hover:not(:disabled){border-color:rgba(var(--amber-rgb),.6)}.rl-act.stop:hover:not(:disabled){border-color:var(--bad);color:var(--bad)}",
    ".rl-act:disabled{opacity:.6;cursor:default}",
    "@keyframes rlBreathe{50%{opacity:.35}}",
    "@media (prefers-reduced-motion:reduce){.rl-row[data-state=run] .rl-dot{animation:none}}",
    // docked: the bar keeps whose move it is and the heading; the rail has the rest
    "body.ae-rail-docked #sigNow,body.ae-rail-docked #sigTicker,body.ae-rail-docked #sigAdj,body.ae-rail-docked #tideChip,",
    "body.ae-rail-docked #sigMemory,body.ae-rail-docked #sigVault,body.ae-rail-docked #aeBackground .bg-chip{display:none!important}"
  ].join("");

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function clock(s) {
    s = Math.max(0, Math.round(s));
    var h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), r = s % 60;
    return (h ? h + ":" + (m < 10 ? "0" : "") : "") + m + ":" + (r < 10 ? "0" : "") + r;
  }
  function hm(ms) {
    var d = new Date(ms);
    return ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2);
  }
  function short(text, n) {
    text = String(text == null ? "" : text).replace(/\s+/g, " ").trim();
    return text.length > n ? text.slice(0, n - 1) + "…" : text;
  }
  function has(o, k) { return !!o && Object.prototype.hasOwnProperty.call(o, k); }
  function openDoor(pillar, door) {
    var tab = document.querySelector('.triad-tab[data-pillar="' + pillar + '"]');
    if (tab) tab.click();
    var d = document.querySelector('#mayaSidebar [data-door="' + door + '"]');
    if (d) d.click();
  }

  // ── the rail and its lanes ────────────────────────────────────────────────
  var style = el("style"); style.id = "aeRailStyle"; style.textContent = CSS;
  document.head.appendChild(style);
  var rail = el("section"); rail.id = "aeRail"; rail.setAttribute("aria-label", "Live activity");
  var feed = el("div", "rl-feed"); feed.setAttribute("role", "status");
  rail.appendChild(feed);
  var lanes = {};
  [["mind", "Mind"], ["drones", "Drones"], ["background", "Background"]].forEach(function (l) {
    var lane = el("div", "rl-lane"), head = el("div", "rl-head"), rows = el("div", "rl-rows");
    lane.dataset.lane = l[0];
    head.appendChild(el("b", null, l[1]));
    var count = el("span", "rl-count"); head.appendChild(count);
    var quiet = el("div", "rl-quiet", "idle");
    rows.appendChild(quiet);
    lane.appendChild(head); lane.appendChild(rows); rail.appendChild(lane);
    lanes[l[0]] = { rows: rows, count: count, head: head, quiet: quiet };
  });
  side.insertBefore(rail, document.getElementById("aeEngine"));

  var narrow = window.matchMedia("(max-width: 860px)");   // exact complement of the sidebar drawer
  function dock() { document.body.classList.toggle("ae-rail-docked", !narrow.matches); }
  dock();
  if (narrow.addEventListener) narrow.addEventListener("change", dock); else if (narrow.addListener) narrow.addListener(dock);

  // ── rows: one per running thing ───────────────────────────────────────────
  var rows = {};          // key -> row
  function row(lane, key) {
    var r = rows[key];
    if (r) return r;
    r = rows[key] = { key: key, lane: lane, hist: [], acts: {} };
    r.node = el("div", "rl-row"); r.node.dataset.key = key;
    r.main = el("button", "rl-main"); r.main.type = "button"; r.main.setAttribute("aria-expanded", "false");
    r.dot = el("i", "rl-dot"); r.dot.setAttribute("aria-hidden", "true");
    r.name = el("span", "rl-name"); r.time = el("span", "rl-time"); r.sub = el("span", "rl-sub");
    r.main.appendChild(r.dot); r.main.appendChild(r.name); r.main.appendChild(r.time); r.main.appendChild(r.sub);
    r.more = el("div", "rl-more"); r.more.hidden = true;
    r.list = el("ol", "rl-hist"); r.actsBox = el("div", "rl-acts");
    r.more.appendChild(r.list); r.more.appendChild(r.actsBox);
    r.node.appendChild(r.main); r.node.appendChild(r.more);
    r.main.addEventListener("click", function () {
      var open = r.more.hidden;
      r.more.hidden = !open;
      r.main.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) r.node.setAttribute("data-open", ""); else r.node.removeAttribute("data-open");
    });
    paintHist(r, []);
    lanes[lane].rows.appendChild(r.node);
    return r;
  }
  function set(r, state, name, time, sub, title) {
    if (r.node.dataset.state !== state) r.node.dataset.state = state;
    if (r.name.textContent !== name) r.name.textContent = name;
    if (r.time.textContent !== (time || "")) r.time.textContent = time || "";
    if (r.sub.textContent !== (sub || "")) r.sub.textContent = sub || "";
    var label = name + (time ? " · " + time : "") + (sub ? " · " + sub : "");
    if (r.main.title !== (title || label)) r.main.title = title || label;
  }
  function paintHist(r, lines) {               // lines: [{at, text}], newest first
    r.list.textContent = "";
    if (!lines.length) { r.list.appendChild(el("li", null, "Nothing yet since this page opened.")); return; }
    lines.forEach(function (h) {
      var li = el("li"), t = el("time", null, hm(h.at));
      li.appendChild(t); li.appendChild(document.createTextNode(h.text));
      r.list.appendChild(li);
    });
  }
  function note(r, text) {
    if (r.hist.length && r.hist[0].text === text) return;
    r.hist.unshift({ at: Date.now(), text: text });
    if (r.hist.length > HIST) r.hist.length = HIST;
    paintHist(r, r.hist);
  }
  function act(r, id, label, aria, fn, cls) {
    if (r.acts[id]) return r.acts[id];
    var b = el("button", "rl-act" + (cls ? " " + cls : ""), label);
    b.type = "button"; b.setAttribute("aria-label", aria);
    b.addEventListener("click", function (e) { e.stopPropagation(); fn(b); });
    r.actsBox.appendChild(b);
    return (r.acts[id] = b);
  }
  function drop(key) {
    var r = rows[key];
    if (!r) return;
    r.node.remove();
    delete rows[key];
  }
  function quietLanes() {
    Object.keys(lanes).forEach(function (name) {
      var l = lanes[name], n = 0, k;
      for (k in rows) if (has(rows, k) && rows[k].lane === name) n++;
      l.quiet.hidden = n > 0;
      if (n > 1) l.rows.parentNode.setAttribute("data-many", ""); else l.rows.parentNode.removeAttribute("data-many");
    });
  }

  // ── what the page has heard ───────────────────────────────────────────────
  var S = {};                  // the merged pulse, as last announced
  var got = {};                // key -> Date.now() when it last arrived
  var first = true;
  var turn = { busy: false, since: null };
  var call = null;             // {kind, palace|wait, t0, id}
  var events = [], seenEvent = {};
  var bg = {};                 // turn_id -> {b, since, ended, stopped}
  var drones = {};             // job id -> {state, verdict, gone}

  // the mind ───────────────────────────────────────────────────────────────
  function place(p) { return p.wing ? p.wing + (p.room ? " / " + p.room : "") : "the palace"; }
  // The call in hand rides on the turn's row: what the turn is doing right now.
  // A palace act that does not answer turns the row amber. (The harness keeps
  // one call in hand for the whole body, so a rhythm's call shows here too.)
  function callLine() {
    if (!call) return null;
    var el2 = (Date.now() - call.t0) / 1000;
    if (call.kind === "palace") {
      var slow = el2 >= PALACE_SLOW_S, what = "palace " + (call.palace.act || "act");
      return { state: slow ? "warn" : "run", time: clock(el2),
               sub: (slow ? "no answer \u00b7 " : "") + what + " \u00b7 " + place(call.palace),
               title: slow ? "This palace call has not answered in " + clock(el2) + ". A wedged palace lock looks like this." : "" };
    }
    var w = call.wait || {}, left = (w.seconds || 0) - el2, budget = " \u00b7 stops at " + clock(w.budget || 0);
    if (w.kind === "exact") return { state: left < 0 ? "warn" : "run", time: left >= 0 ? clock(left) + " left" : clock(-left) + " over",
                                     sub: "waiting on a timer" + budget };
    return { state: el2 > (w.budget || Infinity) ? "warn" : "run", time: clock(el2),
             sub: (w.kind === "budget" ? "command running" : "waiting") + budget };
  }
  function paintTurn(a) {
    var r = row("mind", "turn"), na = (a && a.next_action) || {};
    var chans = ((a && a.active_channels) || []).filter(function (c) { return typeof c === "string" && c.trim(); });
    var busy = a ? !!a.brain_busy : turn.busy, c = callLine();
    if (a) {
      if (busy && !turn.busy) {
        turn.since = first ? null : Date.now();
        if (!first) note(r, "started" + (chans.length ? " \u00b7 " + chans.join(", ") : ""));
      } else if (!busy && turn.busy) {
        note(r, "finished" + (turn.since ? " \u00b7 ran " + clock((Date.now() - turn.since) / 1000) : ""));
        turn.since = null;
      }
      turn.busy = busy;
    }
    var name = "Turn" + (busy && chans.length ? " \u00b7 " + chans.join(", ") : "");
    var time = busy && turn.since ? clock((Date.now() - turn.since) / 1000) : "";
    if (c) set(r, c.state, busy ? name : "Call in hand", c.time, c.sub, c.title);
    else if (busy) set(r, "run", name, time, "the mind is working", turn.since ? "" : "Running since before this page opened.");
    else if (na.state === "waiting_user") set(r, "you", "Your move", "", "a result is waiting for you");
    else set(r, "idle", "Turn", "", "idle");
  }

  function beginCall(sig, id, elapsed) {
    call = { kind: sig.palace ? "palace" : "wait", palace: sig.palace, wait: sig.wait, id: id, t0: Date.now() - (elapsed || 0) * 1000 };
    paintTurn(S.activity); quietLanes();
  }
  function endCall(result) {
    if (!call) return;
    var t = row("mind", "turn"), ran = clock((Date.now() - call.t0) / 1000), text;
    if (call.kind === "palace") {
      var p = result || {};
      text = "palace " + (call.palace.act || "act") + " · " + place(call.palace) + " · " + ran +
        (p.ok === false ? " · failed" : (p.hits != null ? " · " + p.hits + " drawers" : ""));
    } else {
      text = (call.wait && call.wait.kind === "budget" ? "command ran " : "waited ") + ran;
    }
    note(t, text);
    call = null; paintTurn(S.activity); quietLanes();
  }

  function paintHeartbeat(a) {
    var hb = a.heartbeat || {};
    if (!hb.enabled) { if (rows.hb) { note(rows.hb, "switched off"); drop("hb"); } return; }
    var r = row("mind", "hb"), firing = !!a.brain_busy && (a.active_channels || []).indexOf("heartbeat") !== -1;
    var every = hb.interval > 0 ? "every " + hb.interval + " min" : "armed";
    var next = "";
    if (hb.next_in != null && isFinite(Number(hb.next_in))) {
      // the mind's own unified countdown, measured from when this pulse arrived
      var rem = Math.max(0, Number(hb.next_in) - (Date.now() - (got.activity || Date.now())) / 1000);
      next = clock(Math.ceil(rem));
    } else if (hb.started_at && hb.interval > 0) {
      var ms = hb.interval * 60000, gone = Math.max(0, Date.now() - hb.started_at * 1000);
      next = clock((ms - gone % ms) / 1000);
    }
    set(r, firing ? "run" : "wait", "Heartbeat", firing ? "beating" : next, every + (hb.topic ? " · " + hb.topic : ""),
        firing ? "The heartbeat turn is running now." : (next ? "Next check in " + next + ", " + every + "." : "Armed."));
    if (firing && r.lastFiring !== true) note(r, "beat");
    r.lastFiring = firing;
  }

  function paintWake(a) {
    if (!a.pending_wake) { if (rows.wake) drop("wake"); return; }
    var r = row("mind", "wake");
    set(r, "wait", "Wake armed", "", "the mind will wake itself", "A wake is armed: the mind will act on its own.");
    note(r, "armed");
  }

  function paintApprovals(ap) {
    var pend = (ap && ap.pending) || [];
    if (!pend.length) { drop("ap"); return; }
    var r = row("mind", "ap"), firstRow = pend[0] || {};
    set(r, "you", "Waiting on you", pend.length + (pend.length === 1 ? " card" : " cards"),
        short(firstRow.title || firstRow.command || "", 80) + (firstRow.source ? " · from " + firstRow.source : ""));
    paintHist(r, pend.slice(0, HIST).map(function (p) {
      return { at: Date.now(), text: short((p.tier ? p.tier + " · " : "") + (p.title || p.command || "approval"), 120) +
        (p.source ? " · from " + p.source : "") };
    }));
  }

  var OUT = { cleared: "cleared", refused: "refused", left: "left to you", raised: "raised", unavailable: "no answer", would_raise: "would raise", stood: "stood" };
  function paintJev(st) {
    if (!st || typeof st !== "object") return;
    var r = row("mind", "jev"), now = Date.now(), cleared = 0, refused = 0, t = st.today || {}, newest = 0;
    (st.recent || []).forEach(function (x) {
      if (!(now - Date.parse(x.ts) < LATELY_MS)) return;
      if (x.outcome === "cleared") cleared++; else if (x.outcome === "refused") refused++; else return;
      newest = Math.max(newest, Date.parse(x.ts));
    });
    var lately = [];
    if (cleared) lately.push(cleared + " cleared");
    if (refused) lately.push(refused + " refused");
    set(r, refused ? "bad" : (cleared ? "ok" : "idle"), "Jev · " + (st.mode || "?"),
        newest ? hm(newest) : "",
        lately.length ? lately.join(", ") + " \u00b7 last 10 min" : "today " + (t.cleared || 0) + " cleared, " + (t.refused || 0) + " refused",
        "Security Adjudicator, mode " + (st.mode || "?") + ". Today " + (t.cleared || 0) + " cleared, " + (t.refused || 0) + " refused.");
    paintHist(r, (st.recent || []).slice(0, HIST).map(function (x) {
      return { at: Date.parse(x.ts) || now, text: (OUT[x.outcome] || x.outcome || "") + " · " + short(x.command || x.why || "", 90) };
    }));
    act(r, "open", "Open trail", "Open the Security Adjudicator", function () {
      if (window.AeAdjudicator && window.AeAdjudicator.open) window.AeAdjudicator.open();
    });
  }

  // how each wake ended: one row per source, the heartbeat's in its own row
  var WAKE_NAME = { github: "GitHub", azure: "Azure DevOps", dead_drop: "Kin letter", wake: "Self-wake", morning: "Morning", goodnight: "Goodnight", job: "Job", drone: "Drone report" };
  var WAKE_STATE = { acted: "ok", reported: "ok", silent: "idle", failed: "bad", capped: "warn", logged: "idle" };
  var WAKE_SAY = { acted: "acted", reported: "reported", silent: "stayed silent", failed: "failed", capped: "stopped by the cap", logged: "only logged" };
  var WAKE_KEEP_MS = 2 * 60 * 60 * 1000;   // a source's row stays this long after its last wake
  function wakeWhat(w) {      // "[SYSTEM:GITHUB] New activity on what you watch (1): x#7 comment" -> "x#7 comment"
    return String(w.what || "").replace(/^\[SYSTEM:[^\]]*\]\s*/, "").replace(/^New activity on what you watch \(\d+\):\s*/, "");
  }
  function wakeLine(w) {
    return (WAKE_SAY[w.outcome] || w.outcome) + (w.reason ? " · " + short(w.reason, 140) : "") +
      (w.tools && w.tools.length ? " · used " + w.tools.join(", ") : "");
  }
  function paintWakes(list) {
    var by = {}, now = Date.now();
    ((list && list.wakes) || []).forEach(function (w) {
      if (!w || !w.channel) return;
      (by[w.channel] = by[w.channel] || []).push(w);
    });
    Object.keys(by).forEach(function (ch) {
      var mine = by[ch], top = mine[0], at = Date.parse(top.ts) || now;
      var hist = mine.slice(0, HIST).map(function (w) {
        return { at: Date.parse(w.ts) || now, text: (wakeWhat(w) ? short(wakeWhat(w), 90) + " → " : "") + wakeLine(w) };
      });
      if (ch === "heartbeat") { if (rows.hb) paintHist(rows.hb, hist); return; }
      if (now - at > WAKE_KEEP_MS) { drop("wk:" + ch); return; }
      var r = row("mind", "wk:" + ch), name = (WAKE_NAME[ch] || ch) + " · " + (WAKE_SAY[top.outcome] || top.outcome);
      set(r, WAKE_STATE[top.outcome] || "idle", name, hm(at), short(top.reason || wakeWhat(top), 120),
          (wakeWhat(top) ? "Woke on: " + wakeWhat(top) + "\n" : "") + "Ended: " + wakeLine(top));
      paintHist(r, hist);
      if (ch === "github" || ch === "azure") act(r, "open", "Open rules", "Open the rules in Routines", function () { openDoor("memory", "routines"); });
    });
    Object.keys(rows).forEach(function (k) {
      if (k.indexOf("wk:") === 0 && !by[k.slice(3)]) drop(k);
    });
  }

  function hearEvent(ev) {
    if (!ev || typeof ev !== "object" || !String(ev.title || "").trim()) return;
    var id = String(ev.ts) + "\u0000" + String(ev.title);
    if (seenEvent[id]) return;
    seenEvent[id] = true;
    events.unshift({ at: Date.parse(ev.ts) || Date.now(), text: String(ev.title), kind: String(ev.kind || "") });
    if (events.length > HIST) events.length = HIST;
    var r = row("mind", "event"), top = events[0];
    set(r, top.kind === "decision.required" ? "you" : "idle", top.text, hm(top.at), "", top.text);
    r.sub.textContent = "";
    paintHist(r, events);
    act(r, "open", "Open Mission", "Open the Mission door", function () { openDoor("mind", "mission"); });
  }

  // the drones ─────────────────────────────────────────────────────────────
  function verdictKind(v) {
    var s = String(v == null ? "" : v).trim().toLowerCase();
    if (/^(pass|passed|ok|success|succeeded)$/.test(s)) return "pass";
    if (/^(fail|failed|failure|bad|error)$/.test(s)) return "fail";
    return s ? "other" : "";
  }
  function paintDrones(tide, a) {
    var l = lanes.drones, at = Date.now(), live = {};
    var age = got.tide ? (at - got.tide) / 1000 : 0;
    var atWork = (tide && tide.at_work) || 0, stalled = (tide && tide.stalled) || 0, waiting = (a && a.drone_waiting) || 0;
    var bits = [];
    if (atWork) bits.push(atWork + " at work");
    if (stalled) bits.push(stalled + " stalled");
    if (waiting) bits.push(waiting + " waiting");
    l.count.textContent = bits.join(" · ");
    l.count.className = "rl-count" + (stalled ? " bad" : "");
    ((tide && tide.groups) || []).forEach(function (g) {
      (g.lanes || []).forEach(function (ln) {
        var id = ln.id || (g.convoy || "solo") + ":" + (ln.task || "");
        live[id] = true;
        var r = row("drones", "drone:" + id), was = drones[id] || {}, v = verdictKind(ln.verdict);
        var name = short(ln.task || id, 240), state, sub;
        if (ln.state === "running") { state = "run"; sub = "step " + (ln.steps || 0) + " / " + (ln.max_steps != null ? ln.max_steps : "?"); }
        else if (ln.state === "stalled") { state = "bad"; sub = "no activity for " + Math.floor((ln.silent_s || 0) / 60) + " min · step " + (ln.steps || 0); }
        else if (v === "pass") { state = "warn"; sub = "claimed · " + ln.verdict + " (the drone's own word, unverified)"; }
        else if (v === "fail") { state = "bad"; sub = String(ln.verdict); }
        else { state = "idle"; sub = ln.verdict ? String(ln.verdict) : (ln.state || ""); }
        if (g.convoy) sub = g.convoy + " · " + sub;
        if (g.hold_ends_at) { var h = Date.parse(g.hold_ends_at); if (h) sub += " · held until " + hm(h); }
        set(r, state, name, g.elapsed_s != null ? clock(g.elapsed_s + age) : "", sub, (ln.task || id) + "\n" + sub);
        var key = ln.state + "|" + (ln.verdict || "");
        if (was.key !== key) note(r, first && !was.key ? "on the tide · " + sub : sub);
        drones[id] = { key: key, gone: null };
        r.dropAt = null;
      });
    });
    Object.keys(drones).forEach(function (id) {
      if (live[id]) return;
      var d = drones[id], r = rows["drone:" + id];
      if (!r) { delete drones[id]; return; }
      if (!d.gone) { d.gone = at; note(r, "left the tide"); set(r, "done", r.name.textContent, "", "left the tide at " + hm(at)); }
      else if (at - d.gone > KEEP_DONE_MS) { drop("drone:" + id); delete drones[id]; }
    });
  }

  // the background ─────────────────────────────────────────────────────────
  function halt(entry, btn) {
    btn.disabled = true; btn.textContent = "Stopping…"; entry.stopped = true;
    fetch("/api/chat/halt", { method: "POST", headers: { "Content-Type": "application/json" },
                              body: JSON.stringify({ turn_id: entry.b.turn_id }) })
      .then(function (r) { if (!r.ok) throw new Error("halt " + r.status); })
      .catch(function () { entry.stopped = false; btn.disabled = false; btn.textContent = "Stop"; });
  }
  function paintBackground(a) {
    var at = Date.now(), live = {};
    (a.background || []).forEach(function (b) {
      if (!b || !b.turn_id) return;
      live[b.turn_id] = true;
      var key = "bg:" + (b.channel || b.name), r = row("background", key), e = bg[b.turn_id];
      if (!e) {
        e = bg[b.turn_id] = { b: b, since: first ? null : at, key: key };
        note(r, first ? "running when this page opened" : "started");
        if (r.acts.stop) { r.acts.stop.disabled = false; r.acts.stop.textContent = "Stop"; }
      }
      var chan = String(b.channel || ""), practice = chan.indexOf("practice:") === 0;
      var dreamer = chan === "reflection" || String(b.name || "").toLowerCase() === "dreamer";
      var apart = dreamer ? "reflecting, apart from the conversation" : "keeping the books, apart from the conversation";
      var sub = practice ? chan.slice(9) + " \u00b7 " + apart : apart;
      r.dropAt = null;
      set(r, "run", (b.name || b.channel) + " at work", e.since ? clock((at - e.since) / 1000) : "", sub,
          e.since ? "" : "Running since before this page opened.");
      var btn = act(r, "stop", "Stop", "Stop the " + (b.name || b.channel), function (bt) { halt(bg[r.turnId], bt); }, "stop");
      btn.hidden = false;
      if (practice) {
        act(r, "open", "Open routines", "Open Routines", function () { openDoor("memory", "routines"); });
      }
      r.turnId = b.turn_id;
    });
    Object.keys(bg).forEach(function (id) {
      if (live[id]) return;
      var e = bg[id], r = rows[e.key];
      if (r) {
        var ran = e.since ? " · ran " + clock((at - e.since) / 1000) : "";
        note(r, (e.stopped ? "stopped" : "finished") + ran);
        set(r, "done", (e.b.name || e.b.channel), hm(at), (e.stopped ? "stopped" : "finished") + ran);
        if (r.acts.stop) r.acts.stop.hidden = true;
        r.dropAt = at + KEEP_DONE_MS;
      }
      delete bg[id];
    });
    Object.keys(rows).forEach(function (k) {
      if (k.indexOf("bg:") === 0 && rows[k].dropAt && at > rows[k].dropAt) drop(k);
    });
  }

  function fmt(n) { return Number(n || 0).toLocaleString("en-US"); }
  function paintPalace(stats, ready) {
    var mem = null;
    ((ready && ready.checks) || []).forEach(function (c) { if (c && c.name === "memory") mem = c; });
    if (!stats && !mem) return;
    var r = row("background", "palace"), s = stats || {}, state = "ok", sub;
    var base = stats ? fmt(s.drawers) + " drawers · " + fmt(s.kg_active) + " facts" : "";
    if (mem && mem.ok === false) { state = "bad"; sub = String(mem.detail || "not ready"); }
    else if (s.queue_warn) { state = "warn"; sub = fmt(s.queue_pending) + " writes waiting to be filed"; }
    else if (s.chroma_warn) { state = "warn"; sub = "index " + Math.round(s.chroma_mb || 0) + " MB · " + base; }
    else sub = base + (s.queue_pending ? " · " + fmt(s.queue_pending) + " queued" : "");
    set(r, state, "Palace", "", sub, sub + (base && sub.indexOf(base) === -1 ? "\n" + base : ""));
    if (r.lastSub !== sub) note(r, sub);
    r.lastSub = sub;
    act(r, "open", "Open palace", "Open the memory palace", function () { openDoor("memory", "palace"); });
  }

  function paintVault() {
    var chip = document.getElementById("sigVault");
    if (!chip || !chip.dataset.state) return;
    var r = row("background", "vault"), st = chip.dataset.state;
    var sub = st === "ok" ? "sealed, nothing waiting" : (chip.dataset.text || st);
    set(r, st === "ok" ? "ok" : (st === "bad" ? "bad" : "warn"), "Vault", "", sub, chip.title);
    if (r.lastSub !== sub) note(r, sub);
    r.lastSub = sub;
    act(r, "open", "Open vault", "Open the vault", function () { openDoor("memory", "backup"); });
  }

  // ── listening ─────────────────────────────────────────────────────────────
  function paintAll() {
    var a = S.activity;
    if (a && typeof a === "object") {
      paintHeartbeat(a); paintWake(a); paintBackground(a);
    }
    paintTurn(a && typeof a === "object" ? a : null);
    if (has(S, "approvals")) paintApprovals(S.approvals);
    if (has(S, "adjudicator")) paintJev(S.adjudicator);
    if (has(S, "wakes")) paintWakes(S.wakes);
    if (has(S, "tide") || a) paintDrones(S.tide, a);
    if (has(S, "palace") || has(S, "readiness")) paintPalace(S.palace, S.readiness);
    paintVault();
    quietLanes();
  }

  window.addEventListener("ae:pulse", function (e) {
    var d = e && e.detail;
    if (!d || typeof d !== "object") return;
    var at = Date.now(), k, copy = {};
    for (k in d) if (has(d, k)) { if (d[k] !== S[k]) got[k] = at; copy[k] = d[k]; }
    S = copy;                                  // the pulse merges into one object: keep our own view of it
    if (has(d, "now")) {
      var now = d.now;
      if (now && typeof now === "object" && (now.wait || now.palace)) {
        if (!call || (now.id && call.id !== now.id)) beginCall(now, now.id, Math.max(0, (now.at || 0) - (now.started || 0)));
      } else if (call && (!call.fromTool || Date.now() - call.t0 > 3000)) endCall(null);   // the pulse trails the chat's own events
    }
    try { hearEvent(d.event); } catch (err) {}
    try { paintAll(); } catch (err) {}
    first = false;
  });
  window.addEventListener("ae:tool", function (e) {
    var ev = e && e.detail;
    if (!ev || typeof ev !== "object") return;
    if (ev.type === "tool_start" && (ev.wait || ev.palace)) { beginCall(ev, ev.id || null, 0); call.fromTool = true; }
    else if (ev.type === "tool_done" && call) endCall(ev.palace || null);
  });

  // the clocks tick here; the feed note says when the pulse is not live
  setInterval(function () {
    if (document.hidden) return;
    var lost = window.AE_PULSE_LIVE === false;
    rail.dataset.feed = lost ? "lost" : (window.AE_PULSE_LIVE ? "live" : "waiting");
    var say = lost ? "Live feed lost, reconnecting. What is shown may be old." : "";
    if (feed.textContent !== say) feed.textContent = say;
    try { paintAll(); } catch (err) {}
  }, 1000);
  quietLanes();
})();
