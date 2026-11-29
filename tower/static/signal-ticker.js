/**
 * THE EVENT TICKER — something just happened (docs/SPEC_signal_convoy.md §4).
 *
 * The bar already says whose move it is; this says what just happened. A chip
 * stands immediately after the lead chip and speaks only when there is news:
 * the newest mission event, taken from the page's own 'ae:pulse' announcement.
 *
 * The first event heard after a page load is the past, not news: it is
 * remembered and not shown, and no identity is ever shown twice. A decision
 * stays in the bar until the next event; everything else steps back after
 * window.AE_TICKER_MS milliseconds (8 seconds when the page says nothing).
 *
 * The ticker asks the body nothing — it makes no request of its own, and it is
 * silent while nothing happens. A click on it opens the Mission door.
 */
(function () {
  "use strict";

  var TICKER_ID = "sigTicker";
  var LEAD_ID = "sigLead";
  var DEFAULT_MS = 8000;
  var HEARD_MAX = 400;          // identities kept; a very long session forgets the oldest
  var DECISION = "decision.required";

  // The chip joins the bar's own row right after the lead chip: the shared
  // sheet orders that row (triad 0, lead 1, ...), so a tie on the lead's order
  // plus the DOM position the brief asks for puts the ticker directly behind
  // it. `hidden` must beat `.sig-chip`'s display, or the hidden chip shows.
  var CSS = [
    "body.maya-shell #sigTicker{order:1;display:block;flex:0 1 auto;min-width:0;",
    "max-width:340px;height:34px;min-height:34px;box-sizing:border-box;padding:0 10px;",
    "line-height:32px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;",
    "text-align:left;font:500 12.5px/32px var(--sans)}",
    "body.maya-shell #sigTicker[hidden]{display:none}",
    "body.maya-shell #sigTicker.attn{border-color:rgba(var(--amber-rgb),.5);",
    "background:rgba(var(--amber-rgb),.1);color:var(--amber)}",
    "@media (max-width:640px){body.maya-shell #sigTicker{order:3;max-width:240px}}"
  ].join("");

  var ticker = null;
  var heard = Object.create(null);
  var heardCount = 0;
  var firstHeard = true;
  var timer = 0;

  function identity(ev) {
    return (ev.ts == null ? "" : String(ev.ts)) + "\u0000" + (ev.title == null ? "" : String(ev.title));
  }

  function remember(key) {
    if (heardCount >= HEARD_MAX) { heard = Object.create(null); heardCount = 0; }
    heard[key] = true;
    heardCount += 1;
  }

  function holdMs() {
    var n = Number(window.AE_TICKER_MS);
    return (isFinite(n) && n >= 0) ? n : DEFAULT_MS;
  }

  function openMission() {
    var door = document.querySelector('#mayaSidebar [data-door="mission"]');
    if (door) door.click();
  }

  // Plain text, never markup: the title and the detail come from the body.
  function show(ev) {
    var title = ev.title == null ? "" : String(ev.title);
    var detail = ev.detail == null ? "" : String(ev.detail);
    var kind = ev.kind == null ? "" : String(ev.kind);
    ticker.textContent = title;
    ticker.setAttribute("title", detail);
    ticker.setAttribute("data-kind", kind);
    ticker.setAttribute("aria-label", "Newest event: " + title);
    ticker.hidden = false;
    if (timer) { clearTimeout(timer); timer = 0; }
    // a decision waits for the operator; it stays until the next event
    if (kind === DECISION) {
      ticker.classList.add("attn");
      return;
    }
    ticker.classList.remove("attn");
    timer = setTimeout(function () {
      timer = 0;
      ticker.hidden = true;
    }, holdMs());
  }

  function onPulse(e) {
    var detail = e && e.detail;
    var ev = detail && detail.event;
    if (!ev || typeof ev !== "object") return;            // no event: nothing is news
    var title = ev.title == null ? "" : String(ev.title);
    if (!title.trim()) return;                            // a nameless event says nothing
    var key = identity(ev);
    if (firstHeard) { firstHeard = false; remember(key); return; }
    if (heard[key]) return;                               // the same news is never shown twice
    remember(key);
    show(ev);
  }

  function boot() {
    if (document.getElementById(TICKER_ID)) return;
    var lead = document.getElementById(LEAD_ID);
    if (!lead || !lead.parentNode) return;

    var style = document.createElement("style");
    style.id = TICKER_ID + "Style";
    style.appendChild(document.createTextNode(CSS));
    (document.head || document.documentElement).appendChild(style);

    ticker = document.createElement("button");
    ticker.type = "button";
    ticker.id = TICKER_ID;
    ticker.className = "sig-chip sig-ticker";
    ticker.hidden = true;
    ticker.setAttribute("aria-live", "polite");
    ticker.setAttribute("aria-label", "Newest event");
    lead.parentNode.insertBefore(ticker, lead.nextSibling);
    ticker.addEventListener("click", openMission);
    window.addEventListener("ae:pulse", onPulse);
  }

  boot();
  if (!document.getElementById(TICKER_ID) && document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  }
}());
