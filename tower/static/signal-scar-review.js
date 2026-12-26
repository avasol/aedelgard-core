/* SCARS WAITING: a drop-down that says how many scars wait on the person.
 *
 * When something new waits, "You have 2 scars waiting to be reviewed" drops
 * from the bar once, with the reason beside each. "Review now" opens the
 * one-at-a-time review under Knowledge > Scars & Grafts; "Later" closes it. A
 * chip in the bar keeps the count until nothing waits, and opens it again.
 *
 * It asks the body nothing itself: signal-scars.js reads GET /api/scars/review
 * (harness/scar_review.py) and sends each answer as "ae:scar-review". The
 * notice never takes the keyboard. Text only ever lands as text.
 */
(function () {
  "use strict";

  var SEEN_KEY = "ae.scarReview.seen", EVERY_MS = 120000, SHOWN = 4;
  var CSS = [
    "#sigScars[hidden],#scrDrop[hidden]{display:none}",
    "body.maya-shell #sigScars{order:5}@media (max-width:640px){body.maya-shell #sigScars{order:6}}",   // beside memory, as aedelgard-uniform.css orders the row
    "#scrDrop{position:fixed;z-index:1200;width:min(400px,calc(100vw - 20px));box-sizing:border-box;padding:14px 16px;border-radius:12px;",
    "background:var(--surface-1,#17130f);border:1px solid rgba(var(--amber-rgb),.45);box-shadow:0 14px 40px rgba(0,0,0,.45);color:var(--ink);font-size:13px;line-height:1.45;animation:scrIn .22s ease-out}",
    "#scrDrop button{font:inherit;color:inherit;cursor:pointer}",
    "#scrDrop b.scr-head{display:block;color:var(--ink-strong);font-size:14px;font-weight:600;margin-bottom:6px}",
    "#scrDrop ul{list-style:none;margin:0;padding:0}",
    "#scrDrop li{padding:7px 0;border-top:1px solid var(--line);min-width:0}",
    "#scrDrop .scr-id{font-family:var(--mono,ui-monospace,monospace);color:var(--amber);font-size:12px;margin-right:6px}",
    "#scrDrop .scr-why{color:var(--muted);font-size:12px}",
    "#scrDrop .scr-text{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
    "#scrDrop .scr-more{color:var(--muted);font-size:12px}",
    "#scrDrop .scr-acts{display:flex;gap:8px;justify-content:flex-end;margin-top:10px}",
    "#scrDrop .scr-acts button{height:32px;padding:0 13px;border-radius:8px;border:1px solid var(--line);background:var(--surface-2)}",
    "#scrDrop .scr-acts .scr-go{background:var(--amber);border-color:var(--amber);color:var(--on-amber,#1a1610);font-weight:600}",
    "@keyframes scrIn{from{opacity:0;transform:translateY(-10px)}to{opacity:1;transform:none}}",
    "@media (prefers-reduced-motion:reduce){#scrDrop{animation:none}}"
  ].join("");

  var bar = document.getElementById("brainTop");
  if (!bar || document.getElementById("sigScars")) return;
  var items = [], first = true;

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  var st = h("style", "", CSS); st.id = "scrStyle"; document.head.appendChild(st);

  var chip = h("button", "sig-chip"); chip.type = "button"; chip.id = "sigScars"; chip.hidden = true; chip.dataset.state = "you";
  chip.setAttribute("aria-expanded", "false"); chip.setAttribute("aria-controls", "scrDrop");
  chip.innerHTML = '<svg class="ae-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.8 4.5 5.6v5.6c0 4.6 3.1 8.4 7.5 10 4.4-1.6 7.5-5.4 7.5-10V5.6z"/><path d="M8 8.5 16 15.5"/></svg>';
  var count = h("span", "sig-text"); chip.appendChild(count);
  bar.insertBefore(chip, document.getElementById("sigMemory"));

  var drop = h("section"); drop.id = "scrDrop"; drop.hidden = true;
  drop.setAttribute("role", "status"); drop.setAttribute("aria-label", "Scars waiting to be reviewed");
  document.body.appendChild(drop);

  function key(i) { return i.key + "|" + i.kind + "|" + (i.scar ? i.scar.text : ""); }
  function seen() {
    try { var v = JSON.parse(localStorage.getItem(SEEN_KEY) || "[]"); return Array.isArray(v) ? v : []; }
    catch (e) { return []; }
  }
  function headline(n) {
    return "You have " + n + (n === 1 ? " scar" : " scars") + " waiting to be reviewed";
  }
  function place() {
    if (drop.hidden) return;
    var r = chip.getBoundingClientRect(), w = drop.offsetWidth, row = chip.closest(".keybar");
    drop.style.top = Math.round(Math.max(r.bottom, row ? row.getBoundingClientRect().bottom : 0) + 8) + "px";   // clear of the header
    drop.style.left = Math.round(Math.max(10, Math.min(r.right - w, window.innerWidth - w - 10))) + "px";
  }
  function show(on) {
    drop.hidden = !on;
    chip.setAttribute("aria-expanded", on ? "true" : "false");
    if (!on) return;
    try { localStorage.setItem(SEEN_KEY, JSON.stringify(items.map(key))); } catch (e) { /* private mode */ }
    place();
  }
  function draw() {
    drop.textContent = "";
    drop.appendChild(h("b", "scr-head", headline(items.length)));
    var ul = h("ul"); drop.appendChild(ul);
    items.slice(0, SHOWN).forEach(function (i) {
      var li = h("li"), top = h("div"); ul.appendChild(li); li.appendChild(top);
      top.appendChild(h("span", "scr-id", i.scar_id || "draft"));
      top.appendChild(h("span", "scr-why", i.why));
      li.appendChild(h("div", "scr-text", i.scar ? i.scar.text : (i.draft || {}).target || ""));
    });
    if (items.length > SHOWN) drop.appendChild(h("div", "scr-more", "and " + (items.length - SHOWN) + " more"));
    var acts = h("div", "scr-acts"); drop.appendChild(acts);
    var later = h("button", "scr-later", "Later"), go = h("button", "scr-go", "Review now");
    later.type = go.type = "button";
    later.addEventListener("click", function () { show(false); });
    go.addEventListener("click", function () {
      show(false);
      if (window.AeScars && window.AeScars.review) window.AeScars.review(); else window.location.href = "/scars";
    });
    acts.appendChild(later); acts.appendChild(go);
  }

  window.addEventListener("ae:scar-review", function (e) {
    items = (e.detail && e.detail.items) || [];
    var n = items.length;
    chip.hidden = !n;
    count.textContent = n + " to review";
    chip.title = headline(n); chip.setAttribute("aria-label", headline(n));
    if (!n) { show(false); first = false; return; }
    draw();
    // It drops by itself once per page, and only for something not shown before:
    // a scar earned while the page is open has its own moment (signal-scar-moments.js).
    var known = seen(), fresh = items.some(function (i) { return known.indexOf(key(i)) < 0; });
    if (first && fresh) show(true); else place();
    first = false;
  });
  chip.addEventListener("click", function () { show(drop.hidden); });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape" || drop.hidden) return;
    var inside = drop.contains(document.activeElement);
    show(false);
    if (inside) chip.focus();
  });
  window.addEventListener("resize", place);
  if (window.ResizeObserver) new ResizeObserver(place).observe(chip.closest(".keybar") || bar, { box: "border-box" });   // the row grows as its chips fill in

  function again() { if (!document.hidden && window.AeScars) window.AeScars.refresh(); }
  setInterval(again, EVERY_MS);
  document.addEventListener("visibilitychange", again);
})();
