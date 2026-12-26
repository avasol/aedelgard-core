/* SCAR MOMENTS: when a scar happens, the chat shows it.
 *
 * Its life, drawn by the harness, never by the mind:
 *   - A REMEMBRANCE. When a scar's predicate fires on a command (harness/
 *     scar_predicates.py, written to the adjudicator trail), a card tinted
 *     with the livery's red joins the turn's steps: the scar's own words, what
 *     its check did to the command, and a link to the scar.
 *   - A NEW SCAR. When the mind promotes a scar this page has not seen, a short
 *     "scar earned" moment rises in the corner and a card joins the turn. Its
 *     link opens Knowledge > Scars & Grafts on that scar, where the person
 *     blesses or dismisses the skill drafted from it, or asks the mind to retire it.
 *
 *   - AMENDED, RETIRED, SKILL DRAFTED. A card in the turn, and no corner moment:
 *     new words are not a new scar.
 *
 * Fed by GET /api/scars/moments?since= (tower/app_scars.py). It asks after each
 * finished tool in a turn, when the page comes back into view, and every two
 * minutes while visible. The scars already known are kept in localStorage, so
 * a first visit greets nothing. A link to #scar=S007 opens that scar.
 * Motion is off under prefers-reduced-motion. Text only ever lands as text.
 */
