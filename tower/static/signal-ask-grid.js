/* THE ANSWER GRID — plain statements answered Yes / No / Explain / Later.
 *
 * parseAskGrid mirrors harness/ask_grid.py split() exactly (shared truth:
 * tests/fixtures/ask_grid_cases.json). The chat page calls
 * AeAskGrid.take(raw) before parsing pills and AeAskGrid.mount(grid, body)
 * after; everything else lives here.
 *
 * Submitting asks the harness (POST /api/ask-grid/answer) to seal the answers
 * with no model call, then sends the one message it composed through the
 * chat's own send, so a running turn holds it in the tray like any message.
 * An Explain on any row holds every other row: nothing is sealed or acted on.
 * Keys: Y / N / E / L answer the focused row and move to the next one;
 * Space and Enter press the focused button.
 */
(function(){
  'use strict';
  var MAX_ROWS = 12;
  var OPEN = /^\[\[\s*ask\s*(?::\s*([^\[\]]*?))?\s*\]\]$/i;
  var CLOSE = /^\[\[\s*\/\s*ask\s*\]\]$/i;
  var MARKER = /^(?:[-*\u2022]|[0-9]{1,2}[.)])\s+/;

  function gridId(rows){
    var bytes = new TextEncoder().encode(rows.join('\n'));
    var h = 0xcbf29ce484222325n, p = 0x100000001b3n, m = 0xFFFFFFFFFFFFFFFFn;
    for (var i = 0; i < bytes.length; i++) h = ((h ^ BigInt(bytes[i])) * p) & m;
    return h.toString(16).padStart(16, '0').slice(0, 10);
  }
  function head(raw){
    raw = (raw || '').trim();
    var at = raw.lastIndexOf('@');
    if (at < 0) return {title: raw, heading: ''};
    return {title: raw.slice(0, at).trim(), heading: raw.slice(at + 1).trim()};
  }
  function peekClose(lines, j){
    for (var k = j + 1; k < lines.length; k++){
      var inner = lines[k].trim();
      if (CLOSE.test(inner)) return true;
      if (inner.indexOf('```') === 0 || OPEN.test(inner)) return false;
    }
    return false;
  }
  function parseAskGrid(text){
    if (typeof text !== 'string') return {text: text, grid: null};
    var lines = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
    var kept = [], grid = null, found = false, fenced = false, i = 0;
    while (i < lines.length){
      var line = lines[i], stripped = line.trim();
      if (stripped.indexOf('```') === 0) fenced = !fenced;
      var opener = fenced ? null : OPEN.exec(stripped);
      if (!opener){ kept.push(line); i++; continue; }
      var rows = [], j = i + 1, closed = false;
      while (j < lines.length){
        var inner = lines[j].trim();
        if (CLOSE.test(inner)){ closed = true; break; }
        if (!inner){
          if (rows.length && !peekClose(lines, j)) break;
          j++; continue;
        }
        if (inner.indexOf('```') === 0 || OPEN.test(inner)) break;
        var row = inner.replace(MARKER, '').trim();
        if (row && rows.indexOf(row) < 0) rows.push(row);
        j++;
      }
      if (rows.length < 1 || rows.length > MAX_ROWS){ kept.push(line); i++; continue; }
      var hd = head(opener[1]);
      grid = {id: gridId(rows), title: hd.title, heading: hd.heading, rows: rows};
      found = true;
      i = closed ? j + 1 : j;
    }
    if (!found) return {text: text, grid: null};
    var clean = kept.join('\n').replace(/\n{3,}/g, '\n\n').replace(/^\n+|\n+$/g, '').replace(/\s+$/, '');
    return {text: clean, grid: grid};
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = {parseAskGrid: parseAskGrid, gridId: gridId};
  if (typeof document === 'undefined') return;

  // ── the page ────────────────────────────────────────────────────────────
  var ANSWERS = [['yes', 'Yes', 'Y'], ['no', 'No', 'N'], ['explain', 'Explain', 'E'], ['later', 'Later', 'L']];
  var state = {grids: {}, headings: [], active: 'general'}, loaded = null;

  function load(){
    loaded = fetch('/api/ask-grid/state').then(function(r){ return r.json(); })
      .then(function(d){ if (d && d.ok) state = d; }).catch(function(){});
    return loaded;
  }
  function el(tag, cls, text){
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function heldAnswer(text){   // a row answered before an Explain keeps its answer
    var best = null, at = 0;
    Object.keys(state.grids || {}).forEach(function(id){
      var g = state.grids[id];
      if (g && g.held && g.answers && g.answers[text] && g.answers[text] !== 'explain' && (g.at || 0) > at){
        best = g.answers[text]; at = g.at || 0;
      }
    });
    return best;
  }

  var CSS = [
    '.ag{margin:14px 0 4px;border:1px solid rgba(var(--amber-rgb),.32);border-radius:12px;background:rgba(var(--amber-rgb),.035);overflow:hidden}',
    '.ag-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;padding:10px 14px;border-bottom:1px solid var(--line)}',
    '.ag-tag{font-family:"JetBrains Mono",monospace;font-size:10px;letter-spacing:.08em;text-transform:uppercase;color:var(--amber)}',
    '.ag-title{flex:1 1 auto;min-width:0;color:var(--ink-strong);font-weight:600;font-size:14px}',
    '.ag-file{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)}',
    '.ag-file select{font:inherit;font-size:12px;color:var(--ink-strong);background:var(--surface-2,#161310);border:1px solid var(--line);border-radius:7px;padding:3px 6px;max-width:180px}',
    '.ag-row{display:grid;grid-template-columns:1fr;gap:8px;padding:11px 14px;border-bottom:1px solid var(--line)}',
    '.ag-row:focus-within{background:rgba(var(--amber-rgb),.05)}',
    '.ag-text{color:var(--ink-strong);font-size:14.5px;line-height:1.5;overflow-wrap:anywhere}',
    '.ag-text .ag-n{font-family:"JetBrains Mono",monospace;font-size:11px;color:var(--muted);margin-right:8px}',
    '.ag-seg{display:grid;grid-template-columns:repeat(4,1fr);gap:6px}',
    '.ag-seg button{font:inherit;font-size:13px;min-height:40px;padding:6px 4px;border-radius:8px;cursor:pointer;color:var(--ink);background:rgba(var(--ink-rgb),.04);border:1px solid var(--line);transition:background .12s,color .12s,border-color .12s}',
    '.ag-seg button:hover{border-color:rgba(var(--amber-rgb),.45);color:var(--ink-strong)}',
    '.ag-seg button:focus-visible{outline:2px solid var(--amber);outline-offset:1px}',
    '.ag-seg button[aria-checked=true][data-a=yes]{background:rgba(var(--ok-rgb),.18);border-color:rgba(var(--ok-rgb),.6);color:var(--ink-strong)}',
    '.ag-seg button[aria-checked=true][data-a=no]{background:rgba(var(--bad-rgb),.18);border-color:rgba(var(--bad-rgb),.6);color:var(--ink-strong)}',
    '.ag-seg button[aria-checked=true][data-a=explain]{background:rgba(var(--amber-rgb),.22);border-color:rgba(var(--amber-rgb),.7);color:var(--ink-strong)}',
    '.ag-seg button[aria-checked=true][data-a=later]{background:rgba(var(--ink-rgb),.14);border-color:rgba(var(--ink-rgb),.4);color:var(--ink-strong)}',
    '.ag-seg button kbd{display:none;font-family:"JetBrains Mono",monospace;font-size:10px;color:var(--muted);margin-left:6px}',
    '.ag-foot{display:flex;flex-direction:column;gap:9px;padding:11px 14px}',
    '.ag-note{width:100%;box-sizing:border-box;min-height:40px;resize:vertical;font:inherit;font-size:14px;color:var(--ink-strong);background:var(--surface-2,#161310);border:1px solid var(--line);border-radius:8px;padding:8px 10px}',
    '.ag-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px}',
    '.ag-count{flex:1 1 auto;font-size:12.5px;color:var(--muted)}',
    '.ag-hold{font-size:12.5px;color:var(--amber)}',
    '.ag-send{font:inherit;font-size:13.5px;font-weight:600;min-height:40px;padding:8px 16px;border-radius:9px;border:none;cursor:pointer;background:var(--amber);color:var(--on-amber,#211c14)}',
    '.ag-send:disabled{opacity:.45;cursor:not-allowed}',
    '.ag.ag-done .ag-seg button{cursor:default}',
    '.ag.ag-done .ag-seg button[aria-checked=false]{opacity:.35}',
    '.ag-sealed{font-size:12.5px;color:var(--muted)}',
    '.ag-sealed a{color:var(--amber)}',
    '@media (min-width:760px){.ag-row{grid-template-columns:minmax(0,1fr) 360px;align-items:center;gap:16px}.ag-seg button{min-height:34px}.ag-seg button kbd{display:inline}}'
  ].join('\n');
  var style = el('style'); style.textContent = CSS; document.head.appendChild(style);

  function mount(grid, body){
    if (!grid || !body) return;
    var old = body.querySelector('.ag'); if (old) old.parentNode.removeChild(old);
    var box = el('section', 'ag');
    box.setAttribute('aria-label', 'Answer grid' + (grid.title ? ': ' + grid.title : ''));
    box.setAttribute('data-grid', grid.id);
    body.appendChild(box);
    (loaded || load()).then(function(){ paint(box, grid); });
  }

  function paint(box, grid){
    box.textContent = '';
    var record = (state.grids || {})[grid.id] || null;
    var done = !!(record && !record.held);
    if (done) box.classList.add('ag-done');
    var answers = {};
    grid.rows.forEach(function(r){
      answers[r] = record && record.answers && record.answers[r]
        ? (done || record.answers[r] !== 'explain' ? record.answers[r] : null) : heldAnswer(r);
    });

    var hd = el('div', 'ag-head');
    hd.appendChild(el('span', 'ag-tag', 'Answer grid'));
    hd.appendChild(el('span', 'ag-title', grid.title || (grid.rows.length + (grid.rows.length === 1 ? ' statement' : ' statements'))));
    var file = el('label', 'ag-file', 'File under ');
    var sel = el('select');
    var want = grid.heading ? grid.heading.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') : '';
    var opts = (state.headings || []).slice();
    [want, state.active].forEach(function(h){ if (h && opts.indexOf(h) < 0) opts.unshift(h); });
    opts.forEach(function(h){ var o = el('option', '', h); o.value = h; sel.appendChild(o); });
    sel.value = (record && record.heading) || want || state.active || opts[0] || 'general';
    sel.disabled = done;
    file.appendChild(sel); hd.appendChild(file); box.appendChild(hd);

    var segs = [];
    grid.rows.forEach(function(text, n){
      var row = el('div', 'ag-row');
      var t = el('div', 'ag-text'); t.appendChild(el('span', 'ag-n', String(n + 1))); t.appendChild(document.createTextNode(text));
      t.id = 'ag-' + grid.id + '-' + n;
      var seg = el('div', 'ag-seg'); seg.setAttribute('role', 'radiogroup'); seg.setAttribute('aria-labelledby', t.id);
      ANSWERS.forEach(function(a){
        var b = el('button', '', a[1]); b.type = 'button'; b.setAttribute('role', 'radio'); b.setAttribute('data-a', a[0]);
        b.setAttribute('aria-checked', answers[text] === a[0] ? 'true' : 'false');
        var k = el('kbd', '', a[2]); b.appendChild(k);
        if (done){ b.disabled = true; } else b.addEventListener('click', function(){ choose(text, a[0], n); });
        seg.appendChild(b);
      });
      if (!done) seg.addEventListener('keydown', function(ev){
        var key = (ev.key || '').toLowerCase();
        var hit = ANSWERS.filter(function(a){ return a[2].toLowerCase() === key; })[0];
        if (!hit || ev.ctrlKey || ev.metaKey || ev.altKey) return;
        ev.preventDefault(); choose(text, hit[0], n);
      });
      segs.push(seg);
      row.appendChild(t); row.appendChild(seg); box.appendChild(row);
    });

    var foot = el('div', 'ag-foot');
    if (done){
      var s = el('div', 'ag-sealed');
      s.textContent = 'Answered. Notarized under \u201c' + (record.heading || '') + '\u201d' +
        (record.follow_up && record.follow_up !== 'pending' ? ', with the follow-up.' : record.follow_up === 'pending' ? '; the follow-up is filed when the reply ends.' : '.');
      foot.appendChild(s); box.appendChild(foot); return;
    }
    var note = el('textarea', 'ag-note'); note.rows = 1; note.placeholder = 'Add your own words (optional)';
    note.setAttribute('aria-label', 'Your own words with these answers');
    var bar = el('div', 'ag-bar');
    var count = el('span', 'ag-count'), hold = el('span', 'ag-hold');
    var send = el('button', 'ag-send', 'Send answers'); send.type = 'button';
    bar.appendChild(count); bar.appendChild(send);
    foot.appendChild(note); foot.appendChild(hold); foot.appendChild(bar); box.appendChild(foot);

    function refresh(){
      var vals = grid.rows.map(function(r){ return answers[r]; }).filter(Boolean);
      var explain = vals.indexOf('explain') >= 0;
      count.textContent = vals.length + ' of ' + grid.rows.length + ' answered';
      hold.textContent = explain ? 'An Explain holds every other row: nothing is notarized or acted on until you answer again.' : '';
      send.textContent = explain ? 'Ask to explain' : 'Send answers';
      send.disabled = !vals.length;
    }
    function choose(text, a, n){
      answers[text] = answers[text] === a ? null : a;
      var bs = segs[n].querySelectorAll('button');
      for (var i = 0; i < bs.length; i++) bs[i].setAttribute('aria-checked', bs[i].getAttribute('data-a') === answers[text] ? 'true' : 'false');
      if (answers[text] && segs[n + 1]){
        var next = segs[n + 1].querySelector('button[aria-checked=true]') || segs[n + 1].querySelector('button');
        if (next) next.focus();
      }
      refresh();
    }
    send.addEventListener('click', function(){
      var rows = grid.rows.filter(function(r){ return answers[r]; }).map(function(r){ return {text: r, answer: answers[r]}; });
      if (!rows.length) return;
      var input = document.getElementById('input');
      var draft = input ? input.value.trim() : '';
      var words = [note.value.trim(), draft].filter(Boolean).join('\n\n');
      send.disabled = true;
      fetch('/api/ask-grid/answer', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({id: grid.id, title: grid.title, heading: sel.value, rows: rows, note: words})})
        .then(function(r){ return r.json(); })
        .then(function(d){
          if (!d || !d.ok) throw new Error((d && d.error) || 'not sealed');
          return load().then(function(){
            paint(box, grid);
            if (window.AeChatSend) window.AeChatSend(d.message);
          });
        })
        .catch(function(e){ send.disabled = false; hold.textContent = 'Not sent: ' + (e && e.message || e); });
    });
    refresh();
  }

  window.AeAskGrid = {
    take: function(raw){ var p = parseAskGrid(raw == null ? '' : raw); return p; },
    mount: mount,
    parse: parseAskGrid
  };
  load();
})();
