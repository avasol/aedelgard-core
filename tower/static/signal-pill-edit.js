/* YOUR OWN PILLS — edit the ready-to-click options before you tap one.
 *
 * Every live .pills row gets a small "Edit" switch. While editing:
 *   - tapping a pill puts its words in the composer to change before sending,
 *   - x removes a pill,
 *   - "Add your own" makes a new pill (Enter adds it).
 * Out of edit mode every pill, yours included, sends as usual: your words, as
 * if typed, through the chat's own send (a running turn holds it in the tray).
 * Every change is kept by the body (GET/POST /api/pill-edits,
 * tower/pill_edit_routes.py), keyed by the row's pill group id, else by a hash
 * of the mind's labels, so a reload or another browser shows the row as you
 * left it. The mind's own pills are untouched on other surfaces.
 */
(function(){
  'use strict';
  if (typeof document === 'undefined') return;
  var CSS = [
    '.pills .pe-tools{display:inline-flex;gap:6px;align-items:center}',
    '.pills .pe-btn{font:inherit;font-size:11.5px;color:var(--muted);background:none;border:1px dashed var(--line);border-radius:999px;padding:5px 11px;cursor:pointer}',
    '.pills .pe-btn:hover,.pills .pe-btn:focus-visible{color:var(--amber);border-color:rgba(var(--amber-rgb),.45);outline:none}',
    '.pills.pe-editing .pill{position:relative;padding-right:30px;border-style:dashed}',
    '.pills .pe-x{position:absolute;right:6px;top:50%;transform:translateY(-50%);width:20px;height:20px;line-height:18px;border-radius:50%;border:none;background:rgba(var(--ink-rgb),.1);color:var(--ink-strong);font-size:12px;cursor:pointer;padding:0}',
    '.pills .pe-add{font:inherit;font-size:12.5px;min-width:160px;flex:1 1 180px;max-width:360px;color:var(--ink-strong);background:var(--surface-2,#161310);border:1px solid var(--line);border-radius:999px;padding:6px 14px}'
  ].join('\n');
  var style = document.createElement('style'); style.textContent = CSS; document.head.appendChild(style);

  function gid(box){ return window.AePillSync ? window.AePillSync.idOf(box) : ''; }
  function send(label, box){ if (window.AeChatSend) window.AeChatSend(label, gid(box)); }

  var kept = null;
  function loadKept(){
    if (!kept) kept = fetch('/api/pill-edits').then(function(r){ return r.json(); })
      .then(function(d){ return (d && d.edits) || {}; }).catch(function(){ return {}; });
    return kept;
  }
  function hash(text){
    var h = 0x811c9dc5;
    for (var i = 0; i < text.length; i++){ h ^= text.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
    return ('0000000' + h.toString(16)).slice(-8);
  }
  function keyOf(box){
    var g = gid(box);
    return g ? 'g:' + g : 'h:' + hash((box._peOrig || []).join('\n'));
  }
  function persist(box){
    var here = Array.prototype.map.call(box.querySelectorAll('.pill'), labelOf);
    var own = Array.prototype.map.call(box.querySelectorAll('.pill.pe-own'), labelOf);
    var removed = (box._peOrig || []).filter(function(l){ return here.indexOf(l) < 0; });
    var body = {key: keyOf(box), removed: removed, added: own};
    loadKept().then(function(all){ all[body.key] = {removed: removed, added: own}; });
    fetch('/api/pill-edits', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)}).catch(function(){});
  }
  function ownPill(box, label){
    var b = document.createElement('button'); b.type = 'button'; b.className = 'pill pe-own';
    b.textContent = label; b.title = label; b.setAttribute('data-label', label); b.setAttribute('aria-label', 'Send: ' + label);
    b.addEventListener('click', function(){ if (!box.classList.contains('pe-editing')) send(label, box); });
    box.insertBefore(b, box.querySelector('.pe-tools'));
    return b;
  }

  function addX(pill){
    if (pill.querySelector('.pe-x')) return;
    var x = document.createElement('span');
    x.className = 'pe-x'; x.setAttribute('role', 'button'); x.setAttribute('aria-label', 'Remove this option'); x.textContent = '\u00d7';
    pill.appendChild(x);
  }
  function labelOf(pill){ return pill.title || pill.getAttribute('data-label') || pill.textContent.replace(/\u00d7$/, '').trim(); }

  function setEditing(box, on){
    box.classList.toggle('pe-editing', on);
    var tools = box.querySelector('.pe-tools'), toggle = tools.querySelector('.pe-toggle');
    toggle.textContent = on ? 'Done' : 'Edit';
    toggle.setAttribute('aria-pressed', on ? 'true' : 'false');
    var pills = box.querySelectorAll('.pill');
    for (var i = 0; i < pills.length; i++){
      if (on) addX(pills[i]);
      else { var x = pills[i].querySelector('.pe-x'); if (x) x.parentNode.removeChild(x); }
    }
    var add = tools.querySelector('.pe-add');
    if (on && !add){
      add = document.createElement('input');
      add.className = 'pe-add'; add.type = 'text'; add.placeholder = 'Add your own, Enter'; add.setAttribute('aria-label', 'Add your own option');
      add.addEventListener('keydown', function(ev){
        if (ev.key !== 'Enter') return;
        ev.preventDefault();
        var label = add.value.trim(); if (!label) return;
        addX(ownPill(box, label)); add.value = ''; persist(box);
      });
      tools.insertBefore(add, toggle);
      add.focus();
    } else if (!on && add) add.parentNode.removeChild(add);
  }

  function enhance(box){
    if (box.querySelector('.pe-tools') || box.classList.contains('pills-retired')) return;
    var tools = document.createElement('span'); tools.className = 'pe-tools';
    var toggle = document.createElement('button'); toggle.type = 'button'; toggle.className = 'pe-btn pe-toggle';
    toggle.textContent = 'Edit'; toggle.setAttribute('aria-pressed', 'false'); toggle.title = 'Change, remove or add options';
    toggle.addEventListener('click', function(){ setEditing(box, !box.classList.contains('pe-editing')); });
    tools.appendChild(toggle); box.appendChild(tools);
    box._peOrig = Array.prototype.map.call(box.querySelectorAll('.pill:not(.pe-own)'), labelOf);
    loadKept().then(function(all){   // the row as you left it
      var edit = all[keyOf(box)]; if (!edit) return;
      Array.prototype.forEach.call(box.querySelectorAll('.pill:not(.pe-own)'), function(p){
        if ((edit.removed || []).indexOf(labelOf(p)) >= 0) p.parentNode.removeChild(p);
      });
      (edit.added || []).forEach(function(label){ ownPill(box, label); });
    });
    // While editing, a tap never sends: x removes, the pill's words go to the composer.
    box.addEventListener('click', function(ev){
      if (!box.classList.contains('pe-editing')) return;
      var pill = ev.target.closest && ev.target.closest('.pill'); if (!pill) return;
      ev.stopImmediatePropagation(); ev.preventDefault();
      if (ev.target.classList.contains('pe-x')){ pill.parentNode.removeChild(pill); persist(box); return; }
      var input = document.getElementById('input');
      if (input){ input.value = labelOf(pill); input.dispatchEvent(new Event('input', {bubbles: true})); input.focus(); }
    }, true);
  }

  function scan(){
    var stale = document.querySelectorAll('.pills-retired .pe-tools');
    for (var j = 0; j < stale.length; j++) stale[j].parentNode.removeChild(stale[j]);
    var boxes = document.querySelectorAll('.pills:not(.pills-retired)');
    for (var i = 0; i < boxes.length; i++) if (boxes[i].querySelector('.pill')) enhance(boxes[i]);
  }
  var pending = false;
  new MutationObserver(function(){
    if (pending) return; pending = true;
    requestAnimationFrame(function(){ pending = false; scan(); });
  }).observe(document.body, {childList: true, subtree: true});
  scan();
})();
