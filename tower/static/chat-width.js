/* ════════════════════════════════════════════════════════════════════════
   chat-width.js — THE COLUMN WIDTH TOGGLE (Option C: Reading | Wide | Full).

   The width itself lives in aedelgard-chat.css as a --col-max preset on
   .chatcol, keyed off :root[data-col-width]. This file only chooses the mode
   and remembers it per browser (localStorage key: ae_col_width).

   Why the dataset goes on <html> and is written before first paint:
     • the preset must not come from :root's --col-max, so a livery that
       writes an inline :root{--col-max:1160px} cannot collapse the column;
     • applying it during head parse means the column never flashes at the
       wrong width, and the count is right the first time anything measures.

   Self-contained IIFE: no globals, no network, no dependency on any other
   script. Safe to load on the shared web face as well as the local body.
   ════════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var KEY = 'ae_col_width';
  var MODES = ['reading', 'wide', 'full'];
  var DEFAULT = 'wide';

  function normalize(value) {
    var v = String(value == null ? '' : value).trim().toLowerCase();
    return MODES.indexOf(v) === -1 ? DEFAULT : v;
  }

  function stored() {
    var raw = null;
    try { raw = window.localStorage.getItem(KEY); } catch (e) { raw = null; }
    return normalize(raw);
  }

  /* Paint the mode: <html data-col-width="…"> plus the button pressed states.
     persist=true only for a click, never for a restore. */
  function apply(mode, persist) {
    var m = normalize(mode);
    document.documentElement.setAttribute('data-col-width', m);
    document.documentElement.dataset.colWidth = m;

    var seg = document.getElementById('colWidthToggle');
    if (seg) {
      var btns = seg.querySelectorAll('[data-col-width]');
      for (var i = 0; i < btns.length; i++) {
        btns[i].setAttribute('aria-pressed', btns[i].getAttribute('data-col-width') === m ? 'true' : 'false');
      }
    }

    if (persist) {
      try { window.localStorage.setItem(KEY, m); } catch (e) { /* private mode: keep the visual only */ }
    }
  }

  /* IMMEDIATELY, during head parse: the column is the right width before the
     first style resolution, so nothing reflows and nothing flashes. */
  apply(stored(), false);

  function wire() {
    var seg = document.getElementById('colWidthToggle');
    if (!seg) return;
    seg.addEventListener('click', function (ev) {
      var node = ev.target;
      while (node && node !== seg && !(node.getAttribute && node.getAttribute('data-col-width'))) {
        node = node.parentNode;
      }
      if (!node || node === seg || !node.getAttribute) return;
      var mode = node.getAttribute('data-col-width');
      if (MODES.indexOf(mode) === -1) return;
      ev.preventDefault();
      apply(mode, true);
    });
    /* re-sync the buttons in case the markup shipped a stale pressed state */
    apply(document.documentElement.getAttribute('data-col-width') || stored(), false);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', wire);
  } else {
    wire();
  }

  /* Another tab changed the mode: follow it, do not write back. */
  window.addEventListener('storage', function (ev) {
    if (ev && ev.key && ev.key !== KEY) return;
    apply(stored(), false);
  });
})();
