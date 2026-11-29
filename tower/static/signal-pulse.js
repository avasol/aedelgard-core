/**
 * THE PULSE — the page listens once; the body says what changed.
 *
 * Until now every open tab asked six endpoints on its own timers. The body now
 * keeps one stream of state at /api/pulse/events, and this file is the only
 * thing on the page that opens it: one EventSource, no polling of its own.
 *
 * A message carries only what changed, so the state here is merged, never
 * replaced. Each arriving key is handed to the renderer the page already has
 * (window.AE_RENDER, filled in by chat.html), so the pulse and the page's own
 * timers paint through one code path. The merged state is then announced on
 * window as 'ae:pulse' for every other signal script to read.
 *
 * The timers that know about window.AE_PULSE_LIVE stand down while the stream
 * is alive. If the stream breaks the flag goes false, the stream is closed and
 * another opens eight seconds later — so the timers pick their work up again on
 * their own, and the page is never left blind.
 *
 * Nothing here throws into the page: a message that cannot be read is ignored.
 */
(function () {
  "use strict";
  var RETRY_MS = 8000;                       // how long a broken stream stays broken
  // the five signals the page knows how to paint; palace is read by signal-bar.js
  var RENDERED = ["activity", "readiness", "tide", "drone", "shadow"];
  var state = {};           // the merged pulse: every key as it last arrived
  var stream = null, retry = null;

  function has(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }

  function render(key) {
    var renders = window.AE_RENDER || {}, fn = renders[key];
    if (typeof fn !== "function") return;
    try { fn(state[key]); } catch (e) {}   // a renderer's fault is not the page's
  }

  function hear(snap) {
    var key, i;
    for (key in snap) { if (has(snap, key)) state[key] = snap[key]; }
    window.AE_PULSE_LIVE = true;
    for (i = 0; i < RENDERED.length; i++) {
      key = RENDERED[i];
      if (has(snap, key)) render(key);
    }
    window.dispatchEvent(new CustomEvent("ae:pulse", { detail: state }));
  }

  function read(text) {
    var snap = JSON.parse(text);                  // a malformed frame stops here
    if (!snap || typeof snap !== "object") return;
    hear(snap);
  }

  function open() {
    var es = new EventSource("/api/pulse/events");
    stream = es;
    es.onmessage = function (e) {
      try { read(e && e.data); } catch (err) { /* not news, so nothing changes */ }
    };
    es.onerror = function () {
      window.AE_PULSE_LIVE = false;               // the timers are no longer skipped
      try { es.close(); } catch (err) {}
      if (stream === es) stream = null;
      if (retry) return;
      retry = setTimeout(function () { retry = null; open(); }, RETRY_MS);
    };
  }

  open();
})();
