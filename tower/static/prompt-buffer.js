/* ── THE HELD THOUGHT: the harness tray for prompts written during a turn ────
 * While a turn runs, Enter in the composer HOLDS the prompt instead of sending
 * it. The harness keeps it (POST /api/chat/buffer), stamped with a sha256, the
 * turn it was written during, and the time. When the harness says the turn has
 * ended (GET /api/chat/buffer: turn.running false), this tray opens and lays
 * the held prompts out in the order written. Each: Discard, Insert alongside
 * (rides with the operator's next send), or Carry on (sent on its own now).
 * With two or more held, the head offers "Send all N as one": every held
 * prompt, in order, with its images, becomes the next turn in one send.
 * While the composer holds screenshots, each slip also offers Attach, which
 * moves them onto that held prompt (POST /api/chat/buffer/attach).
 *
 * The tray is harness furniture, not conversation: it docks above the composer,
 * apart from the thread, and never paints a pill in it. Its lamp always says
 * whether a turn is running or has ended. Interrupt (the reins) bypasses the
 * buffer entirely.
 *
 * HER OWN WAKE (harness/wake_hold.py, GET /api/chat/buffer: wake): from 90s
 * before a self-wake (heartbeat, live wake) fires until her own turn ends,
 * Enter holds too, and the lamp says why ("Heartbeat in 74s"). When that hold
 * clears, the prompts held for it go as one message on their own, unless the
 * composer has a draft or a send is in flight: then they wait in the tray.
 * A wake waiting on drones does not hold; the lamp only says what it waits on.
 * While the body does not answer at all (a restart), Enter keeps the prompt on
 * this page and hands it to the buffer the moment the body is back, so a
 * restart-and-wake never eats a message. Every poll is told to the countdown
 * (signal-wake-ring.js) as an 'ae:harness-clock' event: {wake, down, offline}.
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
  var state = {turn: {running: false, turn_id: null}, held: [], drones_running: 0, wake: null};
  var wasHush = false;
  var receivedAt = 0;       // when the last poll answered; the wake countdown counts from it
  var down = null;          // when the body stopped answering (a restart), or null
  var offline = [];         // prompts written while it was down, kept on this page
  var riders = [];          // shas the operator chose to insert alongside
  var lastRide = null;      // the riders of the send in flight, for the badge
  var wasRunning = false, completeUntil = 0, timer = null, tray = null, placeholder = null;
  // The interrupt's visible state: interrupting → forcing (past the server's
  // grace) → cancelled, or failed with the reason. Never silent.
  var halt = null;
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
    if(halt && /^(interrupting|forcing|failed-pending)$/.test(halt.phase) &&
       !(running && d.turn.turn_id === halt.turn)){
      halt.phase = 'cancelled';
      completeUntil = Date.now() + 4000;
    }
    if(halt && halt.phase === 'interrupting' && halt.forceAt && Date.now() >= halt.forceAt) halt.phase = 'forcing';
    if(halt && ((halt.phase === 'cancelled' && Date.now() >= completeUntil) ||
                (halt.phase === 'failed' && running && d.turn.turn_id !== halt.turn))) halt = null;
    var opened = wasRunning && !running && (d.held || []).length > 0;
    wasRunning = running;
    var hushNow = !!(d.wake && d.wake.hold);
    var woke = wasHush && !hushNow;
    wasHush = hushNow;
    state = d;
    receivedAt = Date.now();   // kept OFF the state, so it never changes the paint signature
    if(woke && !running) sendWoken();
    var known = {};
    (d.held || []).forEach(function(h){ known[h.sha] = true; });
    riders = riders.filter(function(s){ return known[s]; });
    hintComposer(running || hushNow);
    // Repaint only when what the tray SHOWS changes. A countdown's seconds tick
    // in place (tickHead); a full rebuild every poll made the tray blink.
    var w = d.wake || {};
    var sig = JSON.stringify([d.turn, d.held, d.drones_running, [w.hold, w.phase, w.kind, w.drones],
                              riders, Date.now() < completeUntil, composerShots(), halt]);
    if(sig === painted && !opened) return;
    painted = sig;
    render(opened);
  }

  function sync(){
    return api('/api/chat/buffer').then(function(d){
      if(down){ var gone = Date.now() - down; down = null; flushOffline(); tell(d, gone); }
      apply(d);
      tell(d);
    }, function(e){
      if(e instanceof TypeError && !down) down = Date.now();   // no answer at all, not a refusal
      tell(state);
    }).catch(function(){});
  }
  function tell(d, back){
    try {
      document.dispatchEvent(new CustomEvent('ae:harness-clock', {detail: {
        wake: (d && d.wake) || null, down: down, offline: offline.length, back: back || null}}));
    } catch(e) {}
  }
  // The body is back: what was written while it was down goes to the buffer,
  // in order, where the harness stamps it (and seals it for a wake, if one is due).
  function flushOffline(){
    var go = offline;
    offline = [];
    go.reduce(function(p, o){
      return p.then(function(){
        return api('/api/chat/buffer', {text: o.text, images: o.images}).then(apply).catch(function(e){ say(e.message, true); });
      });
    }, Promise.resolve());
  }
  function schedule(){
    clearTimeout(timer);
    var w = state.wake || {};
    var live = down || state.turn.running || (state.held || []).length || Date.now() < completeUntil ||
               w.hold || w.phase || (w.next_s != null && w.next_s <= (w.window_s || 90) + 10);
    timer = setTimeout(function(){
      (document.hidden ? Promise.resolve() : sync()).then(schedule);
    }, live ? 1500 : 5000);
  }

  function hintComposer(running){
    var i = input();
    if(!i) return;
    if(placeholder === null) placeholder = i.placeholder;
    i.placeholder = hush() && !state.turn.running ? hushLine() + ' — Enter holds this until her turn ends.'
                  : running ? 'Turn running — Enter holds this thought for later. ⏹ interrupts.' : placeholder;
    i.classList.toggle('held-mode', running);
  }

  function render(opened){
    if(!mount()) return;
    var running = !!state.turn.running;
    var held = state.held || [];
    var complete = !running && Date.now() < completeUntil;
    var w = state.wake || {}, hushed = hush() && !running;
    tray.hidden = !(running || held.length || complete);   // her wake's clock alone: signal-wake-ring.js
    if(tray.hidden) return;
    // Her own turn holds the tray steady ('held'): no pulsing lamp, no marching rail.
    tray.setAttribute('data-turn', running ? 'running' : hushed ? 'held' : 'ended');
    tray.textContent = '';

    var head = el('header', 'ht-head');
    head.appendChild(el('span', 'ht-lamp'));
    head.appendChild(el('span', 'ht-tag', 'Harness'));
    head.appendChild(el('span', 'ht-state', running ? 'Turn running' : hushed ? 'Held · ' + hushLine()
                                           : w.phase === 'drones' ? w.kind + ' waits on ' + w.drones + ' drone' + (w.drones === 1 ? '' : 's')
                                           : 'Turn complete'));
    var sub = hushed
      ? (held.length ? held.length + ' held · sent as one when her turn ends' : 'Enter holds your message until her turn ends. Nothing is lost.')
      : (w.phase === 'drones' && !running && !held.length) ? 'It fires once they report. Your messages go through meanwhile.'
      : running
      ? (held.length ? held.length + ' held · sealed until the turn ends' : 'Enter holds your next thought. Nothing reaches the mind mid-turn.')
      : (held.length ? held.length + ' held prompt' + (held.length === 1 ? '' : 's') + ' written while it ran — your call'
                     : 'Nothing held.');
    head.appendChild(el('span', 'ht-sub', sub));
    if(state.drones_running){
      head.appendChild(el('span', 'ht-drones', state.drones_running + ' drone' + (state.drones_running === 1 ? '' : 's') +
        ' still at work · reports return as their own turn'));
    }
    head.appendChild(el('span', 'ht-spacer'));
    var mine = halt && halt.turn === state.turn.turn_id;
    if(running){
      var busy = mine && (halt.phase === 'interrupting' || halt.phase === 'forcing');
      var stop = el('button', 'ht-btn ht-interrupt',
        busy ? (halt.phase === 'forcing' ? 'Forcing…' : 'Interrupting…')
             : (mine && halt.phase === 'failed' ? '⏹ Try again' : '⏹ Interrupt turn'));
      stop.type = 'button';
      stop.title = 'Pull the reins now. Bypasses the buffer.';
      stop.disabled = !!busy;
      stop.onclick = interrupt;
      head.appendChild(stop);
    } else if(held.length > 1){
      // Plus them together: every held prompt, in the order written, with all
      // their images, goes as ONE next turn (and with the composer's draft,
      // when there is one). Same compose path as Carry on, so the harness note
      // and the image cap apply unchanged.
      var plus = el('button', 'ht-btn ht-carry ht-plus', '\uff0b Send all ' + held.length + ' as one \u21b5');
      plus.type = 'button';
      plus.title = 'Combine every held prompt, in the order written, into your next turn.';
      plus.disabled = held.some(function(h){ return !h.ready; });
      plus.onclick = sendAll;
      head.appendChild(plus);
      var all = el('button', 'ht-btn ht-quiet', 'Discard all');
      all.type = 'button';
      all.onclick = function(){ api('/api/chat/buffer/discard', {all: true}).then(apply).catch(function(e){ say(e.message, true); }); };
      head.appendChild(all);
    }
    tray.appendChild(head);

    if(held.length){
      var stack = el('ol', 'ht-stack');
      held.forEach(function(h){ stack.appendChild(slip(h, running || hushed, hushed)); });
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
    var note = el('div', 'ht-note');
    if(halt){
      note.textContent = {
        interrupting: 'Interrupting: the turn stops at its next safe point.',
        forcing: 'Forcing: the turn did not stop in time, so it is being cancelled.',
        cancelled: 'Turn cancelled.',
        failed: 'Could not interrupt: ' + (halt.reason || 'unknown error')
      }[halt.phase] || '';
      note.classList.toggle('bad', halt.phase === 'failed');
    }
    tray.appendChild(note);
    if(opened){
      tray.classList.remove('ht-opened');
      void tray.offsetWidth;
      tray.classList.add('ht-opened');
      // The open sweep plays once. Left on, every later repaint would replay it.
      setTimeout(function(){ if(tray) tray.classList.remove('ht-opened'); }, 1300);
    }
  }

  function slip(h, running, hushed){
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
      (h.wake ? ' · held for her ' + String(h.wake).toLowerCase() :
       h.turn_id ? ' · during turn ' + String(h.turn_id).slice(0, 8) + (sealed || hushed ? '' : ' (ended)') : ' · between turns') +
      (hushed && !sealed ? ' · waits for her ' + String((state.wake || {}).kind || 'own').toLowerCase() + ' turn' : '') +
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
    // A screenshot added to the composer after the thought was held can join
    // it here, sealed or not: the harness keeps the thought's stamp and marks
    // the images as added later.
    var pending = composerShots();
    if(pending){
      var room = 5 - (h.image_count || 0);
      act('Attach ' + pending + ' image' + (pending === 1 ? '' : 's'), 'ht-attach', function(){ attachTo(h); }, false);
      var ab = acts.lastChild;
      ab.title = pending > room
        ? 'This held prompt has room for ' + Math.max(0, room) + ' more image' + (room === 1 ? '' : 's') + ' (5 at most).'
        : 'Move the composer\u2019s image' + (pending === 1 ? '' : 's') + ' onto held prompt ' + h.position + '.';
      ab.disabled = pending > room;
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

  function composerShots(){ return window.AeAttach && window.AeAttach.count ? window.AeAttach.count() : 0; }

  function attachTo(h){
    if(!window.AeAttach) return;
    var shots = window.AeAttach.take();
    if(!shots.length) return;
    api('/api/chat/buffer/attach', {sha: h.sha, images: shots.map(function(a){ return a.data; })}).then(function(d){
      apply(d);
      say(shots.length + ' image' + (shots.length === 1 ? '' : 's') + ' attached to held prompt ' + h.position + '.');
    }).catch(function(e){ window.AeAttach.put(shots); say(e.message, true); });
  }

  // Carry on sends this prompt now, and every prompt marked to ride goes with
  // it, in the order written: a rider is never left behind in the tray.
  function carry(h){
    send((state.held || []).filter(function(x){ return x.sha === h.sha || riders.indexOf(x.sha) >= 0; }));
  }

  // Send all as one: with a draft (text or screenshots) in the composer, every
  // held prompt rides with it through the page's own send; without one, they
  // are carried on together as the next turn.
  function sendAll(){
    var held = state.held || [];
    if(!held.length) return;
    var i = input();
    var draft = (i && i.value.trim()) || (window.AeAttach && window.AeAttach.count && window.AeAttach.count());
    if(draft && !pageBusy()){
      riders = held.map(function(h){ return h.sha; });
      var b = document.getElementById('send');
      if(b){ b.click(); return; }
    }
    send(held);
  }

  function send(go){
    if(typeof window.AeSendWire !== 'function' || !go.length) return;
    if(pageBusy()){ say('A turn is running. Held prompts open when it ends.', true); return; }
    api('/api/chat/buffer/compose', {shas: go.map(function(x){ return x.sha; }), message: ''}).then(function(d){
      riders = [];
      lastRide = go;
      window.AeSendWire(go.map(function(x){ return x.text; }).filter(Boolean).join('\n\n'), d.message, true, d.images);
      apply(d);
    }).catch(function(e){ say(e.message, true); sync(); });
  }

  // The tray head's countdown, updated in place: no rebuild, no blink.
  function tickHead(){
    var st = tray && !tray.hidden && tray.querySelector('.ht-state');
    if(st && !state.turn.running && st.textContent.indexOf('Held · ') === 0) st.textContent = 'Held · ' + hushLine();
  }
  function hush(){ return !!(state.wake && state.wake.hold); }
  function hushLine(){
    var w = state.wake || {};
    // Counted from receipt and rounded up, exactly as signal-wake-ring.js does.
    if(w.phase === 'due') return w.kind + ' in ' + Math.max(0, Math.ceil(w.seconds - (Date.now() - (receivedAt || Date.now())) / 1000)) + 's';
    if(w.phase === 'firing') return w.kind + ' starting';
    return (w.kind || 'Her') + ' turn running';
  }
  // The hold for her own wake has cleared: what was held for it goes as one.
  function sendWoken(){
    var go = (state.held || []).filter(function(h){ return h.wake && h.ready; });
    var i = input();
    if(!go.length || pageBusy() || (i && i.value.trim())) return;
    send(go);
  }

  function pageBusy(){ return !!(window.AeSendWire && window.AeSendWire.busy && window.AeSendWire.busy()); }

  function interrupt(){
    var t = state.turn.turn_id;
    if(!t || (halt && halt.turn === t && halt.phase !== 'failed')) return;
    halt = {turn: t, phase: 'interrupting'};
    render(false);
    api('/api/chat/halt', {turn_id: t}).then(function(d){
      if(d && d.halted){
        halt.forceAt = Date.now() + (Number(d.grace_s) || 15) * 1000;
      } else {
        halt.reason = 'the harness no longer sees this turn running; reload the page.';
        halt.phase = 'failed-pending';
      }
    }).catch(function(e){
      halt = {turn: t, phase: 'failed', reason: (e && e.message) || 'request failed'};
    }).then(sync).then(function(){
      // halted:false and the turn really is still running here → say so;
      // if it had already ended, apply() has already marked it cancelled.
      if(halt && halt.phase === 'failed-pending') halt.phase = 'failed';
      painted = ''; apply(state);
    });
  }

  // sendMsg's seam. While a turn runs, a prompt is held. After it, held
  // prompts the operator chose to insert ride with this send.
  function intercept(text, busy){
    if(down){
      var kept = window.AeAttach ? window.AeAttach.take() : [];
      if(!text && !kept.length) return false;
      offline.push({text: text, images: kept.map(function(a){ return a.data; })});
      var j = input();
      if(j){ j.value = ''; j.dispatchEvent(new Event('input')); }
      tell(state);
      return true;
    }
    if(busy || hush()){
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
  // The composer's screenshots change outside this file: repaint the slips'
  // Attach buttons when the attach bar does.
  function watchAttach(){
    var bar = document.getElementById('attachbar');
    if(!bar || typeof MutationObserver !== 'function') return;
    new MutationObserver(function(){ apply(state); }).observe(bar, {childList: true});
  }
  function boot(){
    mount(); watchAttach(); sync().then(schedule);
    setInterval(function(){ if(hush()){ hintComposer(true); tickHead(); } }, 250);   // counts with the ring
  }
  if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
