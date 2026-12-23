// COPY SELECTION, on every Tower page (was chat-only, docs/SPEC_convoy3.md S3):
// select words anywhere and a small "Copy" sits just under them. It copies
// exactly the selection through the browser's own copy (formatting kept),
// which also works on a plain-HTTP LAN address where navigator.clipboard is
// absent. Text fields keep their own copy and get no button, and so does any
// selection that touches an element marked data-secret.
// Loaded by aedelgard-nav.js, and directly by key.html and setup.html.
(function () {
  "use strict";
  function initCopySelection() {
    if (!document.body || document.getElementById("copySel")) return;
    const btn = document.createElement("button");
    btn.id = "copySel";
    btn.type = "button";
    btn.textContent = "Copy";
    btn.setAttribute("aria-label", "Copy selection");
    btn.style.cssText = "position:fixed;display:none;z-index:2147483000;padding:3px 10px;" +
      "font:600 12px/1.4 system-ui,sans-serif;border-radius:6px;cursor:pointer;" +
      "background:var(--surface-3,#14110d);color:var(--amber,#e8b878);" +
      "border:1px solid var(--amber,#e8b878);box-shadow:0 6px 18px -6px rgba(0,0,0,.6)";
    document.body.appendChild(btn);
    // A key, token or password on screen is marked data-secret. It keeps its
    // own deliberate Copy button; this floating one never offers it, so a
    // stray drag across a page can't put a secret on the clipboard.
    function touchesSecret(range, node) {
      if (node.closest && node.closest("[data-secret]")) return true;
      const marked = document.querySelectorAll("[data-secret]");
      for (let i = 0; i < marked.length; i++) if (range.intersectsNode(marked[i])) return true;
      return false;
    }
    function current() {
      const sel = window.getSelection();
      if (!sel || !sel.rangeCount || sel.isCollapsed || !sel.toString().trim()) return null;
      let node = sel.getRangeAt(0).commonAncestorContainer;
      if (node && node.nodeType === 3) node = node.parentNode;
      if (!node || node === btn || (node.closest && node.closest("input,textarea,[contenteditable=true]"))) return null;
      if (touchesSecret(sel.getRangeAt(0), node)) return null;
      return sel;
    }
    function hide() { btn.style.display = "none"; btn.textContent = "Copy"; }
    function place() {
      const sel = current();
      if (!sel) { hide(); return; }
      const rects = sel.getRangeAt(0).getClientRects();
      let r = rects.length ? rects[rects.length - 1] : sel.getRangeAt(0).getBoundingClientRect();
      if (!r.width && !r.height) {
        let n = sel.getRangeAt(0).commonAncestorContainer;
        if (n && n.nodeType === 3) n = n.parentNode;
        if (n && n.getBoundingClientRect) r = n.getBoundingClientRect();
      }
      btn.textContent = "Copy";
      btn.style.display = "block";
      const top = r.bottom + 6 + btn.offsetHeight > window.innerHeight ? r.top - btn.offsetHeight - 6 : r.bottom + 6;
      btn.style.left = Math.max(4, Math.min(r.left, window.innerWidth - btn.offsetWidth - 4)) + "px";
      btn.style.top = Math.max(4, top) + "px";
    }
    btn.addEventListener("mousedown", function (e) { e.preventDefault(); }); // keep the selection
    btn.addEventListener("click", function () {
      const sel = current();
      if (!sel) { hide(); return; }
      const text = sel.toString();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (_) {}
      const done = function () { btn.textContent = "Copied"; setTimeout(hide, 900); };
      if (ok) done();
      else if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, hide);
      else hide();
    });
    document.addEventListener("selectionchange", place);
    document.addEventListener("mouseup", place);
    window.addEventListener("scroll", hide, true);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initCopySelection);
  else initCopySelection();
})();
