/* ── THE HELD THOUGHT: the harness tray for prompts written during a turn ────
 * While a turn runs, Enter in the composer HOLDS the prompt instead of sending
 * it. The harness keeps it (POST /api/chat/buffer), stamped with a sha256, the
 * turn it was written during, and the time. When the harness says the turn has
 * ended (GET /api/chat/buffer: turn.running false), this tray opens and lays
 * the held prompts out in the order written. Each: Discard, Insert alongside
 * (rides with the operator's next send), or Carry on (sent on its own now).
 *
 * The tray is harness furniture, not conversation: it docks above the composer,
 * apart from the thread, and never paints a pill in it. Its lamp always says
 * whether a turn is running or has ended. Interrupt (the reins) bypasses the
 * buffer entirely.
 *
 * Seams with chat.html (kept small: the template is at its line ceiling):
 *   AeHold.intercept(text, busy)  called by sendMsg; true when the tray took it
 *   AeHold.badge()                a note for the user bubble when held text rode
 *   AeHold.sync()                 called by finish() at the end of a turn
 *   window.AeSendWire(display, wire, keepDraft, images)  chat.html's send, given
 *                                 the composed wire text and held screenshots
 *   window.AeAttach.take() / .put(list) / .count()  the composer's pending screenshots
 *   window.AeSendWire.busy()      true while the page's own turn is in flight
 * Every string lands through textContent, never as markup.
 * ────────────────────────────────────────────────────────────────────────── */
