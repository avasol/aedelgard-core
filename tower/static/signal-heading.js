/**
 * THE HEADING CHIP — the heading picker, dressed as a chip with its own menu.
 *
 * The <select id="compassDial"> stays the single source of truth: it keeps its
 * value, its listeners, and every path that drives it (a script setting it, the
 * page rebuilding its options, a person choosing). It is only hidden from
 * sight. This file adds the chip that names the current heading and the menu
 * that lists the corridors, mirrors both from the select, and drives the
 * select exactly as a person would — it sets the value and dispatches a
 * bubbling 'change' event, so the page's own handler does the rest. It never
 * asks the body anything.
 *
 * It writes one thing into the select and nothing else: a heading the select
 * already held is put back when a rebuilt list no longer carries it, so that a
 * rebuild can never silently re-aim the mind. No value is ever invented here.
 */
(function () {
  "use strict";
  var field = document.getElementById("headingField");
  var dial = document.getElementById("compassDial");
  if (!field || !dial || document.getElementById("headingChip")) return;

  var COMPASS = '<circle cx="12" cy="12" r="9"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>';
  // a leading compass emoji or hollow circle (and the space after it) is not a name
  var LEAD = /^[\s\u00a0\u25cb\u25ce\u25ef\u2b24\u{1F9ED}]+/u;
  var EMPTY = "No heading";

  var CSS =
    "#compassDial{display:none !important}" +
    "#headingField > .sig-dial-ico{display:none}" +
    "#headingChip{display:inline-flex;align-items:center;gap:6px;height:30px;min-height:30px;" +
      "min-width:0;max-width:100%;box-sizing:border-box;padding:0 2px;border:0;background:none;" +
      "color:inherit;font:inherit;text-align:left;cursor:pointer}" +
    "#headingChip .ae-ico{width:15px;height:15px;flex-shrink:0;color:var(--faint)}" +
    "#headingChip:hover #headingName{color:var(--ink-strong)}" +
    "#headingChip:focus-visible{outline:2px solid var(--amber);outline-offset:1px;border-radius:4px}" +
    "#headingName{display:block;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}" +
    "#headingMenu{position:fixed;z-index:80;display:flex;flex-direction:column;gap:1px;" +
      "min-width:190px;max-width:300px;padding:6px;border:1px solid var(--line);" +
      "border-radius:var(--radius-md);background:var(--surface-3);" +
      "box-shadow:0 18px 40px -14px rgba(0,0,0,.7);" +
      "font:500 12.5px/1.2 var(--sans);color:var(--ink-dim);scrollbar-width:thin}" +
    "#headingMenu[hidden]{display:none}" +
    "#headingMenu [role=\"option\"]{display:block;width:100%;box-sizing:border-box;padding:7px 9px;" +
      "border:0;border-radius:6px;background:none;color:inherit;font:inherit;text-align:left;" +
      "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:pointer}" +
    "#headingMenu [role=\"option\"]:hover{background:rgba(var(--amber-rgb),.08);color:var(--ink-strong)}" +
    "#headingMenu [role=\"option\"][aria-selected=\"true\"]{background:rgba(var(--amber-rgb),.1);color:var(--amber)}" +
    "#headingMenu .hm-group{padding:7px 9px 3px;font:500 10px/1 var(--mono);letter-spacing:.08em;" +
      "text-transform:uppercase;color:var(--faint)}";

  var style = document.createElement("style");
  style.id = "headingChipStyle";
  style.textContent = CSS;
  document.head.appendChild(style);

  // ── the chip ───────────────────────────────────────────────────────────────
  var chip = document.createElement("button");
  chip.type = "button";
  chip.id = "headingChip";
  chip.setAttribute("aria-haspopup", "listbox");
  chip.setAttribute("aria-expanded", "false");
  chip.setAttribute("aria-label", "Heading — the open palace corridor");
  chip.innerHTML = '<svg class="ae-ico" viewBox="0 0 24 24" aria-hidden="true">' + COMPASS + "</svg>";
  var nameEl = document.createElement("span");
  nameEl.id = "headingName";
  chip.appendChild(nameEl);

  // ── the menu ───────────────────────────────────────────────────────────────
  var menu = document.createElement("div");
  menu.id = "headingMenu";
  menu.setAttribute("role", "listbox");
  menu.setAttribute("aria-label", "Headings");
  menu.hidden = true;

  field.insertBefore(chip, dial);
  field.appendChild(menu);

  function clean(text) {
    return String(text == null ? "" : text).replace(LEAD, "").trim();
  }

  // the name of one option: the empty heading says so in words
  function nameOf(opt) {
    if (opt.value === "") return EMPTY;
    var text = clean(opt.textContent);
    return text || opt.value;
  }

  function item(opt, current) {
    var value = opt.value;
    var b = document.createElement("button");
    b.type = "button";
    b.setAttribute("role", "option");
    b.dataset.value = value;
    b.textContent = nameOf(opt);
    b.setAttribute("aria-selected", value === current ? "true" : "false");
    b.addEventListener("click", function () { choose(value); });
    return b;
  }

  // one option per select option, in order; an optgroup becomes a label before
  // its own options so that nothing but the label is in the group's text
  function populate(current) {
    var frag = document.createDocumentFragment();
    var kids = dial.children;
    for (var i = 0; i < kids.length; i++) {
      var el = kids[i];
      if (el.tagName === "OPTGROUP") {
        var group = document.createElement("div");
        group.className = "hm-group";
        group.textContent = clean(el.label);
        frag.appendChild(group);
        for (var j = 0; j < el.children.length; j++) {
          frag.appendChild(item(el.children[j], current));
        }
      } else if (el.tagName === "OPTION") {
        frag.appendChild(item(el, current));
      }
    }
    menu.textContent = "";
    menu.appendChild(frag);
  }

  var aimedAt = "";                                  // the value the select held when we last looked

  function carries(value) {
    var opts = dial.options;
    for (var i = 0; i < opts.length; i++) { if (opts[i].value === value) return true; }
    return false;
  }

  function sync() {
    // The select keeps its value: when the list is rebuilt and the heading the
    // select is aimed at is not in the new list, the heading is put back. A
    // rebuilt list must never silently re-aim the mind — the page's own handler
    // is the only thing that decides where it points.
    if (aimedAt && dial.value !== aimedAt && !carries(aimedAt)) {
      var kept = document.createElement("option");
      kept.value = aimedAt;
      kept.textContent = aimedAt;
      dial.appendChild(kept);
      dial.value = aimedAt;
    }
    var current = dial.value;
    var opts = dial.options;
    var name = EMPTY;
    for (var i = 0; i < opts.length; i++) {
      if (opts[i].value === current && current !== "") { name = nameOf(opts[i]); break; }
    }
    nameEl.textContent = name;
    chip.setAttribute("aria-label", "Heading: " + name + " — click to choose another");
    populate(current);
    aimedAt = current;
  }

  // ── showing and hiding ─────────────────────────────────────────────────────
  function place() {
    var rect = chip.getBoundingClientRect();
    menu.style.position = "fixed";
    menu.style.top = Math.round(rect.bottom + 4) + "px";
    menu.style.left = "0px";
    menu.style.maxHeight = "";
    menu.hidden = false;
    var box = menu.getBoundingClientRect();
    var left = rect.left;
    if (left + box.width > innerWidth - 8) left = innerWidth - 8 - box.width;
    if (left < 8) left = 8;
    menu.style.left = Math.round(left) + "px";
    // never taller than the room below the chip; it scrolls instead
    var room = innerHeight - Math.round(rect.bottom + 4) - 8;
    if (room > 0 && box.height > room) {
      menu.style.maxHeight = Math.max(64, room) + "px";
      menu.style.overflowY = "auto";
    }
  }

  function open() {
    if (!menu.hidden) return;
    place();
    chip.setAttribute("aria-expanded", "true");
  }

  function close() {
    menu.hidden = true;
    menu.style.maxHeight = "";
    chip.setAttribute("aria-expanded", "false");
  }

  // choosing drives the select exactly as a person would: set the value, tell
  // the page it changed, and let the page's own handler do the rest
  function choose(value) {
    close();
    dial.value = value;
    dial.dispatchEvent(new Event("change", { bubbles: true }));
  }

  chip.addEventListener("click", function (e) {
    e.preventDefault();
    if (menu.hidden) open(); else close();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !menu.hidden) { e.stopPropagation(); close(); }
  }, true);
  document.addEventListener("click", function (e) {
    if (menu.hidden) return;
    if (chip.contains(e.target) || menu.contains(e.target)) return;
    close();
  }, true);
  window.addEventListener("resize", function () { if (!menu.hidden) place(); });

  // ── it follows the select, whichever way the select moves ──────────────────
  dial.addEventListener("change", sync);
  if (window.MutationObserver) {
    new MutationObserver(sync).observe(dial, {
      childList: true, subtree: true, characterData: true, attributes: true,
    });
  }
  sync();
})();
