/* ── THE REMEMBERED CHIPS ────────────────────────────────────────────────────
 * Under a reply: the memories that reply drew on, as chips. Open one to read
 * it in full, set it aside ("That's wrong"), or replace what it says.
 *
 * Reads only what the body already records:
 *   GET /api/recall/summary        which recent turns recalled which drawers (ids)
 *   GET /api/palace/locate?ids=    where each is filed, a short preview, status
 *   GET /api/recall/drawer?id=     one memory in full, when a chip is opened
 * and writes through the person's own guarded routes (tower/recall_routes.py):
 *   POST /api/recall/retire  {id, reason}
 *   POST /api/recall/update  {id, content}
 *
 * A reply that recalled nothing gets nothing. Nothing is fetched until the
 * reply scrolls into view. Every string lands through textContent, never as
 * markup. The look lives in /static/remembered.css.
 *
 * Exposed seam:  window.AeRemembered.attach(replyBodyElement, turnId, justFinished)
 * ─────────────────────────────────────────────────────────────────────────── */
(function () {
  "use strict";

  var MAX_CHIPS = 6;
  var SVG = "http://www.w3.org/2000/svg";
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var OFF = { historical: "Set aside. It is no longer recalled.",
              superseded: "Replaced by a newer memory." };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function head(s, n) {
    s = String(s || "").replace(/\s+/g, " ").trim();
    if (s.length <= n) return s;
    var cut = s.slice(0, n), sp = cut.lastIndexOf(" ");
    return (sp > n * 0.6 ? cut.slice(0, sp) : cut) + "…";   // end on a word when that costs little
  }
  function day(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
    if (!m) return "";
    var out = Number(m[3]) + " " + MONTHS[Number(m[2]) - 1];
    return Number(m[1]) === new Date().getFullYear() ? out : out + " " + m[1];
  }
  function getJSON(url) {
    return fetch(url).then(function (r) { return r.ok ? r.json() : null; });
  }
  function postJSON(url, body) {
    var h = { "Content-Type": "application/json" };
    var mt = document.querySelector('meta[name="ae-approval-token"]');
    var tok = mt ? (mt.getAttribute("content") || "").trim() : "";
    if (tok) h["X-Aedelgard-Approval-Token"] = tok;
    return fetch(url, { method: "POST", headers: h, body: JSON.stringify(body) })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (j) {
          return { ok: r.ok && j && j.ok === true, error: (j && j.error) || "It could not be changed." };
        });
      });
  }
  function icon() {
    var s = document.createElementNS(SVG, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "rem-ico");
    s.setAttribute("aria-hidden", "true");
    ["M5 20.5v-14h3V9h2.5V6.5h3V9H16V6.5h3v14z", "M10.5 20.5v-4a1.5 1.5 0 0 1 3 0v4"].forEach(function (d) {
      var p = document.createElementNS(SVG, "path"); p.setAttribute("d", d); s.appendChild(p);
    });
    return s;
  }
  // One summary for the whole chat, like the action counts: the page never
  // asks /api/recall per reply (that stays behind "View details"). A reply
  // that has just finished asks for a fresh summary, since it is not in the
  // one loaded with the history.
  var summary = null;
  function recalledIds(turn, fresh) {
    if (!summary || fresh) {
      summary = getJSON("/api/recall/summary").then(function (r) { return (r && r.turns) || {}; })
        .catch(function () { return {}; });
    }
    return summary.then(function (turns) {
      var ids = Object.prototype.hasOwnProperty.call(turns, turn) ? turns[turn] : [];
      return Array.isArray(ids) ? ids.map(String) : [];
    });
  }

  function markOff(chip, status) {
    chip.classList.add("rem-off");
    chip.setAttribute("data-status", status);
    chip.title = OFF[status] || "";
  }

  // ── the opened card: the memory's words, and the person's hand on it ──────
  function fillCard(card, chip, d, turn) {
    card.textContent = "";
    var where = [d.wing + " / " + d.room, d.hall];
    if (d.date) where.push("filed " + day(d.date));
    if (typeof d.confidence === "number") where.push("confidence " + Math.round(d.confidence * 100) + "%");
    card.appendChild(el("div", "rem-meta", where.join(" · ")));
    card.appendChild(el("div", "rem-text", (d.text || "") + (d.truncated ? "…" : "")));
    var note = el("div", "rem-note");
    var acts = el("div", "rem-acts");
    card.appendChild(note); card.appendChild(acts);

    function settled(status, words) {
      markOff(chip, status);
      acts.textContent = "";
      note.className = "rem-note rem-done";
      note.textContent = words;
    }
    if (d.status && d.status !== "active") { settled(d.status, OFF[d.status] || "No longer recalled."); return; }

    function form(field, verb, send) {
      acts.textContent = "";
      note.className = "rem-note"; note.textContent = "";
      var go = el("button", "rem-btn rem-primary", verb); go.type = "button";
      var no = el("button", "rem-btn", "Cancel"); no.type = "button";
      acts.appendChild(field); acts.appendChild(go); acts.appendChild(no);
      field.focus();
      no.addEventListener("click", buttons);
      go.addEventListener("click", function () {
        var v = field.value.trim();
        if (!v) { note.className = "rem-note rem-err"; note.textContent = field.getAttribute("data-empty"); return; }
        go.disabled = true;
        send(v).then(function (res) {
          go.disabled = false;
          if (!res.ok) { note.className = "rem-note rem-err"; note.textContent = res.error; }
        }).catch(function () {
          go.disabled = false;
          note.className = "rem-note rem-err"; note.textContent = "The body did not answer. Nothing was changed.";
        });
      });
    }
    function buttons() {
      acts.textContent = "";
      note.className = "rem-note"; note.textContent = "";
      var wrong = el("button", "rem-btn", "That’s wrong"); wrong.type = "button";
      var fix = el("button", "rem-btn", "Update it"); fix.type = "button";
      var open = el("a", "rem-btn rem-link", "Open in palace");
      open.href = "/palace#t=" + encodeURIComponent(turn);
      open.addEventListener("click", function (e) {
        if (window.AeOpenPage) { e.preventDefault(); window.AeOpenPage(open.getAttribute("href")); }
      });
      wrong.addEventListener("click", function () {
        var why = el("input", "rem-field"); why.type = "text"; why.maxLength = 200;
        why.placeholder = "Why is it wrong?"; why.setAttribute("aria-label", "Why is it wrong?");
        why.setAttribute("data-empty", "Say why, so the reason is kept with it.");
        form(why, "Set aside", function (v) {
          return postJSON("/api/recall/retire", { id: d.id, reason: v }).then(function (res) {
            if (res.ok) settled("historical", OFF.historical);
            return res;
          });
        });
      });
      fix.addEventListener("click", function () {
        var ta = el("textarea", "rem-field rem-area"); ta.value = d.text || ""; ta.rows = 4;
        ta.setAttribute("aria-label", "What it should say");
        ta.setAttribute("data-empty", "Write what it should say.");
        form(ta, "Save correction", function (v) {
          return postJSON("/api/recall/update", { id: d.id, content: v }).then(function (res) {
            if (res.ok) settled("superseded", "Replaced. The corrected memory is filed in the same room.");
            return res;
          });
        });
      });
      acts.appendChild(wrong); acts.appendChild(fix); acts.appendChild(open);
    }
    buttons();
  }

  function render(box, drawers, more, turn) {
    var row = el("div", "rem-row");
    var lbl = el("span", "rem-lbl"); lbl.appendChild(icon()); lbl.appendChild(document.createTextNode("Remembered"));
    row.appendChild(lbl);
    var card = el("div", "rem-card"); card.hidden = true;
    var openChip = null;
    drawers.forEach(function (d) {
      var when = day(d.date);
      var chip = el("button", "rem-chip", head(d.preview, 38) + (when ? " · " + when : ""));
      chip.type = "button"; chip.setAttribute("aria-expanded", "false");
      chip.setAttribute("data-id", d.id);
      if (d.status && d.status !== "active") markOff(chip, d.status);
      chip.addEventListener("click", function () {
        if (openChip) openChip.setAttribute("aria-expanded", "false");
        if (openChip === chip) { openChip = null; card.hidden = true; return; }
        openChip = chip; chip.setAttribute("aria-expanded", "true");
        card.hidden = false; card.textContent = "";
        card.appendChild(el("div", "rem-meta", "Opening…"));
        getJSON("/api/recall/drawer?id=" + encodeURIComponent(d.id)).then(function (full) {
          if (openChip !== chip) return;
          if (!full) { card.textContent = ""; card.appendChild(el("div", "rem-note rem-err", "This memory could not be read.")); return; }
          fillCard(card, chip, full, turn);
        }).catch(function () {
          if (openChip !== chip) return;
          card.textContent = ""; card.appendChild(el("div", "rem-note rem-err", "This memory could not be read."));
        });
      });
      row.appendChild(chip);
    });
    if (more > 0) row.appendChild(el("span", "rem-more", "+" + more + " more"));
    box.appendChild(row); box.appendChild(card);
    box.hidden = false;
  }

  function load(box, turn, fresh) {
    recalledIds(String(turn), fresh).then(function (ids) {
      if (!ids.length) { box.remove(); return null; }
      var shown = ids.slice(0, MAX_CHIPS);
      return getJSON("/api/palace/locate?ids=" + shown.map(encodeURIComponent).join(",")).then(function (list) {
        if (!Array.isArray(list) || !list.length) { box.remove(); return; }
        render(box, list, ids.length - shown.length, turn);
      });
    }).catch(function () { box.remove(); });
  }

  // fresh: true for a reply that has just finished (not yet in the summary).
  function attach(target, turn, fresh) {
    if (!target || !turn || target.querySelector(".rem")) return null;
    var box = el("div", "rem"); box.hidden = true; box.setAttribute("data-turn", String(turn));
    target.appendChild(box);
    if (!("IntersectionObserver" in window)) { load(box, turn, fresh); return box; }
    var io = new IntersectionObserver(function (entries) {
      if (entries.some(function (e) { return e.isIntersecting; })) { io.disconnect(); load(box, turn, fresh); }
    }, { rootMargin: "200px" });
    // a hidden box has no size to observe: watch the reply it sits in
    io.observe(target);
    return box;
  }

  window.AeRemembered = { attach: attach };
})();
