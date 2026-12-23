/* CROSS-SURFACE PILLS — the one reconcile pass both windows run.
   The server holds the truth (harness/pill_sync.py): one active group per
   channel, the first tap wins, every later tap is told what settled it. These
   helpers let a window tag its .pills box with the group it belongs to, retire
   a settled card in place, and mirror the same truth on every reload. */
(function () {
  'use strict';
  function note(rec) {
    var choice = String((rec && rec.choice) || '').trim() || 'answered';
    var surface = String((rec && rec.surface) || '').trim() || 'elsewhere';
    return '\u2713 ' + choice + ' \u00b7 via ' + surface;
  }
  function idOf(box) {
    return (box && box.getAttribute && box.getAttribute('data-pill-group-id')) || '';
  }
  function tag(box, gid) {
    if (box && gid && box.setAttribute) box.setAttribute('data-pill-group-id', String(gid));
    return box;
  }
  // Retire a card in place: no button stays clickable, and the card says what
  // was chosen and where — the same line on every surface that shows it.
  function retire(box, rec) {
    if (!box) return box;
    var btns = box.querySelectorAll('button.pill:not([disabled])');
    for (var i = 0; i < btns.length; i++) {
      btns[i].disabled = true;
      if (btns[i].parentNode) btns[i].parentNode.removeChild(btns[i]);
    }
    box.classList.add('pills-retired');
    var line = box.querySelector('.pills-settled');
    if (!line) {
      line = document.createElement('div');
      line.className = 'pills-settled';
      box.appendChild(line);
    }
    line.textContent = note(rec);
    return box;
  }
  function drop(box) { if (box && box.parentNode) box.parentNode.removeChild(box); }
  function settledFor(recs, gid) {
    for (var i = 0; i < (recs || []).length; i++) {
      if (recs[i] && recs[i].id === gid) return recs[i];
    }
    return null;
  }
  // Reconcile ONE state view ({"active": ..., "settled": [...]}) against what
  // is on screen: the live group keeps its buttons, an answered one retires.
  function reconcile(state) {
    if (!state) return;
    var active = state.active || null;
    var activeId = (active && active.id) || '';
    var recs = state.settled || [];
    var boxes = document.querySelectorAll('.pills');
    for (var i = 0; i < boxes.length; i++) {
      var box = boxes[i], gid = idOf(box);
      if (activeId && (!gid || gid === activeId)) { tag(box, activeId); continue; }
      var rec = gid ? settledFor(recs, gid) : null;
      // An on-screen card with no group id still belongs to the newest group:
      // without this, an untagged box never retires when settlement arrives.
      if (!rec && !gid && !activeId && recs.length > 0 && !box.classList.contains('pills-retired')) {
        rec = (i === boxes.length - 1) ? recs[recs.length - 1] : { id: 'settled-old', outcome: 'superseded' };
        if (rec && rec.id) tag(box, rec.id);
      }
      if (!rec) continue;
      if (rec.outcome === 'chosen') retire(box, rec); else drop(box);
    }
  }
  var seen = {};
  // Reconcile against the server's own truth whenever this window comes back
  // into view: a group answered on Discord retires here too, in place.
  function syncFromServer() {
    try {
      fetch('/api/approvals?include_closed=1', { headers: { Accept: 'application/json' } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { if (d && d.pills) reconcile(d.pills); })
        .catch(function () {});
    } catch (e) { /* a window without fetch is not a window we serve */ }
  }
  if (document.addEventListener) {
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'visible') syncFromServer();
    });
    window.addEventListener('focus', syncFromServer);
  }
  window.AePillSync = {
    note: note, idOf: idOf, tag: tag, retire: retire, drop: drop,
    settledFor: settledFor, reconcile: reconcile,
    // Each settlement is acted on once per page life.
    firstUnseen: function (recs) {
      var out = [];
      for (var i = 0; i < (recs || []).length; i++) {
        var r = recs[i];
        if (!r || !r.id || seen[r.id]) continue;
        seen[r.id] = true;
        out.push(r);
      }
      return out;
    }
  };
})();
