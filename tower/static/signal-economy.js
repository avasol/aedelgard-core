/* THE BRAIN & DRONE PAGE — what the two are, a drone suggestion, and the economy.
 *
 * Mounted by the Brain & Drone door (aedelgard-nav.js, mayaViewConnections)
 * under its three cards. SPEC_brain_drone_page.md section 6.
 *
 *   the guide     words only; each sentence is something the code does today
 *   the suggest   POST /api/drone/suggest, on a click and never before; using the
 *                 pick is a second click, the /drone use command through
 *                 POST /api/commands/run
 *   the economy   GET /api/economy: sums over the Body's own ledgers, read
 *                 without a model call. The dollars are an estimate at Aedelsten
 *                 list prices, and the footnote says so.
 *
 * A signal script (docs/SPEC_signal_convoy.md section 0): one IIFE, no
 * dependencies, its own CSS on the livery tokens, nothing fetched from
 * another host. The chart is inline SVG.
 */
(function () {
  "use strict";

  var SVG = "http://www.w3.org/2000/svg";
  var HIT = "var(--ok, #9fd29a)";   // the cache-hit line; the spend bars take the livery's accent

  var CSS = [
    ".eco{display:flex;flex-direction:column;gap:16px;min-width:0}",
    ".eco .mwc-eyebrow{margin-bottom:8px}",
    ".eco h3{margin:0 0 8px;font-size:15px;font-weight:600;color:var(--ink-strong)}",
    ".eco p{margin:0 0 8px;color:var(--muted);font-size:13px;line-height:1.55}",
    ".eco p b,.eco li b{color:var(--ink-strong);font-weight:600}",
    ".eco code{font-family:var(--mono,ui-monospace,monospace);font-size:12px;color:var(--ink-strong)}",
    ".eco-two{display:grid;grid-template-columns:1fr 1fr;gap:14px}",
    ".eco-steps{margin:0;padding-left:20px;color:var(--muted);font-size:13px;line-height:1.6}",
    ".eco-btn{font:inherit;cursor:pointer;height:32px;padding:0 14px;border-radius:8px;background:transparent;border:1px solid var(--amber);color:var(--amber)}",
    ".eco-btn[disabled]{opacity:.5;cursor:default}",
    ".eco-answer{margin-top:12px}.eco-answer:empty{display:none}",
    ".eco-said{margin:8px 0 0;white-space:pre-wrap;font:inherit;font-size:13px;line-height:1.55;color:var(--ink)}.eco-said:empty{display:none}",
    ".eco-pick{font-size:16px;color:var(--ink-strong);margin:0 0 6px}",
    ".eco-tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}",
    ".eco-tile{min-width:0}",
    ".eco-big{font-size:24px;font-weight:600;color:var(--ink-strong);margin:6px 0 4px;font-variant-numeric:tabular-nums}",
    ".eco-sub{font-size:12px;line-height:1.45;color:var(--muted)}",
    ".eco-legend{display:flex;gap:16px;font-size:12px;color:var(--muted);margin-bottom:6px}",
    ".eco-legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;background:var(--amber)}",
    ".eco-legend i.hit{height:2px;vertical-align:middle;background:" + HIT + "}",
    ".eco-chart{width:100%;height:auto;display:block}",
    ".eco-bar{fill:var(--amber);opacity:.85}.eco-bar:hover{opacity:1}",
    ".eco-line{fill:none;stroke:" + HIT + ";stroke-width:2;stroke-linejoin:round}",
    ".eco-dot{fill:" + HIT + "}",
    ".eco-grid{stroke:rgba(var(--ink-rgb),.1);stroke-width:1}",
    ".eco-axis{fill:var(--muted);font-size:10px;font-variant-numeric:tabular-nums}",
    ".eco-scroll{overflow-x:auto}",
    ".eco table{width:100%;border-collapse:collapse;font-size:12.5px;font-variant-numeric:tabular-nums}",
    ".eco th{text-align:right;font-weight:500;font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);padding:6px 10px;border-bottom:1px solid rgba(var(--ink-rgb),.14);white-space:nowrap}",
    ".eco td{text-align:right;padding:7px 10px;color:var(--ink);border-bottom:1px solid rgba(var(--ink-rgb),.07);white-space:nowrap}",
    ".eco th:first-child,.eco td:first-child{text-align:left;color:var(--ink-strong)}",
    ".eco td.dim{color:var(--muted)}",
    ".eco-basis{font-size:12px;line-height:1.55;color:var(--muted)}",
    "@media (max-width:900px){.eco-tiles{grid-template-columns:1fr 1fr}.eco-two{grid-template-columns:1fr}}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function s(tag, attrs, text) {
    var e = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function card(parent, eyebrow, id) {
    var c = h("div", "mwc-card");
    if (id) c.id = id;
    if (eyebrow) c.appendChild(h("div", "mwc-eyebrow", eyebrow));
    parent.appendChild(c);
    return c;
  }
  // A paragraph from plain strings and [bold] pieces. textContent only.
  function para(parent, parts) {
    var p = h("p");
    parts.forEach(function (part) {
      if (typeof part === "string") p.appendChild(document.createTextNode(part));
      else p.appendChild(h(part[1] || "b", "", part[0]));
    });
    parent.appendChild(p);
    return p;
  }
  function num(v) { return Number(v || 0).toLocaleString("en-US"); }
  function usd(v) {
    return "$" + Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  // Per-call and per-job costs are often under a cent.
  function fine(v) { v = Number(v || 0); return v !== 0 && v < 1 ? "$" + v.toFixed(4) : usd(v); }
  function pct(v) { return Number(v || 0).toFixed(1) + "%"; }
  function count(n, word) { return num(n) + " " + word + (Number(n) === 1 ? "" : "s"); }

  // ── the guide ─────────────────────────────────────────────────────────────
  function guide(root) {
    var c = card(root, "How it fits together", "aeEcoGuide"), two = h("div", "eco-two");
    c.appendChild(two);
    var a = h("div"), b = h("div");
    two.appendChild(a); two.appendChild(b);
    a.appendChild(h("h3", "", "The brain"));
    para(a, ["The brain is the model that answers you. It reads your memory, decides what to do and uses the tools. ",
             "You choose it in the engine block, bottom left; the first card above shows which one is working now."]);
    b.appendChild(h("h3", "", "The worker drone"));
    para(b, ["The worker drone is a second, cheaper model for programming jobs the brain hands over. ",
             "It works alone in a sandboxed copy of the project with no network, and it cannot change the protected tests. ",
             "When it reports back, the brain re-runs the tests and reads the diff; the drone saying it is finished proves nothing."]);
    c.appendChild(h("h3", "", "Attaching a drone"));
    var ol = h("ol", "eco-steps");
    [["Hold a model key. ", "Add one under Keys, in the cog menu. A drone can only be a model you hold a key for."],
     ["Pick the drone. ", "Use the engine block, bottom left, type /drone in the chat, or ask Aedelsten below. Aedelsten is the model catalogue this Body reads prices and rankings from."],
     ["Let it qualify. ", "A drone must pass a short qualification before it is given work. /drone setup runs the check and says what is missing, the sandbox included."]
    ].forEach(function (step) {
      var li = h("li"); li.appendChild(h("b", "", step[0])); li.appendChild(document.createTextNode(step[1])); ol.appendChild(li);
    });
    c.appendChild(ol);
  }

  // ── the suggestion ────────────────────────────────────────────────────────
  function describe(m) { return (m.label || m.id) + (m.price ? " (" + m.price + ")" : ""); }

  function showSuggestion(box, j) {
    box.textContent = "";
    var pick = j.suggestion;
    if (!pick) {
      para(box, [j.reason || "Aedelsten gave no suggestion."]);
    } else {
      box.appendChild(h("p", "eco-pick", "Aedelsten suggests " + (pick.label || pick.id)));
      para(box, [[pick.provider + " · " + pick.id, "code"], pick.price ? " · " + pick.price + " input" : "",
                 pick.tier ? " · " + pick.tier : ""]);
      if (j.is_current) para(box, ["It is already your worker drone."]);
      else {
        para(box, [j.current ? "Your drone now: " + j.current.model + " (" + j.current.source + "). " : "No drone is chosen yet. ",
                   "Nothing has been changed."]);
        useButton(box, pick, j.use_command);
      }
      if ((j.others || []).length) para(box, ["Also ranked: " + j.others.map(describe).join(", ") + "."]);
    }
    if (j.asked) {
      para(box, ["Sent to Aedelsten: task " + j.asked.task + ", feature " + j.asked.features + ", at most $" +
                 j.asked.budget_per_1m + " per 1M input tokens, providers " + (j.asked.providers || []).join(", ") +
                 ". No key and no usage figure."]).className = "eco-sub";
    }
  }

  // Selecting is its own click: the same path as typing /drone use in the chat.
  function useButton(box, pick, command) {
    var b = h("button", "eco-btn", "Use this drone"), said = h("pre", "eco-said");
    b.type = "button"; b.id = "aeEcoUse";
    box.appendChild(b);
    para(box, ["Stores the choice and runs the qualification, which makes a few calls to that model. Same as typing ",
               [command, "code"], " in the chat."]).className = "eco-sub";
    box.appendChild(said);
    b.addEventListener("click", function () {
      b.disabled = true; said.textContent = "Storing the choice and checking the drone…";
      fetch("/api/commands/run", { method: "POST", headers: { "Content-Type": "application/json" },
                                   body: JSON.stringify({ name: "drone", args: "use " + pick.provider + " " + pick.id }) })
        .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then(function (j) { said.textContent = j.text || j.error || "The body gave no answer."; })
        .catch(function () { said.textContent = "The body did not answer. The drone may not have been changed; /drone status says which one is set."; b.disabled = false; });
    });
  }

  function suggest(root) {
    var c = card(root, "Suggest a drone", "aeEcoSuggest");
    para(c, ["Aedelsten ranks coding models by price and ability. This asks it which of the models you hold a key for would make the best worker drone. Asking changes nothing; using the suggestion is a second click."]);
    var b = h("button", "eco-btn", "Ask Aedelsten to suggest a drone from your models"), out = h("div", "eco-answer");
    b.type = "button";
    c.appendChild(b); c.appendChild(out);
    b.addEventListener("click", function () {
      b.disabled = true; out.textContent = "Asking Aedelsten…";
      fetch("/api/drone/suggest", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
        .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then(function (j) { showSuggestion(out, j); })
        .catch(function () { out.textContent = "The body did not answer."; })
        .then(function () { b.disabled = false; });
    });
  }

  // ── the economy ───────────────────────────────────────────────────────────
  function tile(parent, label, big, sub) {
    var t = h("div", "mwc-card eco-tile");
    t.appendChild(h("div", "mwc-eyebrow", label));
    t.appendChild(h("div", "eco-big", big));
    t.appendChild(h("div", "eco-sub", sub));
    parent.appendChild(t);
  }

  // A total that leaves unpriced work out is a floor, and says so.
  function atLeast(v, unpriced) { return (unpriced ? "at least " : "") + usd(v); }

  function tiles(root, e) {
    var p = e.period, b = e.burn, d = e.drone, row = h("div", "eco-tiles");
    root.appendChild(row);
    var missing = (e.models || []).filter(function (m) { return !m.priced; }).map(function (m) { return m.model; });
    tile(row, "Main-brain spend, estimated", atLeast(p.usd, p.unpriced_calls),
         count(p.calls, "call") + " · " + usd(p.usd_per_day) + "/day · " + p.since + " to " + p.until +
         (p.unpriced_calls ? " · not counted: " + count(p.unpriced_calls, "call") + " with no price" +
           (missing.length ? " (" + missing.join(", ") + ")" : "") : ""));
    var against = "No earlier month to compare.";
    if (b.previous_usd_per_day !== null && b.previous_usd_per_day !== undefined) {
      against = (b.change_pct === null ? "" : (b.change_pct < 0 ? "Down " : "Up ") + pct(Math.abs(b.change_pct)) + " on ") +
        b.previous_month + " (" + usd(b.previous_usd_per_day) + "/day)";
    }
    tile(row, "Daily burn, " + b.month, b.usd_per_day === null || b.usd_per_day === undefined ? "No calls" : usd(b.usd_per_day) + "/day", against);
    tile(row, "Saved by the prompt cache", usd(p.saved_usd),
         pct(p.saved_pct) + " of " + usd(p.no_cache_usd) + " without a cache · " + pct(p.cache_hit_pct) + " of the prompt read from cache");
    tile(row, "Worker drone spend", d.jobs && d.unpriced_jobs === d.jobs ? "no price" : atLeast(d.usd, d.unpriced_jobs),
         d.jobs ? count(d.jobs, "job") + " · " + count(d.steps, "step") + " · " + pct(d.pass_pct) + " passed" +
           (d.unpriced_jobs ? " · " + count(d.unpriced_jobs, "job") + " with no price" : "") : "No drone jobs yet.");
  }

  function niceMax(v) {
    if (!(v > 0)) return 1;
    var mag = Math.pow(10, Math.floor(Math.log10(v))), n = v / mag;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * mag;
  }

  function chart(root, weeks) {
    var c = card(root, "Spend by week, and how much of the prompt came from cache");
    var legend = h("div", "eco-legend"), l1 = h("span"), l2 = h("span");
    l1.appendChild(h("i")); l1.appendChild(document.createTextNode("Spend per week (left)"));
    l2.appendChild(h("i", "hit")); l2.appendChild(document.createTextNode("Cache hit rate (right)"));
    legend.appendChild(l1); legend.appendChild(l2); c.appendChild(legend);
    var W = 760, H = 230, L = 48, R = 40, T = 10, B = 26, iw = W - L - R, ih = H - T - B;
    var g = s("svg", { viewBox: "0 0 " + W + " " + H, "class": "eco-chart", id: "aeEcoChart", role: "img",
                       "aria-label": "Weekly spend as bars and cache hit rate as a line" });
    var top = niceMax(Math.max.apply(null, weeks.map(function (w) { return w.usd; })));
    [0, 0.5, 1].forEach(function (f) {
      var y = T + ih - f * ih;
      g.appendChild(s("line", { x1: L, x2: W - R, y1: y, y2: y, "class": "eco-grid" }));
      g.appendChild(s("text", { x: L - 6, y: y + 3, "text-anchor": "end", "class": "eco-axis" }, "$" + num(top * f)));
      g.appendChild(s("text", { x: W - R + 6, y: y + 3, "class": "eco-axis" }, Math.round(f * 100) + "%"));
    });
    var band = iw / weeks.length, bw = Math.min(46, band * 0.62), every = Math.ceil(weeks.length / 13), path = "";
    weeks.forEach(function (w, i) {
      var cx = L + band * (i + 0.5), bh = ih * w.usd / top, hy = T + ih - ih * w.cache_hit_pct / 100;
      var bar = s("rect", { x: cx - bw / 2, y: T + ih - bh, width: bw, height: Math.max(bh, 0), rx: 2, "class": "eco-bar" });
      bar.appendChild(s("title", {}, w.week + " (from " + w.start + "): " + usd(w.usd) + ", " + count(w.calls, "call") +
                                     ", " + pct(w.cache_hit_pct) + " from cache"));
      g.appendChild(bar);
      path += (i ? " L" : "M") + cx.toFixed(1) + " " + hy.toFixed(1);
      g.appendChild(s("circle", { cx: cx, cy: hy, r: 2.5, "class": "eco-dot" }));
      if (i % every === 0) g.appendChild(s("text", { x: cx, y: H - 8, "text-anchor": "middle", "class": "eco-axis" }, w.week.slice(5)));
    });
    g.appendChild(s("path", { d: path, "class": "eco-line" }));
    c.appendChild(g);
  }

  function table(root, eyebrow, heads, rows) {
    var c = card(root, eyebrow), wrap = h("div", "eco-scroll"), t = h("table"), hr = h("tr");
    heads.forEach(function (x) { hr.appendChild(h("th", "", x)); });
    var thead = h("thead"), tbody = h("tbody");
    thead.appendChild(hr); t.appendChild(thead); t.appendChild(tbody);
    rows.forEach(function (cells) {
      var tr = h("tr");
      cells.forEach(function (x) { tr.appendChild(h("td", x === "no price" ? "dim" : "", x)); });
      tbody.appendChild(tr);
    });
    wrap.appendChild(t); c.appendChild(wrap);
    return c;
  }

  function tally(counts) {
    return Object.keys(counts || {}).sort(function (a, b) { return counts[b] - counts[a]; })
      .map(function (k) { return k + " " + num(counts[k]); }).join(", ");
  }

  // ── the scar tissue ───────────────────────────────────────────────────────
  // Gates earned from repeated wounds. The card names the tissue's size, what
  // it caught, and how fast its influence fades; a scar that never fires is
  // proposed for the palace, one that fires too often for a graft.
  function weight(v) { return Number(v || 0).toFixed(2); }

  function scarTable(parent, heads, rows) {
    var wrap = h("div", "eco-scroll"), t = h("table"), hr = h("tr");
    heads.forEach(function (x) { hr.appendChild(h("th", "", x)); });
    var thead = h("thead"), tbody = h("tbody");
    thead.appendChild(hr); t.appendChild(thead); t.appendChild(tbody);
    rows.forEach(function (cells) {
      var tr = h("tr");
      cells.forEach(function (x) { tr.appendChild(h("td", "", x)); });
      tbody.appendChild(tr);
    });
    wrap.appendChild(t); parent.appendChild(wrap);
    return parent;
  }

  function scarTissue(root, e) {
    var sc = e.scars;
    if (!sc) return false;
    var active = Number(sc.active_count || 0), fires = Number(sc.fires_total || 0);
    if (!active && !fires) return false;   // empty tissue renders nothing
    var cap = Number(sc.cap || 0), rows = sc.scars || [];
    var c = card(root, "Scar Tissue");
    para(c, ["Scar tissue is the standing gates a mind earns from repeated wounds. ",
             [num(active) + "/" + num(cap), "b"], " scars are active, ",
             [num(fires), "b"], " total activations, ",
             [num(sc.denied_total), "b"], " prevented faults, and ",
             [num(sc.fires_7d), "b"], " activations in the last 7 days."]);
    para(c, ["Each scar's influence decays on a ",
             [num(sc.half_life_days) + "-day half-life", "b"],
             ": weight halves every " + num(sc.half_life_days) +
             " days without a firing, so a stale gate fades before it hardens into superstition."]);
    var proposals = sc.proposals || {};
    var graft = proposals.graft || [], retire = proposals.retire || [];
    if (graft.length) {
      para(c, [["Graft", "b"], " proposal: " + graft.join(", ") + " crossed " +
               num(sc.graft_threshold_7d) + " firings in the last 7 days; the gate says don't, a companion skill should say how."]);
    }
    if (retire.length) {
      para(c, [["Palace retirement", "b"], " proposal: " + retire.join(", ") + " has not fired for " +
               num(sc.retire_threshold_days) + " days; retire it to the palace with history kept."]);
    }
    var unchecked = rows.filter(function (s) { return s.checked === false; }).length;
    if (unchecked) {
      para(c, [[num(unchecked), "b"], unchecked === 1 ? " scar has" : " scars have",
               " no check attached, so it can never fire; its silence is not counted against it. ",
               "Whether your corrections stopped after each scar is shown under Knowledge › Scars & Grafts."]);
    }
    if (rows.length) {
      scarTable(c, ["Scar", "Corridor", "7d", "Total", "Prevented", "Half-life", "Status"],
        rows.map(function (s) {
          var status = s.proposal === "graft" ? "Graft"
            : s.proposal === "retire" ? "Retire" : s.checked === false ? "No check" : "Holding";
          return [s.id, s.corridor || "—", num(s.fires_7d), num(s.fires_total), num(s.denied_total),
                  weight(s.half_life_weight) + " · " + num(s.days_since_activity) + "d", status];
        }));
    }
    return true;
  }

  function basis(root, e) {
    var p = e.period, text = "Dollars are an estimate: the tokens this Body's ledger recorded, at Aedelsten list prices" +
      (e.basis.catalogue_updated_at ? " as of " + String(e.basis.catalogue_updated_at).slice(0, 10) : "") +
      ". They are not a bill, and today's prices are applied to earlier calls.";
    if (p.unpriced_calls) text += " " + count(p.unpriced_calls, "call") + " had no price in the catalogue, so the totals are floors: what " + (p.unpriced_calls === 1 ? "it" : "they") + " cost is not in them.";
    if (p.subscription_calls) text += " " + count(p.subscription_calls, "call") + " went through the Aedelgard subscription, which is not billed per token.";
    text += " Drone spend is what the drone room recorded per job; it is shown apart from the main-brain figure and not added to it." +
      " Read from memory/cost_ledger.jsonl, aedelsten-catalogue.json, drone/ledger.jsonl and memory/adjudicator, with no model call.";
    if (e.scars) text += " Scar telemetry is read from config/SCARS.md and the adjudicator's scar_predicate rows, with no model call.";
    text += " Not shown: " + (e.not_shown || []).join(" ");
    var b = h("p", "eco-basis", text); b.id = "aeEcoBasis";
    root.appendChild(b);
  }

  function economy(root, e) {
    root.textContent = "";
    if (e.empty) {
      card(root, "Economy").appendChild(h("p", "", "No calls are recorded on this Body yet. The figures appear here after the first conversation."));
    } else {
      tiles(root, e);
      if (e.weeks.length) chart(root, e.weeks);
      table(root, "By month", ["Month", "Days", "Calls", "Spend", "$/day", "$/call", "Without cache", "Saved", "Cache hit"],
            e.months.map(function (m) {
              return [m.month, num(m.days), num(m.calls), atLeast(m.usd, m.unpriced_calls), usd(m.usd_per_day), fine(m.usd_per_call),
                      usd(m.no_cache_usd), usd(m.saved_usd) + " (" + pct(m.saved_pct) + ")", pct(m.cache_hit_pct)];
            }));
      table(root, "By model", ["Model", "Active", "Calls", "Spend", "$/call", "Cache hit", "Saved"],
            e.models.map(function (m) {
              var span = m.first === m.last ? m.first : m.first + " to " + m.last;
              return m.priced ? [m.model, span, num(m.calls), usd(m.usd), fine(m.usd_per_call), pct(m.cache_hit_pct), usd(m.saved_usd)]
                              : [m.model, span, num(m.calls), "no price", "no price", pct(m.cache_hit_pct), "no price"];
            }));
    }
    var d = e.drone;
    if (d.jobs) {
      var dc = table(root, "Worker drones, all recorded jobs", ["Drone model", "Jobs", "Passed", "Spend", "$/job", "Steps"],
                     d.models.map(function (m) {
                       var none = m.unpriced_jobs === m.jobs;
                       return [m.model, num(m.jobs), pct(m.pass_pct), none ? "no price" : atLeast(m.usd, m.unpriced_jobs),
                               none ? "no price" : fine(m.usd_per_job), num(m.steps)];
                     }));
      dc.appendChild(h("p", "eco-sub", "By venue: " + d.venues.map(function (v) {
        return v.venue + " " + count(v.jobs, "job") + ", " + usd(v.usd) + " (" + fine(v.usd_per_job) + " each)";
      }).join(" · ") + ". Passed is counted over jobs that finished."));
    }
    var a = e.adjudicator;
    if (a) {
      var ac = card(root, "Security Adjudicator");
      ac.appendChild(h("p", "", count(a.evaluations, "evaluation") + " over " + count(a.days, "day") + ", " + a.since + " to " + a.until + "."));
      ac.appendChild(h("p", "eco-sub", "By mode: " + tally(a.modes) + ". By tier: " + tally(a.tiers) + "."));
    }
    scarTissue(root, e);
    if (!e.empty || d.jobs || a || e.scars) basis(root, e);
  }

  function mount(host) {
    if (!host) return;
    if (!document.getElementById("aeEcoCss")) {
      var st = h("style"); st.id = "aeEcoCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    var root = h("div", "eco");
    host.appendChild(root);
    guide(root);
    suggest(root);
    var view = h("div", "eco"); view.id = "aeEcoView";
    view.appendChild(h("p", "mwc-note", "Reading the ledgers…"));
    root.appendChild(view);
    fetch("/api/economy")
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (e) { economy(view, e); })
      .catch(function () { view.textContent = "The body did not answer."; });
  }

  window.AeEconomyMount = mount;
})();