(function () {
  "use strict";

  var SEEN_KEY = "ae.scarMoments.seen";
  var TOAST_MS = 14000;
  var CSS = [
    ".scm-mem{position:relative;margin:.4rem 0;padding:.6rem .8rem .65rem 1rem;border:1px solid rgba(var(--bad-rgb,217,138,138),.38);border-radius:8px;",
    "background:linear-gradient(90deg,rgba(var(--bad-rgb,217,138,138),.13),rgba(var(--bad-rgb,217,138,138),.04) 60%);color:var(--ink);font-size:13px;line-height:1.5;min-width:0}",
    ".scm-mem::before{content:'';position:absolute;left:0;top:7px;bottom:7px;width:3px;border-radius:2px;background:var(--bad,#d98a8a)}",
    ".scm-eye{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:10.5px;letter-spacing:.12em;text-transform:uppercase;color:var(--bad,#d98a8a);margin-bottom:3px}",
    ".scm-eye svg{width:14px;height:14px;flex:none}",
    ".scm-eye .scm-id{font-family:var(--mono,ui-monospace,monospace);letter-spacing:.04em}",
    ".scm-eye .scm-head{color:var(--muted);letter-spacing:.06em;text-transform:none}",
    ".scm-text{color:var(--ink-strong,var(--ink));font-style:italic;overflow-wrap:anywhere}",
    ".scm-foot{margin-top:4px;color:var(--muted);font-size:12px;overflow-wrap:anywhere}",
    ".scm-foot code{font-family:var(--mono,ui-monospace,monospace);font-size:11.5px;color:var(--ink);background:rgba(var(--bad-rgb,217,138,138),.1);padding:0 4px;border-radius:4px}",
    ".scm-mem a.scm-go,#scmToast a.scm-go{color:var(--bad,#d98a8a)}",
    ".scm-go{display:inline-block;margin-top:5px;color:var(--bad,#d98a8a);font-size:12px;text-decoration:none;border-bottom:1px solid rgba(var(--bad-rgb,217,138,138),.45)}",
    ".scm-go:hover{border-bottom-color:var(--bad,#d98a8a)}",
    ".scm-mem.earned{border-color:rgba(var(--bad-rgb,217,138,138),.6)}",
    "#scmToast{position:fixed;top:68px;right:18px;z-index:9000;width:min(360px,calc(100vw - 36px));display:flex;gap:12px;align-items:flex-start;padding:14px 14px 14px 12px;",
    "border-radius:12px;border:1px solid rgba(var(--bad-rgb,217,138,138),.65);background:var(--surface-1,#1b1814);color:var(--ink);",
    "box-shadow:0 10px 32px rgba(0,0,0,.45),0 0 0 1px rgba(var(--bad-rgb,217,138,138),.15),0 0 28px rgba(var(--bad-rgb,217,138,138),.28);overflow:hidden;",
    "animation:scmIn .55s cubic-bezier(.2,1.3,.4,1) both}",
    "#scmToast.out{animation:scmOut .35s ease-in both}",
    "#scmToast::after{content:'';position:absolute;inset:0;background:linear-gradient(105deg,transparent 35%,rgba(var(--bad-rgb,217,138,138),.22) 50%,transparent 65%);transform:translateX(-100%);animation:scmShine 1.1s .35s ease-out both;pointer-events:none}",
    "#scmToast .scm-sigil{flex:none;width:44px;height:44px;border-radius:10px;display:grid;place-items:center;background:rgba(var(--bad-rgb,217,138,138),.12);border:1px solid rgba(var(--bad-rgb,217,138,138),.5);animation:scmPulse 1.6s .2s ease-out 2}",
    "#scmToast .scm-sigil svg{width:28px;height:28px}",
    "#scmToast .scm-sigil path.cut{stroke-dasharray:40;stroke-dashoffset:40;animation:scmCut .5s .3s ease-out forwards}",
    "#scmToast .scm-eye{margin-bottom:2px}",
    "#scmToast .scm-title{font-weight:600;color:var(--ink-strong,var(--ink));font-size:14px}",
    "#scmToast .scm-text{font-size:12.5px;margin-top:2px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}",
    "#scmToast .scm-x{position:absolute;top:6px;right:8px;background:none;border:0;color:var(--muted);font:inherit;font-size:16px;line-height:1;cursor:pointer;padding:2px 4px}",
    "#scmToast .scm-x:hover{color:var(--ink)}",
    "#scars .scm-focus{outline:2px solid var(--bad,#d98a8a);outline-offset:4px;border-radius:6px;animation:scmPulse 1.6s ease-out 2}",
    "@keyframes scmIn{from{opacity:0;transform:translateY(-14px) scale(.92)}to{opacity:1;transform:none}}",
    "@keyframes scmOut{to{opacity:0;transform:translateY(-8px) scale(.97)}}",
    "@keyframes scmShine{to{transform:translateX(100%)}}",
    "@keyframes scmCut{to{stroke-dashoffset:0}}",
    "@keyframes scmPulse{0%{box-shadow:0 0 0 0 rgba(var(--bad-rgb,217,138,138),.55)}100%{box-shadow:0 0 0 14px rgba(var(--bad-rgb,217,138,138),0)}}",
    "@media (prefers-reduced-motion:reduce){#scmToast,#scmToast.out,#scmToast::after,#scmToast .scm-sigil,#scars .scm-focus{animation:none}",
    "#scmToast::after{display:none}#scmToast .scm-sigil path.cut{animation:none;stroke-dashoffset:0}}"
  ].join("");

  var SVG = "http://www.w3.org/2000/svg";
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var since = null, known = {}, shownFires = {}, seen = null, queue = [], toastOn = false, asking = 0, lastTool = 0;

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function style() {
    if (document.getElementById("scmStyle")) return;
    var st = document.createElement("style"); st.id = "scmStyle"; st.textContent = CSS; document.head.appendChild(st);
  }
  // A scar mark: a shield with a cut across it.
  function sigil() {
    var s = document.createElementNS(SVG, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("aria-hidden", "true");
    s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "1.7"); s.setAttribute("stroke-linecap", "round");
    var shield = document.createElementNS(SVG, "path");
    shield.setAttribute("d", "M12 2.8 4.5 5.6v5.6c0 4.6 3.1 8.4 7.5 10 4.4-1.6 7.5-5.4 7.5-10V5.6z");
    var cut = document.createElementNS(SVG, "path");
    cut.setAttribute("class", "cut"); cut.setAttribute("d", "M8 8.5 16 15.5");
    s.appendChild(shield); s.appendChild(cut);
    return s;
  }
  function key(s) { return s.id + "|" + s.text; }
  function loadSeen() {
    try { var v = JSON.parse(localStorage.getItem(SEEN_KEY) || "null"); return Array.isArray(v) ? v : null; }
    catch (e) { return null; }
  }
  function saveSeen() { try { localStorage.setItem(SEEN_KEY, JSON.stringify(seen)); } catch (e) { /* private mode */ } }
  function href(id) { return window.location.pathname + "#scar=" + encodeURIComponent(id); }

  function goLink(id, text) {
    var a = h("a", "scm-go", text); a.href = href(id); a.dataset.scar = id;
    return a;
  }
  function eyebrow(label, s, id) {
    var eye = h("div", "scm-eye"); eye.appendChild(sigil());
    eye.appendChild(h("span", "", label + " ·"));
    eye.appendChild(h("span", "scm-id", id));
    if (s && s.corridor) eye.appendChild(h("span", "scm-head", "earned under " + s.corridor));
    return eye;
  }
  function turnSteps() {
    var all = document.querySelectorAll("#thread .steps");
    return all.length ? all[all.length - 1] : null;
  }
  function addToTurn(card) {
    var steps = turnSteps();
    if (!steps || Date.now() - lastTool > 120000) return;   // only into a turn that is happening, never an old reply
    steps.appendChild(card);
    var sc = document.getElementById("scroll");
    if (sc) sc.scrollTop = sc.scrollHeight;
  }

  // ── a remembrance: a scar's check fired on a command ──
  function remembrance(f) {
    var s = known[f.scar_id] || null, id = f.scar_id || "scar";
    var card = h("div", "scm-mem"); card.dataset.scar = id; card.dataset.event = "fired"; card.setAttribute("role", "note");
    card.setAttribute("aria-label", "Remembered scar " + id);
    card.appendChild(eyebrow("Remembered", s, id));
    card.appendChild(h("div", "scm-text", s ? s.text : (f.name || "A scar's check failed.")));
    var foot = h("div", "scm-foot");
    foot.appendChild(document.createTextNode(f.denied ? "Its check stopped this command before it ran: "
      : "Its check failed on this command. The gate only watches here, so the command ran: "));
    foot.appendChild(h("code", "", f.command || "(command not kept)"));
    card.appendChild(foot);
    if (s) card.appendChild(goLink(id, "Open the scar"));
    addToTurn(card);
  }

  // ── a new scar: the moment, and its card in the turn ──
  function earned(s) {
    var card = h("div", "scm-mem earned"); card.dataset.scar = s.id; card.dataset.event = "earned"; card.setAttribute("role", "note");
    card.setAttribute("aria-label", "New scar " + s.id);
    card.appendChild(eyebrow("Scar earned", s, s.id));
    card.appendChild(h("div", "scm-text", s.text));
    card.appendChild(h("div", "scm-foot", s.draft ? "Its skill draft waits for your judgment."
      : "It rides every reply from now on. Judge whether it earns its place."));
    card.appendChild(goLink(s.id, "Judge it here"));
    addToTurn(card);
    queue.push(s);
    nextToast();
  }

  // ── what else happens to a scar: its words change, it is retired, a skill is drafted ──
  function changed(event, label, s, foot, link) {
    var card = h("div", "scm-mem"); card.dataset.scar = s.id; card.dataset.event = event; card.setAttribute("role", "note");
    card.setAttribute("aria-label", label + " " + s.id);
    card.appendChild(eyebrow(label, s, s.id));
    card.appendChild(h("div", "scm-text", s.text));
    card.appendChild(h("div", "scm-foot", foot));
    if (link) card.appendChild(goLink(s.id, link));
    addToTurn(card);
  }

  function nextToast() {
    if (toastOn || !queue.length) return;
    var s = queue.shift(), t = h("div"), hideT = 0;
    toastOn = true;
    t.id = "scmToast"; t.setAttribute("role", "status"); t.setAttribute("aria-live", "polite"); t.dataset.scar = s.id;
    var sig = h("div", "scm-sigil"); sig.style.color = "var(--bad,#d98a8a)"; sig.appendChild(sigil()); t.appendChild(sig);
    var body = h("div"); body.style.minWidth = "0"; t.appendChild(body);
    var eye = h("div", "scm-eye", "New scar earned"); body.appendChild(eye);
    body.appendChild(h("div", "scm-title", s.id + " is waiting to be judged"));
    body.appendChild(h("div", "scm-text", s.text));
    body.appendChild(goLink(s.id, "Judge it here"));
    var x = h("button", "scm-x", "×"); x.type = "button"; x.setAttribute("aria-label", "Dismiss"); t.appendChild(x);
    document.body.appendChild(t);
    function close() {
      clearTimeout(hideT);
      if (!t.parentNode) return;
      var gone = function () { if (t.parentNode) t.parentNode.removeChild(t); toastOn = false; nextToast(); };
      if (reduced) gone();
      else { t.classList.add("out"); setTimeout(gone, 360); }
    }
    function arm() { clearTimeout(hideT); hideT = setTimeout(close, TOAST_MS); }
    x.addEventListener("click", close);
    t.addEventListener("click", function (e) { if (e.target.closest(".scm-go")) close(); });
    t.addEventListener("mouseenter", function () { clearTimeout(hideT); });
    t.addEventListener("mouseleave", arm);
    t.addEventListener("focusin", function () { clearTimeout(hideT); });
    arm();
  }

  // ── open a scar where it is judged: Knowledge > Scars & Grafts ──
  function openScar(id) {
    var tab = document.querySelector("#triadTabs [data-pillar='knowledge']");
    var door = document.querySelector("#mayaSidebar [data-door='scars']");
    if (!tab || !door) { window.location.href = "/scars"; return; }
    if (window.AeScars && window.AeScars.want) window.AeScars.want(id);   // the review opens on it too
    tab.click(); door.click();
    var s = known[id], tries = 0;
    (function look() {
      var scar = document.querySelector("#scars .sc-scar[data-scar='" + CSS_ESC(id) + "']");
      if (!scar) { if (++tries < 40) setTimeout(look, 100); return; }
      var draft = s && s.draft ? document.querySelector("#scars .sc-draft[data-slug='" + CSS_ESC(s.draft) + "']") : null;
      // one ring at a time: a scar opened before must not keep its outline
      [].forEach.call(document.querySelectorAll("#scars .scm-focus"), function (el) { el.classList.remove("scm-focus"); });
      [scar, draft].forEach(function (el) { if (el) el.classList.add("scm-focus"); });
      (draft || scar).scrollIntoView({ block: "center", behavior: reduced ? "auto" : "smooth" });
    })();
  }
  function CSS_ESC(v) { return window.CSS && window.CSS.escape ? window.CSS.escape(v) : String(v).replace(/["'\\\]]/g, "\\$&"); }
  function fromHash() {
    var m = /^#scar=([A-Za-z]\d{3})$/.exec(window.location.hash || "");
    if (m) openScar(decodeURIComponent(m[1]));
  }

  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("a.scm-go");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    try { history.replaceState(null, "", a.getAttribute("href")); } catch (err) { /* file: or sandboxed */ }
    openScar(a.dataset.scar);
  });

  // ── ask the body what happened ──
  function ask() {
    return fetch("/api/scars/moments" + (since ? "?since=" + encodeURIComponent(since) : ""), { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !Array.isArray(d.scars)) return;   // an older body: nothing to compare against
        // A transient read (scars_ok === false): the list is not the truth, so
        // compare nothing, greet nothing, prune nothing. An older body omits the
        // key and is trusted, as before.
        if (d.scars_ok === false) return;
        var first = since === null;
        var before = known, news = false;
        since = d.now || since;
        known = {};
        (d.scars || []).forEach(function (s) { known[s.id] = s; });
        if (seen === null) seen = loadSeen();
        if (seen === null) { seen = (d.scars || []).map(key); saveSeen(); }   // a first visit greets nothing
        else {
          var words = {};                        // the words this page last knew, by id
          seen.forEach(function (k) { var i = k.indexOf("|"); words[k.slice(0, i)] = k.slice(i + 1); });
          (d.scars || []).forEach(function (s) {
            var was = before[s.id];
            if (was && !was.draft && s.draft) { news = true; changed("drafted", "Skill drafted", s, "It does nothing until you bless it.", "Read the draft"); }
            if (seen.indexOf(key(s)) >= 0) return;
            seen.push(key(s)); news = true;
            if (words[s.id] === undefined) earned(s);
            else changed("amended", "Scar amended", s, "Before: " + words[s.id], "Judge it here");
          });
          Object.keys(words).forEach(function (id) {
            if (known[id]) return;
            news = true; changed("retired", "Scar retired", { id: id, text: words[id] }, "It no longer rides the replies.");
          });
          seen = seen.filter(function (k) { return (d.scars || []).some(function (s) { return key(s) === k; }); });
          saveSeen();   // a retired scar is forgotten here, so its slot earned again is greeted again
        }
        if (news && window.AeScars) window.AeScars.refresh();   // the count waiting
        if (first) return;   // fires before this page opened are not this page's turn
        (d.fires || []).forEach(function (f) {
          var k = f.ts + "|" + f.scar_id;
          if (shownFires[k]) return;
          shownFires[k] = 1; remembrance(f);
        });
      })
      .catch(function () { /* the next tool asks again */ });
  }

  window.addEventListener("ae:tool", function (e) {
    var d = e.detail || {};
    if (d.type !== "tool_done") return;
    lastTool = Date.now();
    clearTimeout(asking); asking = setTimeout(ask, 500);   // the trail is written before the command ends
  });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) ask(); });
  setInterval(function () { if (!document.hidden) ask(); }, 120000);
  window.addEventListener("hashchange", fromHash);

  function start() { style(); ask().then(fromHash); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();

  window.AeScarMoments = { ask: ask, open: openScar };
})();