(function(){
  var state = {turn: {running: false, turn_id: null}, held: [], drones_running: 0};
  var riders = [];          // shas the operator chose to insert alongside
  var lastRide = null;      // the riders of the send in flight, for the badge
  var wasRunning = false, completeUntil = 0, timer = null, tray = null, placeholder = null;
  var painted = '', openFolds = {};   // repaint only on change; keep fold-outs open across repaints

  function el(tag, cls, text){
    var e = document.createElement(tag);
    if(cls) e.className = cls;
    if(text != null) e.textContent = text;
    return e;
  }
  function api(path, body){
    var opt = body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'},
                                          body: JSON.stringify(body)};
    return fetch(path, opt).then(function(r){
      return r.json().then(function(d){ if(!r.ok) throw new Error((d && d.error) || 'request failed'); return d; });
    });
  }
  function say(text, bad){
    var n = tray && tray.querySelector('.ht-note');
    if(!n) return;
    n.textContent = text || '';
    n.classList.toggle('bad', !!bad);
  }
  function input(){ return document.getElementById('input'); }

  function mount(){
    if(tray) return tray;
    var composer = document.querySelector('.chatcol .composer');
    if(!composer) return null;
    tray = el('section', 'held-tray');
    tray.id = 'heldTray';
    tray.hidden = true;
    tray.setAttribute('role', 'region');
    tray.setAttribute('aria-label', 'Harness: held prompts');
    tray.setAttribute('aria-live', 'polite');
    var tide = document.getElementById('tide');   // the drones' panel keeps its berth on the composer
    var before = (tide && tide.parentNode === composer.parentNode) ? tide : composer;
    composer.parentNode.insertBefore(tray, before);
    return tray;
  }

  function apply(d){
    if(!d || !d.turn) return;
    var running = !!d.turn.running;
    if(wasRunning && !running) completeUntil = Date.now() + 4000;
    var opened = wasRunning && !running && (d.held || []).length > 0;
    wasRunning = running;
    state = d;
    var known = {};
    (d.held || []).forEach(function(h){ known[h.sha] = true; });
    riders = riders.filter(function(s){ return known[s]; });
    hintComposer(running);
    var sig = JSON.stringify([d, riders, Date.now() < completeUntil]);
    if(sig === painted && !opened) return;
    painted = sig;
    render(opened);
  }

  function sync(){
    return api('/api/chat/buffer').then(apply).catch(function(){});
  }
  function schedule(){
    clearTimeout(timer);
    var live = state.turn.running || (state.held || []).length || Date.now() < completeUntil;
    timer = setTimeout(function(){
      (document.hidden ? Promise.resolve() : sync()).then(schedule);
    }, live ? 1500 : 5000);
  }

  function hintComposer(running){
    var i = input();
    if(!i) return;
    if(placeholder === null) placeholder = i.placeholder;
    i.placeholder = running ? 'Turn running — Enter holds this thought for later. ⏹ interrupts.' : placeholder;
    i.classList.toggle('held-mode', running);
  }

  function render(opened){
    if(!mount()) return;
    var running = !!state.turn.running;
    var held = state.held || [];
    var complete = !running && Date.now() < completeUntil;
    tray.hidden = !(running || held.length || complete);
    if(tray.hidden) return;
    tray.setAttribute('data-turn', running ? 'running' : 'ended');
    tray.textContent = '';

    var head = el('header', 'ht-head');
    head.appendChild(el('span', 'ht-lamp'));
    head.appendChild(el('span', 'ht-tag', 'Harness'));
    head.appendChild(el('span', 'ht-state', running ? 'Turn running' : 'Turn complete'));
    var sub = running
      ? (held.length ? held.length + ' held · sealed until the turn ends' : 'Enter holds your next thought. Nothing reaches the mind mid-turn.')
      : (held.length ? held.length + ' held prompt' + (held.length === 1 ? '' : 's') + ' written while it ran — your call'
                     : 'Nothing held.');
    head.appendChild(el('span', 'ht-sub', sub));
    if(state.drones_running){
      head.appendChild(el('span', 'ht-drones', state.drones_running + ' drone' + (state.drones_running === 1 ? '' : 's') +
        ' still at work · reports return as their own turn'));
    }
    head.appendChild(el('span', 'ht-spacer'));
    if(running){
      var stop = el('button', 'ht-btn ht-interrupt', '⏹ Interrupt turn');
      stop.type = 'button';
      stop.title = 'Pull the reins now. Bypasses the buffer.';
      stop.onclick = interrupt;
      head.appendChild(stop);
    } else if(held.length > 1){
      var all = el('button', 'ht-btn ht-quiet', 'Discard all');
      all.type = 'button';
      all.onclick = function(){ api('/api/chat/buffer/discard', {all: true}).then(apply).catch(function(e){ say(e.message, true); }); };
      head.appendChild(all);
    }
    tray.appendChild(head);

    if(held.length){
      var stack = el('ol', 'ht-stack');
      held.forEach(function(h){ stack.appendChild(slip(h, running)); });
      tray.appendChild(stack);
    }
    if(riders.length){
      var r = el('div', 'ht-riders');
      r.appendChild(el('span', null, riders.length + ' held prompt' + (riders.length === 1 ? '' : 's') +
        ' will ride with your next send, marked as written before the result.'));
      var undo = el('button', 'ht-btn ht-quiet', 'Cancel');
      undo.type = 'button';
      undo.onclick = function(){ riders = []; render(false); };
      r.appendChild(undo);
      tray.appendChild(r);
    }
    tray.appendChild(el('div', 'ht-note'));
    if(opened){
      tray.classList.remove('ht-opened');
      void tray.offsetWidth;
      tray.classList.add('ht-opened');
    }
  }

  function slip(h, running){
    var sealed = !h.ready;
    var li = el('li', 'ht-slip' + (sealed ? ' sealed' : '') + (riders.indexOf(h.sha) >= 0 ? ' riding' : ''));
    li.setAttribute('data-sha', h.sha);
    li.appendChild(el('div', 'ht-ord', String(h.position)));
    var main = el('div', 'ht-main');
    var meta = el('div', 'ht-meta');
    var sha = el('code', 'ht-sha', h.short);
    sha.title = 'sha256 ' + h.sha;
    meta.appendChild(sha);
    meta.appendChild(el('span', null, ' · written ' + h.written +
      (h.turn_id ? ' · during turn ' + String(h.turn_id).slice(0, 8) + (sealed ? '' : ' (ended)') : ' · between turns') +
      (h.image_count ? ' · ' + h.image_count + ' image' + (h.image_count === 1 ? '' : 's') : '')));
    if(sealed) meta.appendChild(el('span', 'ht-seal', ' · sealed'));
    main.appendChild(meta);
    if(h.folded){
      var fold = el('details', 'ht-fold');
      fold.open = !!openFolds[h.sha];
      fold.addEventListener('toggle', function(){ openFolds[h.sha] = fold.open; });
      fold.appendChild(el('summary', 'ht-preview', h.preview));
      fold.appendChild(el('div', 'ht-full', h.text));
      main.appendChild(fold);
    } else {
      main.appendChild(el('div', 'ht-preview', h.preview || '(image only)'));
    }
    li.appendChild(main);

    var acts = el('div', 'ht-acts');
    function act(label, cls, fn, locked){
      var b = el('button', 'ht-btn ' + cls, label);
      b.type = 'button';
      b.disabled = !!locked;
      if(locked) b.title = 'Opens when the turn ends.';
      b.onclick = fn;
      acts.appendChild(b);
    }
    act('Discard', 'ht-quiet', function(){
      api('/api/chat/buffer/discard', {sha: h.sha}).then(apply).catch(function(e){ say(e.message, true); });
    }, false);
    var riding = riders.indexOf(h.sha) >= 0;
    act(riding ? 'Riding ✓' : 'Insert alongside', 'ht-insert' + (riding ? ' on' : ''), function(){
      if(riding) riders = riders.filter(function(s){ return s !== h.sha; });
      else riders.push(h.sha);
      render(false);
      var i = input(); if(i) i.focus();
    }, sealed);
    act('Carry on ↵', 'ht-carry', function(){ carry(h); }, sealed || running);
    li.appendChild(acts);
    return li;
  }

  // Carry on sends this prompt now, and every prompt marked to ride goes with
  // it, in the order written: a rider is never left behind in the tray.
  function carry(h){
    if(typeof window.AeSendWire !== 'function') return;
    if(pageBusy()){ say('A turn is running. Held prompts open when it ends.', true); return; }
    var go = (state.held || []).filter(function(x){ return x.sha === h.sha || riders.indexOf(x.sha) >= 0; });
    api('/api/chat/buffer/compose', {shas: go.map(function(x){ return x.sha; }), message: ''}).then(function(d){
      riders = [];
      lastRide = go;
      window.AeSendWire(go.map(function(x){ return x.text; }).filter(Boolean).join('\n\n'), d.message, true, d.images);
      apply(d);
    }).catch(function(e){ say(e.message, true); sync(); });
  }

  function pageBusy(){ return !!(window.AeSendWire && window.AeSendWire.busy && window.AeSendWire.busy()); }

  function interrupt(){
    var t = state.turn.turn_id;
    if(!t) return;
    say('Pulling the reins…');
    api('/api/chat/halt', {turn_id: t}).catch(function(){}).then(sync);
  }

  // sendMsg's seam. While a turn runs, a prompt is held. After it, held
  // prompts the operator chose to insert ride with this send.
  function intercept(text, busy){
    if(busy){
      var shots = window.AeAttach ? window.AeAttach.take() : [];   // held with the thought, cleared from the composer
      if(!text && !shots.length) return false;
      var i = input();
      api('/api/chat/buffer', {text: text, images: shots.map(function(a){ return a.data; })}).then(apply).catch(function(e){
        if(i && !i.value) i.value = text;
        if(shots.length) window.AeAttach.put(shots);
        say(e.message, true);
      });
      if(i){ i.value = ''; i.dispatchEvent(new Event('input')); }
      return true;
    }
    if(!riders.length) return false;
    var shas = riders.slice();
    var by = {};
    (state.held || []).forEach(function(h){ by[h.sha] = h; });
    // The composer's own screenshots ride this send too: the harness counts
    // them against the per-message cap before the tray lets go.
    var attached = window.AeAttach && window.AeAttach.count ? window.AeAttach.count() : 0;
    api('/api/chat/buffer/compose', {shas: shas, message: text, attached: attached}).then(function(d){
      riders = [];
      lastRide = shas.map(function(s){ return by[s]; }).filter(Boolean);
      window.AeSendWire(text, d.message, false, d.images);
      apply(d);
    }).catch(function(e){ say(e.message, true); sync(); });
    return true;
  }

  function badge(){
    var ride = lastRide;
    lastRide = null;
    if(!ride || !ride.length) return '';
    var wrap = el('div', 'ht-badge');
    wrap.textContent = '⎘ harness · ' + ride.length + ' held prompt' + (ride.length === 1 ? '' : 's') +
      ' sent, marked as written before the result: ' + ride.map(function(h){ return h.short; }).join(', ');
    return wrap.outerHTML;
  }

  window.AeHold = {intercept: intercept, badge: badge, sync: function(){ sync().then(schedule); }, _apply: apply};
  function boot(){ mount(); sync().then(schedule); }
  if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
