/**
 * TIPS — one thing worth knowing, once in a while (docs/SPEC_tips.md).
 *
 * The body decides whether there is a tip and which (GET /api/tips/next): at
 * most one every few days, fitted to the keys held, never the same one twice.
 * This script only shows it: a small card in the corner of the chat page, set
 * just above the message box so that typing is never blocked, and never asked
 * for twice in one visit.
 *
 *   Show me     opens the place the tip is about, or puts the command it
 *               teaches in the message box (never sends it); counts as seen
 *   Got it      seen; the next tip waits a few days
 *   Another     seen, and the next tip now, for someone who wants to learn more
 *   Pause tips  no tips for a month
 *
 * It asks the body once per page load, a few seconds after the page settles.
 */
(function () {
  "use strict";

  var CARD_ID = "aeTip";
  var DEFAULT_DELAY_MS = 4000;

  var CSS = [
    "#aeTip{position:fixed;right:18px;bottom:18px;z-index:60;width:min(340px,calc(100vw - 36px));",
    "box-sizing:border-box;padding:14px 16px 12px;border:1px solid rgba(var(--amber-rgb,232,184,120),.28);",
    "border-radius:var(--radius-lg,12px);background:var(--surface-2,#161310);color:var(--ink,#cdc4b5);",
    "box-shadow:0 10px 30px rgba(0,0,0,.45);font:400 13px/1.45 var(--sans,system-ui,sans-serif)}",
    "#aeTip .tip-eyebrow{font-size:10.5px;letter-spacing:.09em;text-transform:uppercase;color:var(--amber,#e8b878)}",
    "#aeTip .tip-title{margin:5px 0 5px;font-weight:600;font-size:14px;color:var(--ink-strong,#f1ece2)}",
    "#aeTip p{margin:0 0 6px}",
    "#aeTip .tip-known{color:var(--muted,#8a8170);font-size:12px}",
    "#aeTip .tip-acts{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px;align-items:center}",
    "#aeTip button{font:500 12.5px/1 var(--sans,system-ui,sans-serif);padding:8px 11px;border-radius:var(--radius-sm,7px);",
    "border:1px solid var(--line,rgba(245,235,220,.12));background:transparent;color:var(--ink,#cdc4b5);cursor:pointer}",
    "#aeTip button.tip-go{border-color:rgba(var(--amber-rgb,232,184,120),.5);color:var(--amber,#e8b878)}",
    "#aeTip button.tip-pause{margin-left:auto;border-color:transparent;color:var(--muted,#8a8170);padding-left:4px;padding-right:4px}",
    "#aeTip button:hover{background:rgba(var(--ink-rgb,245,235,220),.06)}",
    "@media (max-width:640px){#aeTip{right:10px;bottom:10px;width:calc(100vw - 20px)}}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function post(url) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
      .catch(function () {});
  }

  function close() {
    var card = document.getElementById(CARD_ID);
    if (card) card.remove();
  }

  // A tip may open a gear-menu item (by its id), put a slash command in the
  // message box, or open a same-origin page. Nothing else.
  function go(target) {
    if (target.click && /^asp[A-Za-z]+$/.test(target.click)) {
      var item = document.getElementById(target.click);
      if (item) item.click();
    } else if (target.type && /^\/[a-z][a-z0-9-]*$/.test(target.type)) {
      var input = document.getElementById("input");
      if (!input) return;
      input.value = target.type + " ";
      input.focus();
      input.dispatchEvent(new Event("input", { bubbles: true }));
    } else if (target.href && target.href.charAt(0) === "/" && target.href.charAt(1) !== "/") {
      window.location.href = target.href;
    }
  }

  function show(tip) {
    if (document.getElementById(CARD_ID)) return;
    if (!document.getElementById("aeTipStyle")) {
      var st = document.createElement("style"); st.id = "aeTipStyle"; st.textContent = CSS;
      document.head.appendChild(st);
    }
    var card = h("aside", ""); card.id = CARD_ID; card.dataset.tip = tip.id;
    card.setAttribute("role", "complementary"); card.setAttribute("aria-label", "A tip");
    card.appendChild(h("div", "tip-eyebrow", "Worth knowing"));
    card.appendChild(h("div", "tip-title", tip.title));
    card.appendChild(h("p", "", tip.text));
    if (tip.known_as) card.appendChild(h("p", "tip-known", tip.known_as));
    var acts = h("div", "tip-acts"); card.appendChild(acts);
    var seen = "/api/tips/" + encodeURIComponent(tip.id) + "/seen";
    if (tip.go && tip.go.label) {
      var show_me = h("button", "tip-go", tip.go.label); show_me.type = "button";
      show_me.addEventListener("click", function () { close(); post(seen).then(function () { go(tip.go); }); });
      acts.appendChild(show_me);
    }
    var got = h("button", "tip-got", "Got it"); got.type = "button";
    got.addEventListener("click", function () { close(); post(seen); });
    acts.appendChild(got);
    var more = h("button", "tip-more", "Another"); more.type = "button";
    more.title = "Show the next tip now";
    more.addEventListener("click", function () { close(); post(seen).then(function () { ask(true); }); });
    acts.appendChild(more);
    var pause = h("button", "tip-pause", "Pause tips"); pause.type = "button";
    pause.title = "No tips for a month";
    pause.addEventListener("click", function () { close(); post("/api/tips/pause"); });
    acts.appendChild(pause);
    document.body.appendChild(card);
    place();
  }

  // Sit just above the message box, wherever the layout puts it.
  function place() {
    var card = document.getElementById(CARD_ID);
    var box = document.querySelector(".composer");
    if (!card || !box) return;
    var top = box.getBoundingClientRect().top;
    if (top > 0 && top < window.innerHeight) card.style.bottom = (window.innerHeight - top + 10) + "px";
  }

  function ask(more) {
    fetch("/api/tips/next" + (more === true ? "?more=1" : "")).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.tip && d.tip.id && d.tip.title) show(d.tip); })
      .catch(function () {});
  }

  function start() {
    var n = Number(window.AE_TIPS_DELAY_MS);
    window.setTimeout(ask, (isFinite(n) && n >= 0) ? n : DEFAULT_DELAY_MS);
  }

  window.addEventListener("resize", place);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
