/**
 * The palace, walked — a 3D map of the mind's own memory (/palace).
 *
 * Dependency-free WebGL (the body stays offline: nothing is fetched from a CDN).
 * What is drawn is what a memory technically is (harness/palace_map.py):
 *   room      a cluster, sized by its drawer count, gathered round its wing
 *   drawer    one point; inside a room its place is the PCA of its real vector
 *   hall      colour
 *   thread    amber lines from the selected drawer to its nearest vectors —
 *             click one (or press 1-8) to travel; Backspace walks back
 *   knowledge the temporal triple graph, floating above the rooms
 */
(function () {
  "use strict";

  var HALL_COLOURS = ["#7fb2e5", "#9fd29a", "#e39a8b", "#b9a4e8", "#6fcfc3", "#d6c36a",
    "#e48fb9", "#a3b4c8", "#c8a27a", "#8fd0e8", "#b5c98a", "#d4a5e0"];
  var UNKNOWN = "#8d8474", AMBER = "#e8b878", INK = "#f1ece2", ENTITY = "#e4ddd0";
  // wear the livery: the accent and the strong ink come from the page's tokens
  (function () {
    var cs = getComputedStyle(document.documentElement), hexRe = /^#[0-9a-f]{6}$/i;
    var a = cs.getPropertyValue("--amber").trim(), i = cs.getPropertyValue("--ink-strong").trim();
    if (hexRe.test(a)) AMBER = a;
    if (hexRe.test(i)) INK = i;
  })();
  var REDUCED = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;

  var $ = function (id) { return document.getElementById(id); };
  var stage = $("palaceStage"), canvas = $("palaceCanvas"), labels = $("palaceLabels");
  var panel = $("palacePanel"), crumbs = $("palaceCrumbs"), legend = $("palaceLegend");
  var notice = $("palaceNotice"), tip = $("palaceTip");
  if (!canvas) return;

  // ── state ────────────────────────────────────────────────────────────────
  var S = {
    rooms: [], roomByKey: {}, wings: [], hallColour: {}, hidden: {},
    nodes: {}, entities: [], entityByName: {}, triples: [],
    selected: null, entity: null, hover: null, trail: [], neighbours: [],
    layers: { drawers: true, kg: true },
    cam: { t: [0, 0, 0], dist: 200, yaw: 0.6, pitch: 0.32 }, fly: null,
    dirty: true, redraw: true, extent: 100, yExtent: 100, kgCentre: [0, 0, 0], kgR: 30,
  };

  // ── THE SEAM: palace-<name>.js plug-ins extend the view without editing this
  // file (docs/SPEC_palace_convoy.md §0). Each registry is a plain array.
  //   overlays      fn(draw)   draw.line(a, b, "#hex", alpha) / draw.point(pos, "#hex", alpha, size, style, ref)
  //                            a point given a ref can be hovered (ref.tip) and clicked (ref.onPick())
  //                            style: 0 star, 1 ring, 2 diamond, 3 glow (a soft halo, 34-72 device px)
  //   filters       fn(node)   false hides a drawer; a number 0..1 scales its alpha
  //   tripleFilters fn(triple) false hides a knowledge edge; a number scales its alpha
  //   ghostScale    fn(room)   0..1: the share of an unopened room's cloud to draw
  var X = { overlays: [], filters: [], tripleFilters: [], ghostScale: [] }, readyFns = [], isReady = false;
  function scaleOf(list, arg) {
    var a = 1;
    for (var i = 0; i < list.length; i++) {
      var v; try { v = list[i](arg); } catch (e) { v = undefined; }
      if (v === false) return 0;
      if (typeof v === "number") a *= Math.max(0, Math.min(1, v));
    }
    return a;
  }

  function hex(c) {
    var n = parseInt(c.slice(1), 16);
    return [(n >> 16 & 255) / 255, (n >> 8 & 255) / 255, (n & 255) / 255];
  }
  function hash01(str, salt) {
    var h = 2166136261 ^ (salt || 0);
    for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return ((h >>> 0) % 100000) / 100000;
  }
  function ballPoint(seed) {
    var u = hash01(seed, 1), v = hash01(seed, 2), w = hash01(seed, 3);
    var th = 2 * Math.PI * u, ph = Math.acos(2 * v - 1), r = Math.cbrt(w);
    return [r * Math.sin(ph) * Math.cos(th), r * Math.sin(ph) * Math.sin(th), r * Math.cos(ph)];
  }
  function fold(name) { return String(name).trim().toLowerCase().replace(/[\s-]+/g, "_"); }
  function key(wing, room) { return wing + "\u0000" + room; }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(n) { return Number(n || 0).toLocaleString("en-US"); }
  function getJSON(url) {
    return fetch(url, { headers: { Accept: "application/json" } }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }

  // ── layout: wings side by side, rooms packed round each wing ─────────────
  // The wings that hold the palace stand in a row across the opening view,
  // the largest in the middle and the rest alternating right and left, so no
  // two of them sit behind one another. Wings under 1% of the drawers wait in
  // an even gallery beneath that row instead of trailing off at its end.
  var YAW0 = 0.6, MINOR = 0.01, GAP = 14;
  function layoutRooms(map) {
    var byWing = {}, total = 0;
    map.rooms.forEach(function (r) { (byWing[r.wing] = byWing[r.wing] || []).push(r); });
    map.wings.forEach(function (w) { total += w.count || 0; });
    var packs = map.wings.map(function (w) {
      var placed = [];
      (byWing[w.name] || []).forEach(function (r, i) {
        var rad = Math.max(4, Math.min(46, 2.3 * Math.cbrt(r.count)));
        var pos = [0, 0, 0], step = 0;
        if (i > 0) {
          for (step = 1; step < 4000; step++) {       // golden-angle spiral, first free slot
            var a = step * 2.39996, d = 3.2 * Math.sqrt(step);
            pos = [Math.cos(a) * d, ((hash01(r.room, 7) - 0.5) * 0.9) * d * 0.5, Math.sin(a) * d];
            var clear = placed.every(function (p) {
              var dx = p.pos[0] - pos[0], dy = p.pos[1] - pos[1], dz = p.pos[2] - pos[2];
              return Math.sqrt(dx * dx + dy * dy + dz * dz) > p.r + rad + 5;
            });
            if (clear) break;
          }
        }
        placed.push({ pos: pos, r: rad, room: r });
      });
      var wr = placed.reduce(function (m, p) {
        return Math.max(m, Math.hypot(p.pos[0], p.pos[2]) + p.r);
      }, 10);
      var top = placed.reduce(function (m, p) { return Math.max(m, p.pos[1] + p.r); }, 4);
      var low = placed.reduce(function (m, p) { return Math.min(m, p.pos[1] - p.r); }, -4);
      return { w: w, placed: placed, r: wr, top: top, low: low };
    });
    // map.wings comes largest first; the first always holds the middle
    var majors = packs.filter(function (k, i) { return i === 0 || (k.w.count || 0) >= total * MINOR; });
    var minors = packs.filter(function (k) { return majors.indexOf(k) < 0; });
    var ax = [Math.cos(YAW0), 0, -Math.sin(YAW0)];    // left-to-right as the palace first opens
    var right = majors.length ? majors[0].r : 0, left = right;
    majors.forEach(function (k, i) {
      if (i === 0) k.u = 0;
      else if (i % 2) { k.u = right + GAP + k.r; right = k.u + k.r; }
      else { k.u = -(left + GAP + k.r); left = -k.u + k.r; }
      k.y = 0;
    });
    if (minors.length) {
      // spread evenly under the whole row, never closer than a wing and a gap apart
      var mr = minors.reduce(function (m, k) { return Math.max(m, k.r); }, 0), pitch = 2 * mr + GAP;
      var span = left + right, perRow = Math.max(1, Math.min(minors.length, Math.floor(span / pitch) + 1));
      pitch = Math.max(pitch, span / perRow);
      // a wing is a disc seen from a little above: its near rim hangs about a third of its radius low
      var floor = majors.reduce(function (m, k) { return Math.min(m, k.low - k.r * 0.33); }, 0) - GAP * 1.6;
      minors.forEach(function (k, i) {
        var row = Math.floor(i / perRow), inRow = Math.min(perRow, minors.length - row * perRow);
        k.u = (i % perRow - (inRow - 1) / 2) * pitch + (right - left) / 2;
        k.y = floor - row * (2 * mr + GAP * 1.6) - k.top;
      });
    }
    // the row's middle, not its largest wing, stands on the origin
    packs.forEach(function (k) {
      var u = k.u - (right - left) / 2, c = [ax[0] * u, k.y, ax[2] * u];
      k.placed.forEach(function (p) {
        var room = { wing: k.w.name, room: p.room.room, count: p.room.count, halls: p.room.halls,
          pos: [p.pos[0] + c[0], p.pos[1] + c[1], p.pos[2] + c[2]], r: p.r, loaded: false, loading: false };
        room.key = key(room.wing, room.room);
        S.rooms.push(room); S.roomByKey[room.key] = room;
      });
      S.wings.push({ name: k.w.name, count: k.w.count, pos: c, r: k.r, low: c[1] + k.low - k.r * 0.33 });
    });
    S.extent = S.rooms.reduce(function (m, r) { return Math.max(m, Math.hypot(r.pos[0], r.pos[1], r.pos[2]) + r.r); }, 30);
    // the top of the rooms, where the knowledge graph floats; the floor of the lowest gallery
    S.yExtent = S.rooms.reduce(function (m, r) { return Math.max(m, r.pos[1] + r.r); }, 18);
    S.yLow = S.rooms.reduce(function (m, r) { return Math.min(m, r.pos[1] - r.r); }, -18);
  }

  // ── the knowledge graph: a small force layout above the rooms ────────────
  function layoutKnowledge(triples) {
    var deg = {};
    triples.forEach(function (t) { deg[t.s] = (deg[t.s] || 0) + 1; deg[t.o] = (deg[t.o] || 0) + 1; });
    var names = Object.keys(deg).sort(function (a, b) { return deg[b] - deg[a]; }).slice(0, 400);
    var yBase = S.yExtent || S.extent * 0.4;
    var R = Math.max(10, Math.min(yBase * 0.55, 4.2 * Math.cbrt(names.length)));
    S.kgR = R; S.kgCentre = [0, yBase + R * 0.65 + 8, 0];
    var ents = names.map(function (n) {
      var p = ballPoint("e:" + n);
      return { name: n, deg: deg[n], p: [p[0] * R, p[1] * R, p[2] * R] };
    });
    var idx = {}; ents.forEach(function (e, i) { idx[e.name] = i; });
    var edges = triples.filter(function (t) { return t.s in idx && t.o in idx; })
      .map(function (t) { return [idx[t.s], idx[t.o]]; });
    var n = ents.length, iter = n > 250 ? 60 : 140, k = R * 1.6 / Math.cbrt(Math.max(n, 1));
    for (var it = 0; it < iter; it++) {
      var cool = 1 - it / iter, f = ents.map(function () { return [0, 0, 0]; });
      for (var i = 0; i < n; i++) for (var j = i + 1; j < n; j++) {
        var a = ents[i].p, b = ents[j].p;
        var dx = a[0] - b[0], dy = a[1] - b[1], dz = a[2] - b[2];
        var d2 = dx * dx + dy * dy + dz * dz + 0.01, rep = k * k / d2;
        f[i][0] += dx * rep; f[i][1] += dy * rep; f[i][2] += dz * rep;
        f[j][0] -= dx * rep; f[j][1] -= dy * rep; f[j][2] -= dz * rep;
      }
      edges.forEach(function (e) {
        var a = ents[e[0]].p, b = ents[e[1]].p;
        var dx = a[0] - b[0], dy = a[1] - b[1], dz = a[2] - b[2];
        var d = Math.sqrt(dx * dx + dy * dy + dz * dz) + 0.01, att = d / k * 0.5;
        f[e[0]][0] -= dx * att; f[e[0]][1] -= dy * att; f[e[0]][2] -= dz * att;
        f[e[1]][0] += dx * att; f[e[1]][1] += dy * att; f[e[1]][2] += dz * att;
      });
      ents.forEach(function (e, i) {
        var m = Math.hypot(f[i][0], f[i][1], f[i][2]) || 1, stepLen = Math.min(m, R * 0.12 * cool);
        for (var c = 0; c < 3; c++) e.p[c] += f[i][c] / m * stepLen - e.p[c] * 0.01;
      });
    }
    ents.forEach(function (e) { for (var c = 0; c < 3; c++) e.p[c] += S.kgCentre[c]; });
    S.entities = ents; S.entityByName = {}; S.entityByFold = {};
    ents.forEach(function (e) { S.entityByName[e.name] = e; S.entityByFold[fold(e.name)] = e; });
    S.triples = triples;
  }

  // ── nodes ────────────────────────────────────────────────────────────────
  function place(room, unit) {
    return [room.pos[0] + unit[0] * room.r, room.pos[1] + unit[1] * room.r, room.pos[2] + unit[2] * room.r];
  }
  function addDrawer(d, room, exact) {
    var n = S.nodes[d.id];
    if (n && n.exact && !exact) return n;
    var unit = exact && d.p ? d.p : ballPoint(d.id).map(function (v) { return v * 0.85; });
    n = n || { id: d.id };
    n.hall = d.hall || "?"; n.status = d.status || "active"; n.preview = d.preview || n.preview || "";
    n.date = d.date || ""; n.source = d.source || ""; n.supersededBy = d.superseded_by || "";
    n.room = room; n.pos = place(room, unit); n.exact = !!exact;
    S.nodes[d.id] = n;
    return n;
  }

  function loadRoom(room) {
    if (room.loaded || room.loading) return Promise.resolve(room);
    room.loading = true; renderCrumbs();
    return getJSON("/api/palace/room?wing=" + encodeURIComponent(room.wing) +
      "&room=" + encodeURIComponent(room.room)).then(function (data) {
      (data.drawers || []).forEach(function (d) { addDrawer(d, room, true); });
      room.loaded = true; room.loading = false;
      room.shown = data.shown; room.layout = data.layout; room.count = data.count || room.count;
      S.dirty = true; renderCrumbs();
      return room;
    }).catch(function (e) {
      room.loading = false; renderCrumbs();
      say("Could not open the room “" + room.room + "”: " + e.message);
      return room;
    });
  }

  // ── WebGL ────────────────────────────────────────────────────────────────
  var gl = canvas.getContext("webgl", { antialias: true, alpha: false }) ||
    canvas.getContext("experimental-webgl");
  var progP, progL, bufP, bufL, countP = 0, countL = 0, pick = [];

  function shader(type, src) {
    var s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  function program(vs, fs) {
    var p = gl.createProgram();
    gl.attachShader(p, shader(gl.VERTEX_SHADER, vs)); gl.attachShader(p, shader(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    return p;
  }
  function initGL() {
    progP = program(
      "attribute vec3 aPos;attribute vec4 aCol;attribute float aSize;attribute float aStyle;" +
      "uniform mat4 uMVP;uniform float uPx;uniform float uFog;varying vec4 vCol;varying float vStyle;" +
      "void main(){gl_Position=uMVP*vec4(aPos,1.0);float w=max(gl_Position.w,0.001);" +
      // a glow (style 3) may spread wider, and never shrinks below a visible halo
      "gl_PointSize=aStyle>2.5?clamp(aSize*uPx/w,34.0,72.0):clamp(aSize*uPx/w,1.5,26.0);" +
      // far things dim into the dark; things brushing past the eye dissolve
      "float fade=clamp(1.5-w/uFog,0.12,1.0)*clamp(w/(uFog*0.1),0.0,1.0);vCol=vec4(aCol.rgb,aCol.a*fade);vStyle=aStyle;}",
      "precision mediump float;varying vec4 vCol;varying float vStyle;" +
      "void main(){vec2 q=gl_PointCoord*2.0-1.0;float d=length(q);float a;" +
      "if(vStyle>2.5){a=max(0.0,1.0-d);a=a*(0.35+0.65*a);}" +                // glow: a soft halo
      "else if(vStyle>1.5){d=abs(q.x)+abs(q.y);a=smoothstep(1.0,0.82,d);}" +     // diamond: an entity
      "else if(vStyle>0.5){a=smoothstep(1.0,0.86,d)*smoothstep(0.5,0.68,d);}" +    // ring: no longer current
      "else{a=smoothstep(1.0,0.0,d);a=a*a+smoothstep(0.42,0.3,d)*0.6;}" +          // star: a live drawer
      "if(a<0.01)discard;gl_FragColor=vec4(vCol.rgb,vCol.a*min(a,1.0));}");
    progL = program(
      "attribute vec3 aPos;attribute vec4 aCol;uniform mat4 uMVP;uniform float uFog;varying vec4 vCol;" +
      "void main(){gl_Position=uMVP*vec4(aPos,1.0);float fade=clamp(1.5-gl_Position.w/uFog,0.12,1.0);" +
      "vCol=vec4(aCol.rgb,aCol.a*fade);}",
      "precision mediump float;varying vec4 vCol;void main(){gl_FragColor=vCol;}");
    bufP = gl.createBuffer(); bufL = gl.createBuffer();
    gl.disable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
    gl.clearColor(10 / 255, 9 / 255, 8 / 255, 1);
  }

  // rebuild the vertex buffers from state
  function rebuild() {
    var P = [], L = [];
    pick = [];
    function pt(pos, col, alpha, size, style, ref) {
      P.push(pos[0], pos[1], pos[2], col[0], col[1], col[2], alpha, size, style);
      if (ref) pick.push({ pos: pos, size: size, ref: ref });
    }
    function line(a, b, col, alpha) {
      L.push(a[0], a[1], a[2], col[0], col[1], col[2], alpha, b[0], b[1], b[2], col[0], col[1], col[2], alpha);
    }
    var amber = hex(AMBER), ink = hex(INK);

    if (S.layers.drawers) {
      S.wings.forEach(function (w) {
        S.rooms.forEach(function (r) { if (r.wing === w.name) line(w.pos, r.pos, ink, 0.05); });
      });
      S.rooms.forEach(function (room) {
        // the chamber itself, in the keystone's hairline
        var a = room === S.current ? 0.16 : 0.06, seg = 48;
        for (var axis = 0; axis < 3; axis++) for (var g = 0; g < seg; g++) {
          var t0 = g / seg * 2 * Math.PI, t1 = (g + 1) / seg * 2 * Math.PI, r = room.r * 1.02;
          var c0 = [Math.cos(t0) * r, Math.sin(t0) * r], c1 = [Math.cos(t1) * r, Math.sin(t1) * r];
          var A = axis === 0 ? [c0[0], 0, c0[1]] : axis === 1 ? [c0[0], c0[1], 0] : [0, c0[0], c0[1]];
          var B = axis === 0 ? [c1[0], 0, c1[1]] : axis === 1 ? [c1[0], c1[1], 0] : [0, c1[0], c1[1]];
          line([room.pos[0] + A[0], room.pos[1] + A[1], room.pos[2] + A[2]],
            [room.pos[0] + B[0], room.pos[1] + B[1], room.pos[2] + B[2]], room === S.current ? amber : ink, a);
        }
        if (room.loaded) return;
        // an unopened room: a faint cloud in its halls' proportions
        var n = Math.min(420, Math.max(14, Math.round(room.count / 4)));
        var halls = Object.keys(room.halls), total = room.count || 1, acc = 0, hi = 0;
        var drawn = Math.round(n * scaleOf(X.ghostScale, room));
        for (var i = 0; i < n; i++) {
          if (i >= drawn) break;
          while (hi < halls.length - 1 && (i / n) * total >= acc + room.halls[halls[hi]]) { acc += room.halls[halls[hi]]; hi++; }
          if (S.hidden[halls[hi]]) continue;
          pt(place(room, ballPoint(room.key + i)), hex(S.hallColour[halls[hi]] || UNKNOWN), 0.5, 1.5, 0, null);
        }
      });
      var sel = S.selected, near = {};
      S.neighbours.forEach(function (nb) { near[nb.id] = 1; });
      Object.keys(S.nodes).forEach(function (id) {
        var n = S.nodes[id];
        if (S.hidden[n.hall] && n !== sel) return;
        var stale = n.status !== "active";
        var isSel = n === sel, isNear = near[id];
        var seen = isSel ? 1 : scaleOf(X.filters, n);
        if (!seen) return;
        pt(n.pos, isSel ? amber : hex(S.hallColour[n.hall] || UNKNOWN),
          (isSel ? 1 : (isNear ? 0.95 : (stale ? 0.4 : 0.5))) * seen,
          isSel ? 2.6 : (isNear ? 1.7 : 1.05), stale && !isSel ? 1 : 0, n);
        if (n.supersededBy && S.nodes[n.supersededBy]) line(n.pos, S.nodes[n.supersededBy].pos, ink, isSel ? 0.5 : 0.1);
      });
      if (sel) {
        S.neighbours.forEach(function (nb) { var m = S.nodes[nb.id]; if (m) line(sel.pos, m.pos, amber, 0.5); });
      }
      for (var t = 1; t < S.trail.length; t++) {
        var a = S.nodes[S.trail[t - 1]], b = S.nodes[S.trail[t]];
        if (a && b) line(a.pos, b.pos, amber, 0.2);
      }
    }
    if (S.layers.kg) {
      var cur = S.entity;
      S.triples.forEach(function (t) {
        var a = S.entityByName[t.s], b = S.entityByName[t.o];
        if (!a || !b) return;
        var shown = scaleOf(X.tripleFilters, t);
        if (!shown) return;
        var lit = cur && (a === cur || b === cur);
        line(a.p, b.p, lit ? amber : ink, (lit ? 0.55 : (t.to ? 0.05 : 0.14)) * shown);
      });
      S.entities.forEach(function (e) {
        pt(e.p, e === cur ? amber : hex(ENTITY), e === cur ? 1 : 0.7,
          e === cur ? 2.6 : 1.1 + Math.min(1.4, Math.log(1 + e.deg) * 0.45), 2, e);
      });
    }
    var draw = {
      line: function (a, b, colour, alpha) { line(a, b, hex(colour), alpha); },
      point: function (pos, colour, alpha, size, style, ref) { pt(pos, hex(colour), alpha, size, style || 0, ref || null); },
    };
    X.overlays.forEach(function (fn) { try { fn(draw); } catch (e) {} });
    S.drawn = { points: P.length / 9, lines: L.length / 14 };
    gl.bindBuffer(gl.ARRAY_BUFFER, bufP); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(P), gl.DYNAMIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, bufL); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(L), gl.DYNAMIC_DRAW);
    countP = P.length / 9; countL = L.length / 7;
    S.dirty = false; S.redraw = true;
  }

  // ── camera ───────────────────────────────────────────────────────────────
  var FOV = 50 * Math.PI / 180, MVP = new Float32Array(16), VW = 1, VH = 1;
  function eye() {
    var c = S.cam, cp = Math.cos(c.pitch);
    return [c.t[0] + c.dist * cp * Math.sin(c.yaw), c.t[1] + c.dist * Math.sin(c.pitch), c.t[2] + c.dist * cp * Math.cos(c.yaw)];
  }
  function updateMVP() {
    var e = eye(), t = S.cam.t;
    var f = [t[0] - e[0], t[1] - e[1], t[2] - e[2]], fl = Math.hypot(f[0], f[1], f[2]);
    f = [f[0] / fl, f[1] / fl, f[2] / fl];
    var s = [-f[2], 0, f[0]], sl = Math.hypot(s[0], s[2]) || 1; s = [s[0] / sl, 0, s[2] / sl];   // f × up(0,1,0)
    var u = [s[1] * f[2] - s[2] * f[1], s[2] * f[0] - s[0] * f[2], s[0] * f[1] - s[1] * f[0]];
    var near = Math.max(0.05, S.cam.dist * 0.02), far = S.cam.dist * 8 + S.extent * 8;
    var h = 1 / Math.tan(FOV / 2), a = VW / VH, nf = 1 / (near - far);
    var V = [s[0], u[0], -f[0], 0, s[1], u[1], -f[1], 0, s[2], u[2], -f[2], 0,
      -(s[0] * e[0] + s[1] * e[1] + s[2] * e[2]), -(u[0] * e[0] + u[1] * e[1] + u[2] * e[2]),
      f[0] * e[0] + f[1] * e[1] + f[2] * e[2], 1];
    var Pm = [h / a, 0, 0, 0, 0, h, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0];
    for (var c = 0; c < 4; c++) for (var r = 0; r < 4; r++) {
      MVP[c * 4 + r] = Pm[r] * V[c * 4] + Pm[4 + r] * V[c * 4 + 1] + Pm[8 + r] * V[c * 4 + 2] + Pm[12 + r] * V[c * 4 + 3];
    }
  }
  function project(p) {
    var x = MVP[0] * p[0] + MVP[4] * p[1] + MVP[8] * p[2] + MVP[12];
    var y = MVP[1] * p[0] + MVP[5] * p[1] + MVP[9] * p[2] + MVP[13];
    var w = MVP[3] * p[0] + MVP[7] * p[1] + MVP[11] * p[2] + MVP[15];
    if (w <= 0.001) return null;
    return [(x / w * 0.5 + 0.5) * VW, (1 - (y / w * 0.5 + 0.5)) * VH, w];
  }
  function pxPerUnit() { return VH / (2 * Math.tan(FOV / 2)); }
  // the sphere holding every layer that is switched on, and the distance that frames it
  function whole() {
    var kg = S.layers.kg && S.entities.length, rooms = S.layers.drawers && S.rooms.length;
    var yExt = S.yExtent || S.extent * 0.5, xSpan = S.extent / Math.max(1, Math.min(1.65, (VW / VH) * 0.85));
    if (kg && !rooms) return { c: S.kgCentre.slice(), r: S.kgR * 1.25 };
    var top = kg ? S.kgCentre[1] + S.kgR : yExt, bottom = S.yLow == null ? -yExt : S.yLow;
    return { c: [0, (top + bottom) / 2, 0], r: Math.max(xSpan, (top - bottom) / 2) };
  }
  function fitDist(r) { return r / Math.sin(FOV / 2) / Math.min(1, VW / VH) * 1.08; }

  function flyTo(target, dist) {
    var c = S.cam;
    if (REDUCED) { c.t = target.slice(); c.dist = dist; S.redraw = true; return; }
    S.fly = { from: c.t.slice(), to: target.slice(), d0: c.dist, d1: dist, t0: performance.now(), ms: 850 };
  }

  function resize() {
    var r = stage.getBoundingClientRect(), dpr = Math.min(window.devicePixelRatio || 1, 2);
    VW = Math.max(1, r.width); VH = Math.max(1, r.height);
    canvas.width = Math.round(VW * dpr); canvas.height = Math.round(VH * dpr);
    gl.viewport(0, 0, canvas.width, canvas.height);
    if (!S.current && !S.selected && !S.fly && S.rooms && S.rooms.length) { var w = whole(); S.cam.t = w.c; S.cam.dist = fitDist(w.r); }
    S.redraw = true;
  }

  function frame(now) {
    requestAnimationFrame(frame);
    if (S.fly) {
      var k = Math.min(1, (now - S.fly.t0) / S.fly.ms), e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
      for (var i = 0; i < 3; i++) S.cam.t[i] = S.fly.from[i] + (S.fly.to[i] - S.fly.from[i]) * e;
      S.cam.dist = S.fly.d0 + (S.fly.d1 - S.fly.d0) * e;
      if (k >= 1) S.fly = null;
      S.redraw = true;
    }
    if (S.dirty) rebuild();
    if (!S.redraw) return;
    S.redraw = false;
    updateMVP();
    var dpr = canvas.width / VW, fog = S.cam.dist * 2.2 + 30;
    gl.clear(gl.COLOR_BUFFER_BIT);
    if (countL) {
      gl.useProgram(progL);
      gl.uniformMatrix4fv(gl.getUniformLocation(progL, "uMVP"), false, MVP);
      gl.uniform1f(gl.getUniformLocation(progL, "uFog"), fog);
      gl.bindBuffer(gl.ARRAY_BUFFER, bufL);
      attr(progL, "aPos", 3, 28, 0); attr(progL, "aCol", 4, 28, 12);
      gl.drawArrays(gl.LINES, 0, countL);
    }
    if (countP) {
      gl.useProgram(progP);
      gl.uniformMatrix4fv(gl.getUniformLocation(progP, "uMVP"), false, MVP);
      gl.uniform1f(gl.getUniformLocation(progP, "uPx"), pxPerUnit() * dpr);
      gl.uniform1f(gl.getUniformLocation(progP, "uFog"), fog);
      gl.bindBuffer(gl.ARRAY_BUFFER, bufP);
      attr(progP, "aPos", 3, 36, 0); attr(progP, "aCol", 4, 36, 12);
      attr(progP, "aSize", 1, 36, 28); attr(progP, "aStyle", 1, 36, 32);
      gl.drawArrays(gl.POINTS, 0, countP);
    }
    placeLabels();
  }
  function attr(prog, name, size, stride, offset) {
    var loc = gl.getAttribLocation(prog, name);
    gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, offset);
  }

  // ── labels (DOM, so they are real buttons) ───────────────────────────────
  var labelEls = [];
  function buildLabels() {
    labels.innerHTML = ""; labelEls = [];
    S.wings.forEach(function (w) {
      var el = document.createElement("div");
      el.className = "pl-wing"; el.textContent = "wing · " + wingName(w.name); el.title = w.name;
      labels.appendChild(el);
      // a caption under the wing, clear of the knowledge graph floating above it
      labelEls.push({ el: el, pos: [w.pos[0], w.low - 7, w.pos[2]], layer: "drawers" });
    });
    S.rooms.forEach(function (room) {
      var el = document.createElement("button");
      el.type = "button"; el.className = "pl-room";
      el.innerHTML = "<b></b><span></span>";
      el.firstChild.textContent = room.room; el.lastChild.textContent = fmt(room.count);
      el.title = "Enter " + wingName(room.wing) + " › " + room.room + " — " + fmt(room.count) + " drawers";
      el.addEventListener("click", function () { enterRoom(room); });
      labels.appendChild(el);
      labelEls.push({ el: el, pos: [room.pos[0], room.pos[1] + room.r * 0.35 + 1.5, room.pos[2]], layer: "drawers", room: room });
    });
    if (S.entities.length) {
      var kg = document.createElement("div");
      kg.className = "pl-wing"; kg.textContent = "knowledge · " + fmt(S.triples.length) + " facts";
      labels.appendChild(kg);
      labelEls.push({ el: kg, pos: [S.kgCentre[0], S.kgCentre[1] + S.kgR + 5, S.kgCentre[2]], layer: "kg" });
      // name the best-connected entities, and always the selected one's company
      var named = S.entities.slice(0, 14);
      if (S.entity) {
        named = [S.entity];
        S.triples.forEach(function (t) {
          var o = t.s === S.entity.name ? t.o : (t.o === S.entity.name ? t.s : null);
          if (o && S.entityByName[o] && named.indexOf(S.entityByName[o]) < 0 && named.length < 26) named.push(S.entityByName[o]);
        });
      }
      named.forEach(function (e) {
        var el = document.createElement("button");
        el.type = "button"; el.className = "pl-entity"; el.textContent = e.name;
        el.addEventListener("click", function () { selectEntity(e); });
        labels.appendChild(el);
        labelEls.push({ el: el, pos: e.p, layer: "kg", entity: e });
      });
    }
  }
  // MemPalace names diary wings "wing_<agent>"; under a "wing ·" caption the
  // prefix only doubles. Where that leaves two wings reading alike (agent and
  // wing_agent), the prefixed one is the agent's diary (harness/palace_diary.py).
  function wingName(name) {
    var bare = String(name).replace(/^wing_/i, "");
    if (bare === name || !bare) return name;
    var twin = S.wings.some(function (w) { return w.name !== name && w.name.toLowerCase() === bare.toLowerCase(); });
    return twin ? bare + " diary" : bare;
  }
  function placeLabels() {
    var taken = [];
    labelEls.forEach(function (l) {
      var q = S.layers[l.layer] ? project(l.pos) : null;
      // a room's name steps aside once you are standing inside it
      var inside = l.room && (l.room === S.current || (S.cam.dist < l.room.r * 1.1 && Math.hypot(
        S.cam.t[0] - l.room.pos[0], S.cam.t[1] - l.room.pos[1], S.cam.t[2] - l.room.pos[2]) < l.room.r));
      if (!q || q[0] < -80 || q[0] > VW + 80 || q[1] < 54 || q[1] > VH + 30 || inside) {
        l.el.style.display = "none"; return;
      }
      l.el.style.display = "";
      l.el.style.transform = "translate(" + Math.round(q[0]) + "px," + Math.round(q[1]) + "px) translate(-50%,-100%)";
      l.el.style.opacity = String(Math.max(0.35, Math.min(1, 1.6 - q[2] / (S.cam.dist * 2.2 + 30))));
      // labelEls is ordered biggest-first within each kind, so the first claim wins
      var w = l.w || (l.w = l.el.offsetWidth), box = [q[0] - w / 2 - 4, q[1] - 24, q[0] + w / 2 + 4, q[1] + 2];
      if (taken.some(function (t) { return box[0] < t[2] && box[2] > t[0] && box[1] < t[3] && box[3] > t[1]; })) {
        l.el.style.display = "none"; return;
      }
      taken.push(box);
    });
  }

  // ── picking ──────────────────────────────────────────────────────────────
  function pickAt(x, y) {
    var best = null, bestD = 1e9, ppu = pxPerUnit();
    for (var i = 0; i < pick.length; i++) {
      var q = project(pick[i].pos);
      if (!q) continue;
      var rad = Math.max(9, pick[i].size * ppu / q[2] * 0.6);
      var d = Math.hypot(q[0] - x, q[1] - y);
      if (d < rad && d < bestD) { best = pick[i].ref; bestD = d; }
    }
    return best;
  }
  function roomAt(x, y) {
    var best = null, bestW = 1e9, ppu = pxPerUnit();
    S.rooms.forEach(function (room) {
      if (room.loaded) return;
      var q = project(room.pos);
      if (q && Math.hypot(q[0] - x, q[1] - y) < room.r * ppu / q[2] * 0.75 && q[2] < bestW) { best = room; bestW = q[2]; }
    });
    return best;
  }

  // ── travel ───────────────────────────────────────────────────────────────
  function overview() {
    var hadEntity = S.entity;
    S.selected = null; S.entity = null; S.neighbours = []; S.dirty = true;
    if (hadEntity) buildLabels();
    var w = whole(); flyTo(w.c, fitDist(w.r));
    renderPanel(); renderCrumbs(); setHash("");
  }
  function enterRoom(room) {
    S.entity = null;
    flyTo(room.pos, room.r * 2.5 + 6);
    loadRoom(room);
    S.current = room; S.dirty = true; renderCrumbs();
    if (!S.selected || S.selected.room !== room) { S.selected = null; S.neighbours = []; S.dirty = true; renderPanel(room); }
  }
  function select(id, opts) {
    opts = opts || {};
    S.entity = null;
    panel.setAttribute("aria-busy", "true");
    return getJSON("/api/palace/drawer?id=" + encodeURIComponent(id)).then(function (d) {
      var room = S.roomByKey[key(d.wing, d.room)];
      if (!room) throw new Error("its room is not on the map");
      var n = addDrawer(d, room, false);
      n.detail = d;
      (d.neighbours || []).forEach(function (nb) {
        var r = S.roomByKey[key(nb.wing, nb.room)];
        if (r) addDrawer(nb, r, false);
      });
      S.selected = n; S.neighbours = d.neighbours || []; S.current = room;
      if (!opts.back) { if (S.trail[S.trail.length - 1] !== id) S.trail.push(id); }
      S.dirty = true;
      renderPanel(); renderCrumbs(); setHash("d=" + encodeURIComponent(id));
      // Places are only final once the room is open (its drawers take their
      // projected positions then), so arrive in two steps when it is not.
      function arrive() {
        if (S.selected !== n) return;
        // a drawer outside the room's sample has no projected place: stand it
        // among its nearest neighbours that do (they are its meaning's company)
        if (!n.exact) {
          var kin = S.neighbours.map(function (nb) { return S.nodes[nb.id]; })
            .filter(function (m) { return m && m.exact && m.room === room; });
          if (kin.length) {
            var j = ballPoint(id);
            n.pos = [0, 1, 2].map(function (c) {
              return kin.reduce(function (a, m) { return a + m.pos[c]; }, 0) / kin.length + j[c] * room.r * 0.04;
            });
          }
        }
        S.dirty = true;
        flyTo(n.pos, Math.max(5, room.r * 0.42));
      }
      if (room.loaded) arrive();
      else { flyTo(room.pos, room.r * 1.8 + 6); loadRoom(room).then(arrive); }
    }).catch(function (e) {
      say("Could not open that memory: " + e.message);
    }).then(function () { panel.removeAttribute("aria-busy"); });
  }
  function back() {
    if (S.trail.length < 2) return;
    S.trail.pop();
    select(S.trail[S.trail.length - 1], { back: true });
  }
  function selectEntity(e) {
    S.entity = e; S.selected = null; S.neighbours = []; S.dirty = true;
    flyTo(e.p, S.kgR * 1.5);
    buildLabels(); renderPanel(); renderCrumbs(); setHash("");
  }
  function setHash(h) {
    try { history.replaceState(null, "", h ? "#" + h : location.pathname + location.search); } catch (e) {}
  }

  // ── panel ────────────────────────────────────────────────────────────────
  function chip(hall) {
    return '<span class="pl-chip"><i style="background:' + (S.hallColour[hall] || UNKNOWN) + '"></i>' + esc(hall) + "</span>";
  }
  function hitList(items, withDistance) {
    if (!items.length) return '<p class="pl-dim">Nothing found.</p>';
    return '<ol class="pl-hits">' + items.map(function (n, i) {
      return '<li><button type="button" data-go="' + esc(n.id) + '">' +
        '<span class="pl-hit-top">' + (withDistance ? "<kbd>" + (i + 1) + "</kbd>" : "") +
        chip(n.hall) + '<span class="pl-where">' + esc(n.room) + "</span>" +
        (withDistance && n.distance != null ? '<span class="pl-dist" title="vector distance — smaller is closer in meaning">' + n.distance.toFixed(3) + "</span>" : "") +
        "</span><span class=\"pl-prev\">" + esc(n.preview || n.source || n.id) + "</span></button></li>";
    }).join("") + "</ol>";
  }
  function renderPanel(room) {
    var h = "";
    if (S.selected && S.selected.detail) {
      var d = S.selected.detail;
      h += '<p class="pl-eyebrow">Drawer</p>' +
        '<div class="pl-meta">' + chip(d.hall) +
        '<span class="pl-where">' + esc(d.wing) + " › " + esc(d.room) + "</span>" +
        (d.date ? "<span>" + esc(d.date) + "</span>" : "") +
        (d.status !== "active" ? '<span class="pl-stale">' + esc(d.status) + "</span>" : "") + "</div>" +
        '<div class="pl-text">' + esc(d.text) + (d.truncated ? "…" : "") + "</div>" +
        '<dl class="pl-facts">' +
        (d.source ? "<dt>Source</dt><dd>" + esc(d.source) + "</dd>" : "") +
        (d.corridor ? "<dt>Heading</dt><dd>" + esc(d.corridor) + "</dd>" : "") +
        (d.origin && d.origin !== "unknown" ? "<dt>Origin</dt><dd>" + esc(d.origin) + "</dd>" : "") +
        (d.confidence != null && d.confidence !== 1 ? "<dt>Confidence</dt><dd>" + esc(d.confidence) + "</dd>" : "") +
        (d.superseded_by ? '<dt>Superseded by</dt><dd><button type="button" class="pl-link" data-go="' + esc(d.superseded_by) + '">the newer drawer →</button></dd>' : "") +
        "</dl>";
      if (d.entities && d.entities.length) {
        h += '<p class="pl-eyebrow">Mentions</p><div class="pl-ents">' + d.entities.map(function (e) {
          return S.entityByFold[fold(e)]
            ? '<button type="button" class="pl-ent" data-entity="' + esc(S.entityByFold[fold(e)].name) + '">' + esc(e) + "</button>"
            : '<span class="pl-ent">' + esc(e) + "</span>";
        }).join("") + "</div>";
      }
      h += '<p class="pl-eyebrow">Nearest in meaning</p>' +
        (d.neighbours.length ? hitList(d.neighbours, true)
          : '<p class="pl-dim">The vector index gave no neighbours for this drawer.</p>');
      if (S.trail.length > 1) h += '<button type="button" class="pl-back" data-back="1">← Back along the thread (' + (S.trail.length - 1) + ")</button>";
    } else if (S.entity) {
      var e = S.entity, facts = S.triples.filter(function (t) { return t.s === e.name || t.o === e.name; });
      facts.sort(function (a, b) { return (a.to ? 1 : 0) - (b.to ? 1 : 0) || String(b.from || "").localeCompare(String(a.from || "")); });
      h += '<p class="pl-eyebrow">Knowledge</p><h2 class="pl-title">' + esc(e.name) + "</h2>" +
        '<ul class="pl-triples">' + facts.map(function (t) {
          var other = t.s === e.name ? t.o : t.s;
          return '<li class="' + (t.to ? "ended" : "") + '"><span>' + esc(t.s) + " <em>" + esc(t.p) + "</em> " + esc(t.o) + "</span>" +
            '<small>' + (t.from ? "from " + esc(String(t.from).slice(0, 10)) : "") + (t.to ? " · ended " + esc(String(t.to).slice(0, 10)) : " · current") + "</small>" +
            (S.entityByName[other] ? '<button type="button" class="pl-link" data-entity="' + esc(other) + '">→ ' + esc(other) + "</button>" : "") + "</li>";
        }).join("") + "</ul>" +
        '<button type="button" class="pl-back" data-find="' + esc(e.name.replace(/_/g, " ")) + '">Find memories that mention “' + esc(e.name) + "”</button>" +
        '<div id="palaceFound"></div>';
    } else if (room) {
      var halls = Object.keys(room.halls).sort(function (a, b) { return room.halls[b] - room.halls[a]; });
      h += '<p class="pl-eyebrow">Room</p><h2 class="pl-title">' + esc(room.room) + "</h2>" +
        '<p class="pl-dim">' + fmt(room.count) + " drawers in wing “" + esc(room.wing) + "”. Each point is one verbatim memory; click one to read it and see what lies nearest in meaning.</p>" +
        '<ul class="pl-halls">' + halls.map(function (hl) {
          return "<li>" + chip(hl) + "<span>" + fmt(room.halls[hl]) + "</span></li>";
        }).join("") + "</ul>";
    } else {
      h += '<p class="pl-eyebrow">The palace</p><h2 class="pl-title">' + fmt(S.total) + " memories</h2>" +
        '<p class="pl-dim">Every point is a drawer: one verbatim memory with its own vector. Rooms gather round their wing; colour is the hall. The knowledge graph floats above.</p>' +
        '<ul class="pl-keys"><li><kbd>click</kbd> a room to enter, a point to read</li><li><kbd>drag</kbd> to turn · <kbd>wheel</kbd> to move closer</li><li><kbd>1</kbd>–<kbd>8</kbd> travel to a neighbour · <kbd>⌫</kbd> back · <kbd>Esc</kbd> out</li></ul>';
    }
    panel.innerHTML = h;
    panel.scrollTop = 0;
    document.body.classList.toggle("pl-has-detail", !!(S.selected || S.entity));
  }
  function renderCrumbs() {
    var parts = ['<button type="button" data-up="palace">Palace</button>'];
    var room = S.selected ? S.selected.room : (S.entity ? null : S.current);
    if (S.entity) parts.push("<span>Knowledge</span>", "<span>" + esc(S.entity.name) + "</span>");
    if (room) {
      parts.push("<span>" + esc(room.wing) + "</span>",
        '<button type="button" data-up="room">' + esc(room.room) + "</button>");
      var note = room.loading ? "opening…" : (room.loaded
        ? (room.shown < room.count ? "showing " + fmt(room.shown) + " of " + fmt(room.count) + ", evenly sampled" : fmt(room.count) + " drawers") +
          (room.layout === "vectors" ? " · placed by vector" : " · grouped by hall (no vectors)") : "");
      if (note) parts.push('<em>' + note + "</em>");
    }
    crumbs.innerHTML = parts.join('<i aria-hidden="true">›</i>');
  }
  function renderLegend(halls) {
    legend.innerHTML = halls.map(function (h) {
      return '<button type="button" aria-pressed="true" data-hall="' + esc(h.name) + '" title="' + fmt(h.count) + ' drawers — click to hide or show">' +
        '<i style="background:' + S.hallColour[h.name] + '"></i>' + esc(h.name) + "</button>";
    }).join("");
  }
  var sayTimer = 0;
  function say(msg) {
    notice.textContent = msg; notice.hidden = false;
    clearTimeout(sayTimer); sayTimer = setTimeout(function () { notice.hidden = true; }, 6000);
  }
  function runFind(q, into) {
    into.innerHTML = '<p class="pl-dim">Searching…</p>';
    getJSON("/api/palace/find?q=" + encodeURIComponent(q)).then(function (hits) {
      into.innerHTML = '<p class="pl-eyebrow">Memories containing “' + esc(q) + "”</p>" + hitList(hits || [], false);
    }).catch(function (e) { into.innerHTML = '<p class="pl-dim">Search failed: ' + esc(e.message) + "</p>"; });
  }

  // ── input ────────────────────────────────────────────────────────────────
  function bind() {
    var drag = null, moved = 0, pinch = 0, pointers = {};
    canvas.addEventListener("pointerdown", function (e) {
      canvas.setPointerCapture(e.pointerId);
      pointers[e.pointerId] = [e.clientX, e.clientY];
      drag = { x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey }; moved = 0; pinch = 0;
      S.fly = null;
    });
    canvas.addEventListener("pointermove", function (e) {
      var r = canvas.getBoundingClientRect();
      if (pointers[e.pointerId]) pointers[e.pointerId] = [e.clientX, e.clientY];
      var ids = Object.keys(pointers);
      if (ids.length === 2) {                                   // pinch
        var a = pointers[ids[0]], b = pointers[ids[1]], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        if (pinch) { S.cam.dist = clampDist(S.cam.dist * pinch / d); S.redraw = true; }
        pinch = d; moved = 99; return;
      }
      if (drag) {
        var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        drag.x = e.clientX; drag.y = e.clientY; moved += Math.abs(dx) + Math.abs(dy);
        if (drag.pan) {
          var sc = S.cam.dist / pxPerUnit(), cy = Math.cos(S.cam.yaw), sy = Math.sin(S.cam.yaw);
          S.cam.t[0] -= dx * sc * cy; S.cam.t[2] += dx * sc * sy; S.cam.t[1] += dy * sc;
        } else {
          S.cam.yaw -= dx * 0.006;
          S.cam.pitch = Math.max(-1.45, Math.min(1.45, S.cam.pitch + dy * 0.006));
        }
        S.redraw = true; tip.hidden = true; return;
      }
      var hit = pickAt(e.clientX - r.left, e.clientY - r.top);
      canvas.style.cursor = hit || roomAt(e.clientX - r.left, e.clientY - r.top) ? "pointer" : "grab";
      if (hit) {
        tip.textContent = hit.tip || hit.name || hit.preview || hit.source || hit.id;
        tip.style.transform = "translate(" + (e.clientX - r.left + 14) + "px," + (e.clientY - r.top + 14) + "px)";
        tip.hidden = false;
      } else tip.hidden = true;
    });
    function up(e) {
      delete pointers[e.pointerId];
      if (drag && moved < 6) {
        var r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
        var hit = pickAt(x, y);
        if (hit && hit.onPick) hit.onPick();
        else if (hit && hit.id) select(hit.id);
        else if (hit && hit.name) selectEntity(hit);
        else { var room = roomAt(x, y); if (room) enterRoom(room); }
      }
      drag = null; pinch = 0;
    }
    canvas.addEventListener("pointerup", up);
    canvas.addEventListener("pointercancel", up);
    canvas.addEventListener("contextmenu", function (e) { e.preventDefault(); });
    canvas.addEventListener("wheel", function (e) {
      e.preventDefault(); S.fly = null;
      S.cam.dist = clampDist(S.cam.dist * Math.exp(e.deltaY * 0.0012)); S.redraw = true;
    }, { passive: false });
    function clampDist(d) { return Math.max(1.5, Math.min(S.extent * 14 + 200, d)); }

    document.addEventListener("keydown", function (e) {
      if (/^(INPUT|TEXTAREA|SELECT)$/.test((e.target.tagName || "")) || e.ctrlKey || e.metaKey || e.altKey) return;
      var step = 0.12;
      if (e.key === "Escape") {
        if (S.selected) enterRoomFromSelection(); else overview();
      } else if (e.key === "Backspace") { e.preventDefault(); back(); }
      else if (e.key >= "1" && e.key <= "9" && S.selected) {
        var nb = S.neighbours[Number(e.key) - 1]; if (nb) select(nb.id);
      } else if (e.key === "ArrowLeft") { S.cam.yaw += step; S.redraw = true; }
      else if (e.key === "ArrowRight") { S.cam.yaw -= step; S.redraw = true; }
      else if (e.key === "ArrowUp") { S.cam.pitch = Math.min(1.45, S.cam.pitch + step); S.redraw = true; }
      else if (e.key === "ArrowDown") { S.cam.pitch = Math.max(-1.45, S.cam.pitch - step); S.redraw = true; }
      else if (e.key === "+" || e.key === "=") { S.cam.dist = clampDist(S.cam.dist * 0.85); S.redraw = true; }
      else if (e.key === "-") { S.cam.dist = clampDist(S.cam.dist / 0.85); S.redraw = true; }
      else return;
      if (e.key.indexOf("Arrow") === 0) e.preventDefault();
    });
    function enterRoomFromSelection() {
      var room = S.selected.room;
      S.selected = null; S.neighbours = []; S.dirty = true; setHash("");
      enterRoom(room); renderPanel(room);
    }

    panel.addEventListener("click", function (e) {
      var b = e.target.closest("button"); if (!b) return;
      if (b.dataset.go) select(b.dataset.go);
      else if (b.dataset.entity && S.entityByName[b.dataset.entity]) selectEntity(S.entityByName[b.dataset.entity]);
      else if (b.dataset.back) back();
      else if (b.dataset.find) runFind(b.dataset.find, $("palaceFound"));
    });
    crumbs.addEventListener("click", function (e) {
      var b = e.target.closest("button"); if (!b) return;
      if (b.dataset.up === "palace") { S.current = null; S.dirty = true; overview(); }
      else if (S.selected) enterRoomFromSelection();
      else if (S.current) enterRoom(S.current);
    });
    legend.addEventListener("click", function (e) {
      var b = e.target.closest("button"); if (!b) return;
      var h = b.dataset.hall;
      if (S.hidden[h]) delete S.hidden[h]; else S.hidden[h] = 1;
      b.setAttribute("aria-pressed", S.hidden[h] ? "false" : "true"); S.dirty = true;
    });
    $("palaceLayers").addEventListener("click", function (e) {
      var b = e.target.closest("button"); if (!b) return;
      var l = b.dataset.layer; S.layers[l] = !S.layers[l];
      b.setAttribute("aria-pressed", S.layers[l] ? "true" : "false"); S.dirty = true;
    });
    $("palaceFind").addEventListener("submit", function (e) {
      e.preventDefault();
      var q = $("palaceFindInput").value.trim(); if (!q) return;
      S.selected = null; S.entity = null; S.neighbours = []; S.dirty = true;
      panel.innerHTML = '<div id="palaceFound"></div>';
      document.body.classList.add("pl-has-detail");
      runFind(q, $("palaceFound"));
    });
    $("palaceClose").addEventListener("click", function () {
      if (S.selected) enterRoomFromSelection(); else { S.entity = null; S.dirty = true; renderPanel(S.current); renderCrumbs(); }
    });
    window.addEventListener("resize", resize);
    if (window.ResizeObserver) new ResizeObserver(resize).observe(stage);
  }

  // ── boot ─────────────────────────────────────────────────────────────────
  function boot() {
    if (!gl) {
      stage.classList.add("pl-nogl");
      panel.innerHTML = '<p class="pl-eyebrow">The palace</p><p class="pl-dim">This view needs WebGL, which this browser has switched off. Your memories are unaffected — use Memory in the chat sidebar to search them.</p>';
      return;
    }
    try { initGL(); } catch (e) { say("The 3D view could not start: " + e.message); return; }
    resize(); bind(); requestAnimationFrame(frame);
    getJSON("/api/palace/map").then(function (map) {
      S.total = map.total || 0;
      (map.halls || []).forEach(function (h, i) { S.hallColour[h.name] = h.name === "?" ? UNKNOWN : HALL_COLOURS[i % HALL_COLOURS.length]; });
      layoutRooms(map);
      layoutKnowledge((map.kg && map.kg.triples) || []);
      buildLabels(); renderLegend(map.halls || []);
      var w = whole(); S.cam.t = w.c; S.cam.dist = fitDist(w.r);
      S.dirty = true; renderPanel(); renderCrumbs();
      stage.classList.add("pl-ready");
      if (!S.total && !S.triples.length) {
        panel.innerHTML = '<p class="pl-eyebrow">The palace</p><h2 class="pl-title">Empty, for now</h2><p class="pl-dim">Memories appear here as the mind files them. Have a conversation, then come back.</p>';
      }
      var m = /^#d=(.+)$/.exec(location.hash);
      if (m) select(decodeURIComponent(m[1]));
      isReady = true;
      readyFns.splice(0).forEach(function (fn) { try { fn(); } catch (e) {} });
    }).catch(function (e) {
      say("The palace map could not be read: " + e.message);
    });
  }
  // Put drawers on the map by id without selecting them (rooms need not be open).
  function reveal(ids) {
    var need = ids.filter(function (id, i) { return !S.nodes[id] && ids.indexOf(id) === i; }).slice(0, 60);
    var have = function () { return ids.map(function (id) { return S.nodes[id]; }).filter(Boolean); };
    if (!need.length) return Promise.resolve(have());
    return getJSON("/api/palace/locate?ids=" + need.map(encodeURIComponent).join(",")).then(function (list) {
      (list || []).forEach(function (d) { var r = S.roomByKey[key(d.wing, d.room)]; if (r) addDrawer(d, r, false); });
      S.dirty = true;
      return have();
    });
  }
  // Fly so that every given position is in view.
  function frameOn(points) {
    if (!points.length) return;
    var c = [0, 1, 2].map(function (i) { return points.reduce(function (a, p) { return a + p[i]; }, 0) / points.length; });
    var r = points.reduce(function (m, p) { return Math.max(m, Math.hypot(p[0] - c[0], p[1] - c[1], p[2] - c[2])); }, 4);
    flyTo(c, fitDist(r * 1.25));
  }
  window.AedelgardPalace = {
    state: S, select: select, enterRoom: enterRoom, overview: overview,
    overlays: X.overlays, filters: X.filters, tripleFilters: X.tripleFilters, ghostScale: X.ghostScale,
    reveal: reveal, frame: frameOn, say: say, getJSON: getJSON, esc: esc, panel: panel,
    invalidate: function () { S.dirty = true; },
    roomOf: function (wing, room) { return S.roomByKey[key(wing, room)] || null; },
    addTool: function (el) { document.querySelector(".pl-tools").appendChild(el); return el; },
    // run fn once the map is loaded (at once when it already is)
    whenReady: function (fn) { if (isReady) fn(); else readyFns.push(fn); },
  };
  boot();
})();
