/**
 * THE WORKING SIGNAL — what a long turn is doing while nothing else is news.
 *
 * A turn that is still running should never look frozen, and it should never
 * stutter either: the phrase holds still while the clock ticks, and only turns
 * over on a new turn or after the better part of half a minute of waiting. So
 * the text changes when there is a reason to change it, and not once a second.
 *
 * Everything here is client-side scenery. It asks the body nothing, sends
 * nothing, and touches no prompt: a phrase is a phrase, not a claim. The
 * reserved vocabulary is deliberately plain — weaving, waiting, checking — so
 * it can never be mistaken for evidence of work that has not happened.
 *
 * The renderer is a seam, not a feature. A future livery (or a lottie, or a
 * little breathing glyph) plugs in with setRenderer / setMedia and this file
 * gets out of its way:
 *
 *   window.AedelgardWorkingSignal.setRenderer(function (el, state) {
 *     el.replaceChildren(myNode(state));   // keep what you drew: return true
 *     return true;
 *   });
 *   window.AedelgardWorkingSignal.setMedia({type: 'gif', src: '/static/x.gif',
 *                                           alt: 'working', showElapsed: true});
 *   window.AedelgardWorkingSignal.show(bubble, {kind: 'weave', elapsed_s: 125});
 *
 * show() draws into whatever element the page's own bubble maker returns, marks
 * it with data-signal-kind / data-signal-state, and announces the same state as
 * CustomEvent('aedelgard:working-signal', {detail: state}) so anything else can
 * listen without reaching into this file.
 *
 * Plain browser script: no imports, no build step, no globals besides one.
 */
