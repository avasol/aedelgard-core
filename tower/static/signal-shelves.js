/* SHELVES — practices the person reads, ticks and bounds, on the Memory pillar.
 *
 * Mounted by the Routines door (aedelgard-nav.js, door "routines"), under the heartbeat.
 *
 *   the read    GET  /api/practices         every shelf, each practice's whole
 *               file, its flags, its tick, this month's spend, the run log
 *   the tick    POST /api/practices/tick    {id, ticked, hash}: a tick names the
 *               exact text shown here; a stale one is refused and re-read
 *   run now     POST /api/practices/run     {id}: a ticked practice, inside its flags
 *
 * Nothing runs until it is ticked; a practice whose text changed since its tick
 * waits to be read again. See harness/practices.py.
 *
 * A signal script (docs/SPEC_signal_convoy.md section 0): one IIFE, no
 * dependencies, its own CSS on the livery tokens, nothing fetched from
 * another host.
 */
(function () {
  "use strict";

  var HUE = { steward: "var(--amber)", dreamer: "var(--ok, #9fd29a)" };
  var DAYNAME = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };
  var RESULTS = { log: "the run log", palace: "the palace", diary: "the diary" };

  var CSS = [
    ".sh{display:flex;flex-direction:column;gap:18px;min-width:0}",
    ".sh p{margin:0 0 8px;color:var(--muted);font-size:13px;line-height:1.55}",
    ".sh-lede{max-width:74ch}",
    ".sh-shelf{border-top:2px solid var(--sh-hue)}",
    ".sh-shelf h3{margin:0;font-size:17px;font-weight:600;color:var(--ink-strong)}",
    ".sh-tag{font-size:12px;color:var(--muted);margin:2px 0 12px}",
    ".sh-pr{border:1px solid rgba(var(--ink-rgb),.14);border-radius:10px;padding:12px 14px;margin-top:10px}",
    ".sh-pr.on{border-color:var(--sh-hue)}",
    ".sh-top{display:flex;align-items:flex-start;gap:12px}",
    ".sh-tick{flex:none;width:20px;height:20px;margin:2px 0 0;accent-color:var(--sh-hue);cursor:pointer}",
    ".sh-tick[disabled]{cursor:default;opacity:.5}",
    ".sh-name{font-size:15px;font-weight:600;color:var(--ink-strong)}",
    ".sh-what{font-size:13px;color:var(--ink);margin-top:2px}",
    ".sh-run{margin-left:auto;font:inherit;font-size:12.5px;cursor:pointer;height:30px;padding:0 12px;border-radius:8px;background:transparent;border:1px solid var(--sh-hue);color:var(--sh-hue)}",
    ".sh-flags{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:8px 16px;margin:12px 0 0 32px}",
    ".sh-flag b{display:block;font-size:10.5px;font-weight:500;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}",
    ".sh-flag span{font-size:13px;color:var(--ink);font-variant-numeric:tabular-nums}",
    ".sh .sh-warn{margin:10px 0 0 32px;font-size:12.5px;color:var(--amber)}",
    ".sh .sh-last{margin:10px 0 0 32px;font-size:12px;color:var(--muted)}",
    ".sh details{margin:10px 0 0 32px}",
    ".sh summary{cursor:pointer;font-size:12.5px;color:var(--muted)}",
    ".sh pre{margin:8px 0 0;padding:10px 12px;border-radius:8px;border:1px solid rgba(var(--ink-rgb),.14);white-space:pre-wrap;font-family:var(--mono,ui-monospace,monospace);font-size:12px;line-height:1.5;color:var(--ink);max-height:360px;overflow:auto}",
    ".sh-log{width:100%;border-collapse:collapse;font-size:12.5px}",
    ".sh-log td{padding:6px 8px;border-top:1px solid rgba(var(--ink-rgb),.1);color:var(--ink);vertical-align:top}",
    ".sh-log td:first-child{color:var(--muted);white-space:nowrap;font-variant-numeric:tabular-nums}",
    ".sh-foot{font-size:12px;line-height:1.55;color:var(--muted)}",
    ".sh-foot code{font-family:var(--mono,ui-monospace,monospace)}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function usd(v) { return "$" + (Number(v) || 0).toFixed(2); }
  function days(list) {
    if (!list || !list.length) return "never";
    if (list.length === 7) return "every day";
    if (list.join() === "mon,tue,wed,thu,fri") return "workdays";
    return list.map(function (d) { return DAYNAME[d] || d; }).join(", ");
  }
  function when(iso) { return String(iso || "").replace("T", " ").slice(0, 16); }
  function post(url, body) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); });
  }
  function flag(label, value) {
    var f = h("div", "sh-flag");
    f.appendChild(h("b", null, label));
    f.appendChild(h("span", null, value));
    return f;
  }

  function practiceCard(p, redraw, say) {
    var card = h("div", "sh-pr" + (p.tick === "ticked" ? " on" : ""));
    card.dataset.practice = p.id;
    var top = h("div", "sh-top");
    var box = h("input", "sh-tick");
    box.type = "checkbox";
    box.checked = p.tick === "ticked";
    box.disabled = p.tick !== "ticked" && p.problems.length > 0;
    box.setAttribute("aria-label", "Tick " + p.title);
    box.addEventListener("change", function () {
      box.disabled = true;
      post("/api/practices/tick", { id: p.id, ticked: box.checked, hash: p.hash }).then(function (r) {
        if (!r.ok) say(r.body.error || "The tick was refused.");
        redraw(r.ok ? r.body : null);
      });
    });
    top.appendChild(box);
    var words = h("div");
    words.appendChild(h("div", "sh-name", p.title));
    if (p.what) words.appendChild(h("div", "sh-what", p.what));
    top.appendChild(words);
    if (p.tick === "ticked") {
      var run = h("button", "sh-run", "Run now");
      run.type = "button";
      run.addEventListener("click", function () {
        run.disabled = true;
        post("/api/practices/run", { id: p.id }).then(function (r) {
          say(r.ok ? "Started. The run log shows it when it ends." : (r.body.error || "It did not start."));
          setTimeout(function () { redraw(null); }, 1500);
        });
      });
      top.appendChild(run);
    }
    card.appendChild(top);

    var flags = h("div", "sh-flags");
    flags.appendChild(flag("When", (p.times.join(", ") || "no time") + " · " + days(p.days)));
    flags.appendChild(flag("Runs on", p.runs_on));
    flags.appendChild(flag("Tier", p.tier + " · never asks you"));
    flags.appendChild(flag("Model", p.model || "the brain's own"));
    flags.appendChild(flag("Spend this month", p.spend_cap_usd_month ? usd(p.usd_this_month) + " of " + usd(p.spend_cap_usd_month) : "no cap: never runs"));
    flags.appendChild(flag("Results go to", RESULTS[p.results] || p.results));
    flags.appendChild(flag("Voice", p.persona === "steward" ? "the Steward's office" : "the mind's own"));
    if (p.objective) flags.appendChild(flag("Answers", p.objective));
    if (p.touches) flags.appendChild(flag("May touch", p.touches));
    card.appendChild(flags);

    if (p.tick === "changed") card.appendChild(h("p", "sh-warn", "Changed since you ticked it, so it will not run. Read it again below, then tick."));
    p.problems.forEach(function (msg) { card.appendChild(h("p", "sh-warn", msg)); });
    if (p.last) {
      card.appendChild(h("p", "sh-last", "Last: " + when(p.last.at) + " · " + p.last.outcome
        + (p.last.usd ? " · " + usd(p.last.usd) : "") + (p.last.note ? " · " + p.last.note : "")));
    }
    var read = h("details");
    read.appendChild(h("summary", null, "Read the whole practice (" + (p.source === "mine" ? "your own file" : "from " + p.source) + ")"));
    read.appendChild(h("pre", null, p.text));
    card.appendChild(read);
    return card;
  }

  function draw(root, data, redraw) {
    root.textContent = "";
    var wrap = h("div", "sh");
    var lede = h("p", "sh-lede", "Practices are small Markdown files on this drive: the flags at the top are the boundaries, the text below is the brief. Nothing here runs until you tick it, and a tick holds only for the text you read. Every run is in the log below, with what it cost.");
    wrap.appendChild(lede);
    var note = h("p", "sh-warn");
    note.hidden = true;
    note.setAttribute("role", "status");
    function say(msg) { note.textContent = msg; note.hidden = !msg; }
    wrap.appendChild(note);

    (data.shelves || []).forEach(function (shelf) {
      var sec = h("section", "mwc-card sh-shelf");
      sec.style.setProperty("--sh-hue", HUE[shelf.id] || "var(--muted)");
      sec.dataset.shelf = shelf.id;
      sec.appendChild(h("h3", null, shelf.title));
      if (shelf.tag) sec.appendChild(h("div", "sh-tag", shelf.tag));
      shelf.practices.forEach(function (p) { sec.appendChild(practiceCard(p, redraw, say)); });
      wrap.appendChild(sec);
    });
    if (!(data.shelves || []).length) wrap.appendChild(h("p", null, "No practices on this body yet."));

    var logCard = h("section", "mwc-card");
    logCard.appendChild(h("h3", null, "Run log"));
    var runs = data.runs || [], titles = {};
    (data.shelves || []).forEach(function (shelf) {
      shelf.practices.forEach(function (p) { titles[p.id] = shelf.title.replace(/^The /, "") + " · " + p.title; });
    });
    if (!runs.length) logCard.appendChild(h("p", null, "Nothing has run yet."));
    else {
      var table = h("table", "sh-log");
      runs.forEach(function (r) {
        var tr = h("tr");
        tr.appendChild(h("td", null, when(r.at)));
        tr.appendChild(h("td", null, titles[r.id] || r.id));
        tr.appendChild(h("td", null, r.outcome + (r.usd ? " · " + usd(r.usd) : "")));
        tr.appendChild(h("td", null, [r.note, r.said].filter(Boolean).join(" · ")));
        table.appendChild(tr);
      });
      logCard.appendChild(table);
    }
    wrap.appendChild(logCard);

    var foot = h("p", "sh-foot");
    foot.appendChild(document.createTextNode("Your own practices: put a .md file in "));
    foot.appendChild(h("code", null, (data.own_folder || "practices") + "/<shelf>/"));
    foot.appendChild(document.createTextNode(", with the same flags as the ones above. It appears here unticked."));
    wrap.appendChild(foot);
    root.appendChild(wrap);
  }

  function mount(root) {
    if (!document.getElementById("shelvesCss")) {
      var st = h("style");
      st.id = "shelvesCss";
      st.textContent = CSS;
      document.head.appendChild(st);
    }
    function redraw(data) {
      if (data) { draw(root, data, redraw); return; }
      fetch("/api/practices").then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
        if (d) draw(root, d, redraw);
        else { root.textContent = ""; root.appendChild(h("p", "mwc-note", "The shelves could not be read from the body.")); }
      });
    }
    redraw(null);
  }

  window.AeShelvesMount = mount;
})();