(function () {
  "use strict";

  var W = (typeof window !== "undefined" && window) ? window : {};
  var DOC = (typeof document !== "undefined" && document) ? document : null;

  var EVENT_NAME = "aedelgard:working-signal";
  var ROTATE_MS = 25000;      // a long turn earns a new phrase about this often
  var TICK_MS = 1000;         // the clock, and only the clock, moves every second
  var LONG_TURN_SEC = 25;     // past this a turn is "long" and may rotate
  var SESSION_MAX = 48;       // remembered turns; a very long session forgets the oldest
  var STYLE_ID = "wsSignalStyle";

  // ── the phrases ───────────────────────────────────────────────────────────
  // Pure signal: neutral, witty, concise, and about the waiting itself — never
  // about results, never about anybody in particular. Adding more is safe;
  // getPhrases() and pickPhrase() read from here.
  var PHRASES = [
    "threading the needle of the question",
    "weaving the answer, one loop at a time",
    "combing the archive for the right thread",
    "consulting the small print of the universe",
    "warming up the gears and the good ideas",
    "lining up the syllables in a sensible order",
    "counting to ten in three languages",
    "turning the puzzle over to find its edge",
    "sharpening a pencil that does not exist",
    "reticulating splines, tastefully",
    "teaching the loom a new pattern",
    "sifting signal from very polite noise",
    "holding the thought while it finishes forming",
    "polishing the rough edges of a sentence",
    "checking with the part of me that remembers",
    "letting the kettle boil in the background",
    "arranging the facts by weight, not volume",
    "walking the long corridor of the question",
    "double-checking the boring important bits",
    "giving the idea room to pace about",
    "looking under the rug for the missing comma",
    "stacking small truths into something taller",
    "consulting the margin notes",
    "running the loom at a thoughtful speed",
    "asking the draft whether it means what it says",
    "untangling a knot in the middle of a paragraph",
    "choosing the plain word over the clever one",
    "measuring twice, answering once",
    "tuning the small instruments",
    "letting the evidence speak first",
    "read twice, write once",
    "keeping the seams tidy",
    "sorting the useful from the merely loud",
    "practising the phrasing under my breath",
    "borrowing a better metaphor from the shelf",
    "making sure the last line lands",
    "turning pages in the palace of half-formed ideas",
    "doing the arithmetic on my fingers, quietly",
    "building the bridge from the near bank",
    "checking that the hinge still opens",
    "waiting for the right word to arrive on time",
    "combing the lint off the argument",
    "sanding the paragraph smooth",
    "lining the facts up in single file",
    "reading the room, then the question",
    "putting the pieces down gently",
    "holding the door for the next good thought",
    "letting the slow parts be slow",
    "checking the map against the actual road",
    "humming while the gears catch up",
    "tracing the argument back to its source",
    "tidying the workbench before the next cut",
    "weighing two good options on a small scale",
    "moving the heavy sentence to the front",
    "rehearsing the honest version",
    "giving the idea a fair hearing",
    "pinning down the part that wobbles",
    "stretching the loom frame a little wider",
    "shuffling the cards until the deck behaves",
    "sharpening the question before the answer",
    "finding the shortest path that stays true",
    "brushing the velvet of the argument the right way",
    "letting the coffee do its quiet work",
    "counting the legs of the table, twice",
    "looking busy in a productive way",
    "spooling up the careful machinery",
    "polishing the lens, not the picture",
    "turning the crank of understanding",
    "laying the bricks in a straight line",
    "checking the recipe against the pantry",
    "reading between the lines and the lines",
    "inviting the better sentence to sit down",
    "keeping one eye on the details",
    "walking the tightrope of a long answer",
    "sorting the puzzle pieces by colour",
    "waiting for the penny to drop on cue",
    "turning the compost of an old draft",
    "giving the comma its day in court",
    "lighting the lamp before the search",
    "minding the gap between idea and sentence",
    "taking the scenic route through the logic",
    "dusting the shelves of memory",
    "tapping the brakes on a hasty conclusion",
    "letting the loom finish the row",
    "counting the threads before the weave",
    "keeping the small wheels turning",
    "holding the pencil at the ready",
    "sweeping the sawdust off the plan"
  ];

  var CSS = [
    ".bubble.ws-signal{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 6px;",
    "font:500 12.5px/1.45 var(--sans);color:var(--ink-dim)}",
    ".bubble.ws-signal .ws-phrase,.bubble.ws-signal .ws-tag{color:var(--ink)}",
    ".bubble.ws-signal .ws-tag{color:var(--amber)}",
    ".bubble.ws-signal .ws-tool{color:var(--ink-dim)}",
    ".bubble.ws-signal .ws-elapsed{color:var(--muted);font-variant-numeric:tabular-nums}",
    ".bubble.ws-signal .ws-media{flex:none;width:18px;height:18px;object-fit:contain;",
    "border:0;background:none;align-self:center}",
    ".bubble.ws-signal .ws-anim{display:inline-flex;align-items:center;justify-content:center;",
    "flex:none;width:18px;height:18px;color:var(--amber);align-self:center}",
    ".bubble.ws-signal .ws-anim img{width:100%;height:100%;object-fit:contain}",
    "@media (prefers-reduced-motion:reduce){.bubble.ws-signal .ws-anim *{animation:none!important}}"
  ].join("");

  // ── small helpers (never trust the caller, never throw) ──────────────────
  function str(v) {
    return (v === null || v === undefined) ? "" : String(v);
  }

  function num(v, dflt) {
    var n = Number(v);
    if (typeof isFinite === "function" ? !isFinite(n) : (n !== n || n === Infinity)) {
      return (dflt === undefined || dflt === null) ? 0 : dflt;
    }
    return n;
  }

  function nowMs() {
    try { return Date.now(); } catch (e) { return 0; }
  }

  // ── phrases: a bag, so a phrase never repeats back to back ───────────────
  var phrases = PHRASES.slice();
  var bag = [];
  var lastPicked = null;

  function shuffle(list) {
    for (var i = list.length - 1; i > 0; i--) {
      var j = Math.floor(Math.random() * (i + 1));
      var t = list[i];
      list[i] = list[j];
      list[j] = t;
    }
    return list;
  }

  function getPhrases() {
    return phrases.slice();
  }

  function addPhrases(list) {
    if (!list || typeof list.length !== "number") return 0;
    var known = {};
    var i;
    for (i = 0; i < phrases.length; i++) known[phrases[i].toLowerCase()] = true;
    var added = 0;
    for (i = 0; i < list.length; i++) {
      var p = str(list[i]).replace(/\s+/g, " ").trim();
      if (!p) continue;
      var k = p.toLowerCase();
      if (known[k]) continue;
      known[k] = true;
      phrases.push(p);
      added++;
    }
    if (added) bag = [];            // the new stock joins the next shuffle
    return added;
  }

  function pickPhrase() {
    if (!phrases.length) return "";
    if (!bag.length) {
      bag = shuffle(phrases.slice());
      // a fresh bag must not hand back the phrase that just left the old one
      if (bag.length > 1 && lastPicked !== null && bag[bag.length - 1] === lastPicked) {
        var t = bag[bag.length - 1];
        bag[bag.length - 1] = bag[0];
        bag[0] = t;
      }
    }
    var p = bag.pop();
    if (p === undefined) return "";
    lastPicked = p;
    return p;
  }

  // ── the clock as words ───────────────────────────────────────────────────
  function formatElapsed(sec) {
    var total = Math.floor(num(sec, 0));
    if (!(total > 0)) total = 0;
    if (total < 60) return total + "s";
    var h = Math.floor(total / 3600);
    var m = Math.floor((total % 3600) / 60);
    var s = total % 60;
    if (h > 0) return m > 0 ? (h + "h " + m + "m") : (h + "h");
    return m + "m " + s + "s";
  }

  // ── DOM, gently ──────────────────────────────────────────────────────────
  function node(tag, cls, text) {
    var n = null;
    try { n = DOC && DOC.createElement ? DOC.createElement(tag) : null; } catch (e) { n = null; }
    if (!n) return null;
    try { if (cls) n.className = cls; } catch (e) {}
    try { if (text !== null && text !== undefined) n.textContent = String(text); } catch (e) {}
    return n;
  }

  function append(parent, child) {
    if (!parent || !child) return child;
    try {
      if (typeof parent.appendChild === "function") parent.appendChild(child);
    } catch (e) {}
    return child;
  }

  function clearEl(el) {
    if (!el) return;
    try {
      if (typeof el.replaceChildren === "function") { el.replaceChildren(); return; }
      if (typeof el.removeChild === "function") {
        while (el.firstChild) el.removeChild(el.firstChild);
      }
    } catch (e) {}
    try { if ("textContent" in el) el.textContent = ""; } catch (e) {}
  }

  function hasChildren(el) {
    try {
      if (el.children && el.children.length) return true;
      if (el.childNodes && el.childNodes.length) return true;
      if (el.firstChild) return true;
    } catch (e) {}
    return false;
  }

  function query(el, sel) {
    try {
      if (el && typeof el.querySelector === "function") return el.querySelector(sel);
    } catch (e) {}
    return null;
  }

  // ── renderer + media seams ───────────────────────────────────────────────
  var renderer = null;
  var media = null;

  function setRenderer(fn) {
    renderer = (typeof fn === "function") ? fn : null;
    return api;
  }

  function clearRenderer() {
    renderer = null;
    return api;
  }

  function setMedia(spec) {
    if (!spec || typeof spec !== "object" || !str(spec.type || spec.src)) {
      media = null;
      return api;
    }
    media = {
      type: str(spec.type || (spec.src ? "img" : "")).toLowerCase() || "img",
      src: str(spec.src),
      alt: str(spec.alt) || "working",
      showElapsed: spec.showElapsed !== false,
      duration: num(spec.duration, 0),
      loop: spec.loop !== false
    };
    return api;
  }

  function clearMedia() {
    media = null;
    return api;
  }

  function mediaSpec() {
    if (!media) return null;
    return {
      type: media.type, src: media.src, alt: media.alt,
      showElapsed: media.showElapsed, duration: media.duration, loop: media.loop
    };
  }

  function makeImg(m) {
    var img = node("img", "ws-media", null);
    if (!img) return null;
    try {
      img.setAttribute("src", m.src);
      img.setAttribute("alt", m.alt || "working");
      img.setAttribute("decoding", "async");
    } catch (e) {}
    try {
      img.src = m.src;
      img.alt = m.alt || "working";
      img.loading = "lazy";
      img.decoding = "async";
    } catch (e) {}
    return img;
  }

  // ── state ────────────────────────────────────────────────────────────────
  var sessions = {};
  var sessionCount = 0;
  var seq = 0;
  var live = null;
  var tickTimer = 0;
  var lastState = null;

  function sessionKey(o) {
    if (o.turn_key) return "turn::" + o.turn_key;
    if (o.id) return "id::" + o.id;
    if (o.tool) return "tool::" + o.tool;
    return "any";
  }

  function sessionFor(key, o, now) {
    var s = sessions[key];
    if (s) return s;
    if (sessionCount >= SESSION_MAX) { sessions = {}; sessionCount = 0; }
    var startElapsed = num(o.elapsed_s, 0);
    s = sessions[key] = {
      phrase: pickPhrase(),
      startedAt: now - Math.floor(startElapsed * 1000),
      phraseAt: now,
      phraseElapsed: startElapsed > 0 ? startElapsed : 0,
      rotations: 0
    };
    sessionCount++;
    return s;
  }

  function elapsedFor(session, o, now) {
    var given = (o.elapsed_s === null || o.elapsed_s === undefined) ? null : num(o.elapsed_s, 0);
    if (given !== null) {
      if (given < 0) given = 0;
      return given;
    }
    var derived = (now - session.startedAt) / 1000;
    return derived > 0 ? derived : 0;
  }

  function maybeRotate(session, elapsed, now) {
    // A clock that runs backwards is a NEW turn reusing an old bubble id: it
    // gets a fresh phrase at once. Otherwise a long turn earns a new phrase
    // every ROTATE_MS, or every LONG_TURN_SEC of elapsed time, and the one
    // second ticks in between keep the phrase they already have: no flicker.
    var newTurn = elapsed + 3 < session.phraseElapsed;
    var byClock = (now - session.phraseAt) >= ROTATE_MS;
    var byElapsed = (elapsed - session.phraseElapsed) >= LONG_TURN_SEC;
    if (!newTurn && !byClock && !byElapsed) return false;
    if (newTurn) session.startedAt = now - Math.floor(elapsed * 1000);
    session.phrase = pickPhrase();
    session.phraseAt = now;
    session.phraseElapsed = elapsed;
    session.rotations++;
    return true;
  }

  function defaultText(state) {
    var bits = [];
    if (state.kind === "quiet") bits.push("still working");
    bits.push(state.phrase);
    if (state.tool) bits.push(toolLabel(state));
    return bits.join(" \u00b7 ") + " \u00b7 " + state.elapsed_text;
  }

  function toolLabel(state) {
    var t = state.tool;
    if (!t) return "";
    return state.tool_s ? (t + " for " + formatElapsed(state.tool_s)) : t;
  }

  function buildState(o, session, elapsed, now, rotated) {
    var kind = o.kind;
    var name = (kind === "quiet")
      ? "quiet"
      : (elapsed >= LONG_TURN_SEC ? "long-turn" : "working");
    var whole = Math.floor(elapsed);
    if (!(whole > 0)) whole = 0;
    var state = {
      kind: kind,
      state: name,
      phrase: session.phrase,
      phrase_rotations: session.rotations,
      rotated: !!rotated,
      elapsed_s: whole,
      elapsed_text: formatElapsed(elapsed),
      tool: o.tool,
      tool_s: o.tool_s,
      quiet_s: (o.quiet_s === null || o.quiet_s === undefined) ? whole : num(o.quiet_s, whole),
      id: o.id,
      ttl: o.ttl,
      turn_key: o.turn_key,
      media: mediaSpec(),
      has_renderer: !!renderer,
      seq: ++seq,
      at: now,
      text: ""
    };
    state.text = defaultText(state);
    return state;
  }

  function markAttrs(el, state) {
    if (!el || typeof el.setAttribute !== "function") return;
    try {
      el.setAttribute("data-signal-kind", state.kind);
      el.setAttribute("data-signal-state", state.state);
      el.setAttribute("data-signal-elapsed", String(state.elapsed_s));
      el.setAttribute("data-signal-phrase", state.phrase);
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      el.setAttribute("aria-atomic", "true");
    } catch (e) {}
    try {
      if (el.classList && typeof el.classList.add === "function") el.classList.add("ws-signal");
    } catch (e) {}
  }

  function elapsedSpan(text) {
    var s = node("span", "ws-elapsed", text);
    if (!s) return null;
    try { s.setAttribute("aria-hidden", "true"); } catch (e) {}
    return s;
  }

  function renderDefault(el, state) {
    clearEl(el);
    if (state.kind === "quiet") append(el, node("span", "ws-tag", "still working"));
    append(el, node("span", "ws-phrase", state.phrase));
    if (state.tool) append(el, node("span", "ws-tool", toolLabel(state)));
    append(el, elapsedSpan(" \u00b7 " + state.elapsed_text));
  }

  function renderMedia(el, state, m) {
    clearEl(el);
    var type = m.type || "img";
    if (type === "animation" || type === "anim" || type === "lottie") {
      var wrap = node("span", "ws-anim", null);
      if (wrap) {
        if (m.src) {
          append(wrap, makeImg(m));
        } else {
          try { wrap.textContent = "\u25d0"; } catch (e) {}
        }
        append(el, wrap);
      }
    } else if (m.src) {
      append(el, makeImg(m));
    } else {
      append(el, node("span", "ws-media", "\u25d0"));
    }
    append(el, node("span", "ws-phrase", " " + state.phrase));
    if (m.showElapsed !== false) append(el, elapsedSpan(" \u00b7 " + state.elapsed_text));
  }

  function paint(el, state) {
    if (!el) return;
    markAttrs(el, state);
    // An active media spec is the whole picture: the bubble carries the image
    // (and the clock beside it) instead of text, whatever a renderer might do.
    var m = state.media;
    if (m) { renderMedia(el, state, m); return; }
    var handled = false;
    if (renderer) {
      var res = null;
      try { res = renderer(el, state); } catch (e) { res = false; }
      if (res && typeof res === "object" && res.nodeType) {
        if (!hasChildren(el)) append(el, res);
        handled = true;
      } else if (res) {
        handled = true;           // the renderer owns the DOM now: keep its children
      }
    }
    if (handled) return;
    renderDefault(el, state);
  }

  function refreshElapsed(el, state) {
    var s = query(el, ".ws-elapsed");
    if (s) {
      try { s.textContent = " \u00b7 " + state.elapsed_text; } catch (e) {}
    }
  }

  function refreshPhrase(el, state) {
    var s = query(el, ".ws-phrase");
    if (!s) return false;
    try { s.textContent = (state.media ? " " : "") + state.phrase; } catch (e) {}
    return true;
  }

  // ── the event ────────────────────────────────────────────────────────────
  function fire(state) {
    var CE = null;
    try {
      CE = (typeof CustomEvent === "function") ? CustomEvent : (W && W.CustomEvent);
    } catch (e) { CE = null; }
    if (!CE) return;
    var ev = null;
    try { ev = new CE(EVENT_NAME, { detail: state, bubbles: true }); } catch (e) { return; }
    var target = null;
    if (DOC && typeof DOC.dispatchEvent === "function") target = DOC;
    else if (W && typeof W.dispatchEvent === "function") target = W;
    if (!target) return;
    try { target.dispatchEvent(ev); } catch (e) {}
  }

  // ── the clock that keeps a long turn honest ──────────────────────────────
  function stopTicker() {
    if (tickTimer && typeof clearInterval === "function") {
      try { clearInterval(tickTimer); } catch (e) {}
    }
    tickTimer = 0;
  }

  function startTicker() {
    if (tickTimer) return;
    if (typeof setInterval !== "function") return;   // a page without timers still draws
    try { tickTimer = setInterval(tickOnce, TICK_MS); } catch (e) { tickTimer = 0; }
  }

  function tickOnce() {
    if (!live) { stopTicker(); return; }
    var el = live.el;
    if (!el || el.isConnected === false) { live = null; stopTicker(); return; }
    var now = nowMs();
    var elapsed = elapsedFor(live.session, live.opts, now);
    var rotated = maybeRotate(live.session, elapsed, now);
    var state = buildState(live.opts, live.session, elapsed, now, rotated);
    live.state = state;
    lastState = state;
    markAttrs(el, state);
    // A custom renderer may be drawing a moving picture, so it hears every
    // tick. Otherwise only the clock moves — and, on a rotation, the phrase —
    // and the picture (a GIF, say) is never rebuilt just to say "still here".
    if (!state.media && renderer) {
      paint(el, state);
    } else {
      if (rotated) refreshPhrase(el, state);
      refreshElapsed(el, state);
    }
    if (rotated) fire(state);
  }

  // ── opts ─────────────────────────────────────────────────────────────────
  function normalizeOpts(opts) {
    opts = (opts && typeof opts === "object") ? opts : {};
    var kind = str(opts.kind).toLowerCase();
    if (!kind) kind = "weave";
    return {
      kind: kind,
      id: str(opts.id) || (kind === "quiet" ? "quiet" : "working"),
      turn_key: str(opts.turn_key),
      elapsed_s: opts.elapsed_s,
      tool: str(opts.tool),
      tool_s: num(opts.tool_s, 0),
      quiet_s: opts.quiet_s,
      ttl: (opts.ttl === null || opts.ttl === undefined) ? 0 : num(opts.ttl, 0),
      raw: opts
    };
  }

  /**
   * show(bubbleFn, opts) — draw the working signal into a bubble.
   * bubbleFn(text, cls, opts) must return the element to draw into (the page's
   * own bubble maker). An element may be passed instead. Returns the element.
   */
  function show(bubbleFn, opts) {
    var o = normalizeOpts(opts);
    var now = nowMs();
    var key = sessionKey(o);
    var session = sessionFor(key, o, now);
    var elapsed = elapsedFor(session, o, now);
    var rotated = maybeRotate(session, elapsed, now);
    var state = buildState(o, session, elapsed, now, rotated);

    var el = null;
    if (typeof bubbleFn === "function") {
      var cls = (o.kind === "quiet") ? "ws-quiet" : "ws-weave";
      try { el = bubbleFn(state.text, cls, o.raw); } catch (e) { el = null; }
    } else if (bubbleFn && typeof bubbleFn.appendChild === "function") {
      el = bubbleFn;
    }
    if (!el) return null;

    live = { el: el, opts: o, session: session, state: state, key: key };
    lastState = state;
    paint(el, state);
    startTicker();
    fire(state);
    return el;
  }

  function hide(el) {
    if (el && live && live.el === el) { live = null; stopTicker(); }
    return api;
  }

  function getState() {
    if (!lastState) return null;
    var copy = {};
    for (var k in lastState) { if (Object.prototype.hasOwnProperty.call(lastState, k)) copy[k] = lastState[k]; }
    return copy;
  }

  function bind(bubbleFn) {
    return function (opts) { return show(bubbleFn, opts); };
  }

  // ── dress the seams in the livery's own tokens ───────────────────────────
  function installStyle() {
    if (!DOC || typeof DOC.createElement !== "function") return;
    try { if (DOC.getElementById && DOC.getElementById(STYLE_ID)) return; } catch (e) {}
    var head = null;
    try { head = DOC.head || (DOC.querySelector && DOC.querySelector("head")) || DOC.documentElement; } catch (e) { head = null; }
    if (!head || typeof head.appendChild !== "function") return;
    var style = null;
    try { style = DOC.createElement("style"); } catch (e) { style = null; }
    if (!style) return;
    try { style.id = STYLE_ID; } catch (e) {}
    try { style.textContent = CSS; } catch (e) {}
    try { head.appendChild(style); } catch (e) {}
  }

  var api = {
    // vocabulary
    PHRASES: PHRASES,
    EVENT_NAME: EVENT_NAME,
    ROTATE_MS: ROTATE_MS,
    getPhrases: getPhrases,
    addPhrases: addPhrases,
    pickPhrase: pickPhrase,
    formatElapsed: formatElapsed,
    // renderer + media seams
    setRenderer: setRenderer,
    clearRenderer: clearRenderer,
    setMedia: setMedia,
    clearMedia: clearMedia,
    getMedia: mediaSpec,
    // the signal itself
    show: show,
    hide: hide,
    bind: bind,
    tick: tickOnce,
    getState: getState
  };

  try { W.AedelgardWorkingSignal = api; } catch (e) {}
  try { installStyle(); } catch (e) {}
}());
