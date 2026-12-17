/**
 * Aedelgard shell script: the livery (skin tokens), the chat shell's sidebar and
 * its in-place doors, and the embedded mode of the pages it frames.
 *
 * The old "uniform" sidebar that every standalone page used to grow (its route
 * list, command palette and status strip) is gone (2026-11-20): the chat shell
 * replaced it, and a page opened from the shell is framed in it (AeOpenPage).
 */
(function () {
  "use strict";

  function applySkinTokens(tokens) {
    if (!tokens || typeof tokens !== "object") {
      return;
    }
    const root = document.documentElement;
    for (const [key, value] of Object.entries(tokens)) {
      if (typeof key === "string" && key.startsWith("--")) {
        root.style.setProperty(key, value);
      }
    }
  }

  // THE LIVERY: the chosen colour set is re-declared on the document root, on
  // every Tower page. The last livery is remembered in this browser so a page
  // paints in it at once; the body is then asked, and its answer wins.
  const LIVERY_KEY = "ae.livery";
  function wear(id, tokens) {
    if (!id || !tokens) return;
    applySkinTokens(tokens);
    document.documentElement.setAttribute("data-livery", id);
  }
  function rememberLivery(id, tokens) {
    try { localStorage.setItem(LIVERY_KEY, JSON.stringify({ id: id, tokens: tokens })); } catch (e) {}
  }
  function initLivery() {
    try {
      const saved = JSON.parse(localStorage.getItem(LIVERY_KEY) || "null");
      if (saved) wear(saved.id, saved.tokens);
    } catch (e) {}
    fetch("/api/next-ui/livery", { method: "GET", headers: { Accept: "application/json" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !d.active || !d.tokens) return;
        wear(d.active, d.tokens);
        rememberLivery(d.active, d.tokens);
      })
      .catch(function () {});
    // another tab, or the page hosting this frame, changed the livery
    window.addEventListener("storage", function (e) {
      if (e.key !== LIVERY_KEY || !e.newValue) return;
      try { const v = JSON.parse(e.newValue); wear(v.id, v.tokens); } catch (err) {}
    });
  }
  function setLivery(id) {
    return fetch("/api/next-ui/livery", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "select", skin_id: id }),
    }).then(function (r) { return r.json(); }).then(function (d) {
      if (d && d.active_skin && d.tokens) {
        wear(d.active_skin, d.tokens);
        rememberLivery(d.active_skin, d.tokens);
      }
      return d;
    });
  }

  // One hairline icon set for the whole Tower: 24-unit grid, 1.5px stroke,
  // drawn in currentColor (styled by .ae-ico in aedelgard-uniform.css).
  const ICONS = {
    chat: '<path d="M4.5 5.5h15v10h-9l-4.5 3.5v-3.5h-1.5z"/>',
    workspace: '<rect x="4" y="4.5" width="16" height="15" rx="1.5"/><path d="M4 9.5h16M9.5 9.5v10"/>',
    backup: '<path d="M5 14.5v4h14v-4"/><path d="M12 4.5v10M8 8.5l4-4 4 4"/>',
    media: '<rect x="4" y="5" width="16" height="14" rx="1.5"/><path d="M4 16l4.5-4.5 4 4 2.5-2.5L20 18"/><circle cx="15.5" cy="9.5" r="1.3"/>',
    scar: '<path d="M4 12h16"/><path d="M7 9v6M11 9v6M15 9v6M19 9v6"/>',
    rhythms: '<path d="M15.5 4.5a7.5 7.5 0 1 0 4 12.5A6.5 6.5 0 0 1 15.5 4.5"/><path d="M3 20c3-2 5 1 8-1s4-1 6 0"/>',
    manifest: '<path d="M9.5 7h10M9.5 12h10M9.5 17h10M5 7h.01M5 12h.01M5 17h.01"/>',
    palace: '<circle cx="6" cy="7" r="1.6"/><circle cx="18" cy="6" r="1.6"/><circle cx="12" cy="17.5" r="1.6"/><path d="M7.6 6.9l8.8-.8M6.9 8.4l4.3 7.6M17.2 7.4l-4.4 8.6"/>',
    evidence: '<path d="M12 3.5l7 2.8v5.2c0 4.3-3 7.4-7 9-4-1.6-7-4.7-7-9V6.3z"/><path d="M9 12l2.2 2.2L15.5 10"/>',
    shelves: '<path d="M4 6h16M4 12h16M4 18h16"/><path d="M7 6v-2M10 6v-2M14 12v-2.5M17 12v-2.5M8 18v-2"/>',
    memory: '<ellipse cx="12" cy="6.5" rx="7" ry="2.5"/><path d="M5 6.5v11c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-11M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5"/>',
    mind: '<circle cx="12" cy="12" r="7.5"/><circle cx="12" cy="12" r="2.5"/>',
    connections: '<path d="M10 14a3.5 3.5 0 0 0 5 0l3-3a3.5 3.5 0 0 0-5-5l-1 1"/><path d="M14 10a3.5 3.5 0 0 0-5 0l-3 3a3.5 3.5 0 0 0 5 5l1-1"/>',
    settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
    brain: '<path d="M12 5.5v13"/><path d="M12 6a3 3 0 0 0-5.5 1.5A3 3 0 0 0 5 12a3 3 0 0 0 1.5 4.5A3 3 0 0 0 12 18"/><path d="M12 6a3 3 0 0 1 5.5 1.5A3 3 0 0 1 19 12a3 3 0 0 1-1.5 4.5A3 3 0 0 1 12 18"/>',
    spark: '<path d="M12 4v4M12 16v4M4 12h4M16 12h4M7 7l2 2M15 15l2 2M17 7l-2 2M9 15l-2 2"/>',
    pulse: '<path d="M3 12h4l2.5-6 4 12 2.5-6h5"/>',
  };

  function icon(name) {
    return '<svg class="ae-ico" viewBox="0 0 24 24" aria-hidden="true">' + (ICONS[name] || "") + "</svg>";
  }

  // Embedded sub-surface mode (?embed=1, or living inside an iframe): the page
  // is a pane of the Triad shell, so it must never grow a second navigation bar.
  function markEmbedded() {
    try {
      const embedded = window.location.search.indexOf("embed=1") !== -1 || window.self !== window.top;
      if (embedded && document.body) document.body.classList.add("ae-embedded");
    } catch (e) {}
  }

  function menuToggle(onToggle) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ae-nav-toggle";
    btn.setAttribute("aria-label", "Menu");
    btn.setAttribute("aria-expanded", "false");
    btn.innerHTML = icon("menu");
    btn.addEventListener("click", function () {
      const open = onToggle();
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    return btn;
  }

  // The chat page keeps its own #mayaSidebar: pillar-scoped, in-place doors
  // only. Never full-page <a href> links — those would tear down the /chat
  // frame. Every door wears the shared hairline icon set.
  const DOOR_ICONS = {
    workspace: "chat", mission: "workspace", your_mind: "mind", prompt_studio: "spark",
    connections: "connections", palace: "palace", memory: "memory", backup: "backup",
    skills: "manifest", scars: "scar", media: "media", evidence: "evidence", rhythms: "rhythms", shelves: "shelves",
    settings_help: "settings", status: "pulse",
  };

  function initChatSidebar() {
    const sidebar = document.getElementById("mayaSidebar");
    if (!sidebar || sidebar.dataset.aeShell === "1") return;
    sidebar.dataset.aeShell = "1";

    sidebar.querySelectorAll("button[data-door]").forEach(function (b) {
      const name = DOOR_ICONS[b.getAttribute("data-door")];
      if (name && !b.querySelector(".ae-ico")) b.insertAdjacentHTML("afterbegin", icon(name));
    });

    const toggle = menuToggle(function () { return document.body.classList.toggle("ae-nav-open"); });
    document.body.appendChild(toggle);
    sidebar.addEventListener("click", function (e) {
      if (e.target.closest("[data-door]")) {
        document.body.classList.remove("ae-nav-open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
    document.addEventListener("click", function (e) {
      if (!document.body.classList.contains("ae-nav-open")) return;
      if (sidebar.contains(e.target) || toggle.contains(e.target)) return;
      document.body.classList.remove("ae-nav-open");
      toggle.setAttribute("aria-expanded", "false");
    });
  }

  function initMayaShell() {
    var sidebar = document.getElementById("mayaSidebar");
    var canvas = document.getElementById("mayaWorkspaceCanvas");
    var chatcol = document.querySelector(".chatcol");
    var memOvl = document.getElementById("memOvl");
    var wsModeTabs = document.getElementById("wsModeTabs");
    var triadTabs = document.getElementById("triadTabs");
    if (!sidebar || !canvas) return;

    // The pillar's own default door, opened in-place when a pillar is chosen.
    // Steward & Dreamer switched off (chat.html's rhythms door carries no data-steward-dreamer):
    // that door holds only the heartbeat, so Memory opens on the Palace.
    var STEWARD_DREAMER = !!document.querySelector("[data-steward-dreamer=on]");
    var PILLAR_DEFAULT_DOOR = { mind: "workspace", memory: STEWARD_DREAMER ? "rhythms" : "palace", knowledge: "skills" };

    function setDoorActive(door) {
      sidebar.querySelectorAll("[data-door]").forEach(function (b) {
        b.classList.toggle("active", b.getAttribute("data-door") === door);
      });
    }
    function setModeActive(mode) {
      if (!wsModeTabs) return;
      wsModeTabs.querySelectorAll("[data-ws-mode]").forEach(function (b) {
        b.classList.toggle("active", b.getAttribute("data-ws-mode") === mode);
      });
    }
    // ── CONVERSE SCROLL ────────────────────────────────────────────────────
    // #scroll is the thread's own scroller. A conversation opens pinned at the
    // bottom — on the very first open, and after any round-trip through a
    // canvas door — unless the operator had scrolled up before leaving it, in
    // which case the reading position is put back exactly where it was.
    var converseScroll = { pinned: true, top: 0 };
    function restoreConverseScroll() {
      var s = document.getElementById("scroll");
      if (!s) return;
      s.scrollTop = converseScroll.pinned ? s.scrollHeight : converseScroll.top;
    }
    // Only the thread that is actually on screen can be measured: while chatcol
    // is display:none it has no layout, so a snapshot taken then would erase
    // where the operator really was.
    function rememberConverseScroll() {
      if (chatcol && chatcol.style.display === "none") return;
      var s = document.getElementById("scroll");
      if (!s) return;
      converseScroll.pinned = (s.scrollTop + s.clientHeight >= s.scrollHeight - 24);
      if (s.scrollHeight > s.clientHeight) converseScroll.top = s.scrollTop;
    }
    function showChat() {
      // Coming back from a canvas door: put the reading position back. When the
      // thread is already on screen (the Memory door's overlay) it stays exactly
      // where the operator left it.
      var returning = !chatcol || chatcol.style.display === "none";
      canvas.hidden = true;
      canvas.setAttribute("hidden", "");
      if (chatcol) chatcol.style.display = "";
      if (memOvl) memOvl.classList.remove("open");
      if (!returning) return;
      restoreConverseScroll();
      if (window.requestAnimationFrame) window.requestAnimationFrame(restoreConverseScroll);
    }
    function showCanvas(html) {
      if (memOvl) memOvl.classList.remove("open");
      rememberConverseScroll();
      if (chatcol) chatcol.style.display = "none";
      canvas.hidden = false;
      canvas.removeAttribute("hidden");
      canvas.innerHTML = html;
    }
    // A signal script opens its own page in the canvas (Keys & Repos, from the gear).
    window.AeOpenCanvas = function (id) { return door(id); };
    // A Tower page opened from inside the shell stays inside it, framed in the
    // canvas (its ?embed=1 mode), never a full-page jump away from /chat.
    window.AeOpenPage = function (path) {
      var at = path.indexOf("#"), hash = at >= 0 ? path.slice(at) : "", base = at >= 0 ? path.slice(0, at) : path;
      if (base === "/palace") { setPillarActive("memory"); filterDoors("memory"); setDoorActive("palace"); }
      showCanvas('<div class="mwc-wrap" id="mayaViewPage"></div>');
      var f = document.createElement("iframe");
      f.className = "maya-embed-frame"; f.title = "Aedelgard";
      f.src = base + (base.indexOf("?") >= 0 ? "&" : "?") + "embed=1" + hash;
      document.getElementById("mayaViewPage").appendChild(f);
    };

    function setPillarActive(pillar) {
      if (!triadTabs) return;
      triadTabs.querySelectorAll("[data-pillar]").forEach(function (b) {
        var on = b.getAttribute("data-pillar") === pillar;
        b.classList.toggle("active", on);
        b.setAttribute("aria-selected", on ? "true" : "false");
      });
    }

    function filterDoors(pillar) {
      sidebar.querySelectorAll("button[data-door]").forEach(function (b) {
        if (b.getAttribute("data-pillar") === pillar) b.removeAttribute("hidden");
        else b.setAttribute("hidden", "");
      });
    }

    // ── THE DOORS ──────────────────────────────────────────────────────────
    // Each view is drawn from what the body reports, built as DOM with
    // textContent. Nothing is typed in here: while a door is being read it
    // says so, and a value the body does not have is shown as missing.
    function h(tag, cls, text) {
      var e = document.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }
    function door(id, title) {
      showCanvas('<div class="mwc-wrap" id="' + id + '"></div>');
      var w = document.getElementById(id);
      if (title) w.appendChild(h("h2", "mwc-title", title));
      return w;
    }
    function card(parent, eyebrow) {
      var c = h("div", "mwc-card");
      if (eyebrow) c.appendChild(h("div", "mwc-eyebrow", eyebrow));
      parent.appendChild(c);
      return c;
    }
    function getJSON(url) {
      return fetch(url).then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); });
    }
    function postJSON(url, body) {
      return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
        .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); });
    }
    // Open a door on the body's live state. `draw` runs only if the door is
    // still the one on screen when the answer arrives.
    function withLive(id, title, draw) {
      var w = door(id, title), wait = h("p", "mwc-note", "Reading the body…");
      w.appendChild(wait);
      getJSON("/api/next-ui/live").then(function (d) {
        if (document.getElementById(id) !== w) return;
        wait.remove();
        draw(w, d || {});
      }).catch(function () { wait.textContent = "The body did not answer. Open the door again to retry."; });
    }

    function chooseOption(dec, opt) {
      openDoor("workspace");
      var box = document.getElementById("input");
      if (dec.mode === "approval") {            // the choice goes to the composer; sending stays your act
        if (box) { box.value = opt.label || ""; box.dispatchEvent(new Event("input", { bubbles: true })); box.focus(); }
      } else if (opt.id === "reaim_compass") {
        var chip = document.getElementById("headingChip") || document.getElementById("compassDial");
        if (chip) { chip.focus(); chip.click(); }
      } else if (box) {
        box.focus();
      }
    }

    function mayaViewMission() {
      // The notes come first and draw at once (signal-notarize.js); the heading,
      // decision and agreement fold below them, open only when a decision waits.
      var w = door("mayaViewMission", null);
      if (window.AeNotarize) window.AeNotarize.mount(w, null);
      var more = h("details", "mwc-more"); more.id = "missionContract";
      var sum = h("summary", "mwc-eyebrow", "Heading, decision and agreement"); more.appendChild(sum);
      var wait = h("p", "mwc-note", "Reading the body…"); more.appendChild(wait);
      w.appendChild(more);
      getJSON("/api/next-ui/live").then(function (d) {
        if (document.getElementById("mayaViewMission") !== w) return;
        wait.remove();
        drawMissionContract(more, d || {});
      }).catch(function () { wait.textContent = "The body did not answer. Open the door again to retry."; });
    }

    function drawMissionContract(w, d) {
        var mb = d.mission_banner, dec = d.decision, agr = d.agreement, steps = d.stepper || [];
        if (!mb && !dec && !agr) { w.appendChild(h("p", "mwc-note", "The body reported no mission state.")); return; }
        if (dec && dec.mode && dec.mode !== "idle") w.open = true;
        if (mb) {
          var top = card(w, "Current mission · " + (mb.state_label || ""));
          top.appendChild(h("h2", "mwc-title", mb.heading || ""));
          top.appendChild(h("p", "mwc-note", mb.bearing || ""));
        }
        var grid = h("div", "mwc-grid-2"); w.appendChild(grid);
        if (dec) {
          var dc = card(grid, "Your decision");
          dc.appendChild(h("h3", "mwc-title", dec.headline || ""));
          dc.appendChild(h("p", "mwc-note", dec.question || ""));
          (dec.options || []).forEach(function (opt) {
            var b = h("button", "mwc-option"); b.type = "button"; b.setAttribute("data-option", opt.id || "");
            var line = h("strong", "", opt.label || "");
            if (opt.badge) line.appendChild(h("span", "mwc-chip", opt.badge));
            b.appendChild(line); b.appendChild(h("small", "", opt.summary || ""));
            b.addEventListener("click", function () { chooseOption(dec, opt); });
            dc.appendChild(b);
          });
          if (dec.authority_note) dc.appendChild(h("p", "mwc-note", dec.authority_note));
        }
        if (agr) {
          var ac = card(grid, "The agreement");
          ac.appendChild(h("p", "mwc-value", agr.outcome || ""));
          (agr.completion_checks || []).forEach(function (c) {
            var row = h("div", "mwc-step mwc-check " + (c.ok ? "ok" : "bad"));
            row.appendChild(h("strong", "", (c.ok ? "✓ " : "✕ ") + (c.label || c.name || "")));
            row.appendChild(h("div", "mwc-note", c.detail || ""));
            ac.appendChild(row);
          });
          if (agr.spending_limit && agr.spending_limit.summary) ac.appendChild(h("p", "mwc-note", agr.spending_limit.summary));
          if (agr.execution && agr.execution.summary) ac.appendChild(h("p", "mwc-note", agr.execution.summary));
        }
        if (steps.length) {
          var sg = h("div", "mwc-grid-3"); w.appendChild(sg);
          steps.forEach(function (s) {
            var st = h("div", "mwc-step");
            st.appendChild(h("strong", "", s.num + ". " + (s.label || "")));
            st.appendChild(h("div", "mwc-note", s.desc || ""));
            sg.appendChild(st);
          });
        }
    }

    function mayaViewPromptStudio() {
      // THE PROMPT MANAGER (signal-prompt.js) measures the real prompt.
      if (window.AePromptManager) {
        window.AePromptManager.mount(door("mayaViewPromptStudio"));
        return;
      }
      withLive("mayaViewPromptStudio", "Prompt Studio", function (w, d) {
        w.appendChild(h("p", "mwc-note", "The prompt manager did not load, so sizes are not shown. These are the layers the body assembles."));
        var grid = h("div", "mwc-grid-3"); w.appendChild(grid);
        ((d.triad && d.triad.prompt_studio && d.triad.prompt_studio.buckets) || []).forEach(function (b) {
          var col = card(grid, String(b.label || b.id) + " pillar");
          col.appendChild(h("p", "mwc-note", b.summary || ""));
          (b.layers || []).forEach(function (l) {
            var row = h("div", "mwc-step");
            row.appendChild(h("strong", "", l.title || l.id));
            if (l.required) row.appendChild(h("span", "mwc-chip", "always"));
            col.appendChild(row);
          });
        });
      });
    }

    function mayaViewSkills() {
      withLive("mayaViewSkills", "Skills", function (w, d) {
        var list = (d.triad && d.triad.skills) || [];
        var lodge = h("button", "tb-btn", "Playbooks, constitution & extensions");
        lodge.type = "button"; lodge.setAttribute("data-open-view", "lodge");
        var top = h("div", "mwc-row"); top.appendChild(lodge); w.appendChild(top);
        w.appendChild(h("p", "mwc-note", list.length
          ? list.length + " procedural playbooks, read from skills/ on this body."
          : "No skills yet. A skill is a file in skills/ on this body."));
        list.forEach(function (s) {
          var c = card(w);
          c.appendChild(h("strong", "", s.title || s.id));
          c.appendChild(h("p", "mwc-note", String(s.summary || "").replace(/[*_`]{1,2}/g, "")));   // markdown marks, not meaning
        });
      });
    }

    function drawInheritance(box, items) {
      box.textContent = "";
      if (!items.length) { box.appendChild(h("p", "mwc-note", "Nothing handed down yet.")); return; }
      items.forEach(function (it) {
        var row = h("div", "mwc-step mwc-row");
        var name = h("strong", "", it.title || ""); name.appendChild(h("span", "mwc-chip", it.status || ""));
        row.appendChild(name);
        function act(label, action) {
          var b = h("button", "tb-btn", label); b.type = "button";
          b.addEventListener("click", function () {
            postJSON("/api/next-ui/inheritance", { action: action, id: it.id })
              .then(function (j) { drawInheritance(box, j.items || []); }).catch(function () {});
          });
          row.appendChild(b);
        }
        if (it.status !== "verified") act("Verify", "verify");
        act("Dismiss", "dismiss");
        box.appendChild(row);
      });
    }

    function mayaViewEvidence() {
      var w = door("mayaViewEvidence", "Evidence & inheritance");
      var ev = card(w, "Evidence records"), evBody = h("p", "mwc-note", "Reading…"); ev.appendChild(evBody);
      getJSON("/api/next-ui/evidence").then(function (j) {
        var list = (j && j.evidence) || [];
        if (!list.length) { evBody.textContent = "No evidence records on this body. They are read from config/evidence/."; return; }
        evBody.remove();
        list.forEach(function (r) {
          var row = h("div", "mwc-step");
          row.appendChild(h("strong", "", r.title || r.id || ""));
          row.appendChild(h("div", "mwc-note", [r.kind, r.status, r.artifact_ref].filter(Boolean).join(" · ")));
          ev.appendChild(row);
        });
      }).catch(function () { evBody.textContent = "The body did not answer."; });

      var inh = card(w, "Living Inheritance");
      inh.appendChild(h("p", "mwc-note", "Open requests and promises this mind carries forward. Add one, verify it when it is done, or dismiss it."));
      var form = h("form", "mwc-row"), input = h("input", "mwc-input"), add = h("button", "tb-btn", "Add"), box = h("div", "mwc-stack");
      input.id = "inheritanceTitle"; input.placeholder = "What should be carried forward?"; input.setAttribute("aria-label", "New inheritance item");
      add.type = "submit"; box.id = "inheritanceList";
      form.appendChild(input); form.appendChild(add); inh.appendChild(form); inh.appendChild(box);
      function reload() {
        return postJSON("/api/next-ui/inheritance", { action: "list" })
          .then(function (j) { drawInheritance(box, j.items || []); })
          .catch(function () { box.textContent = "The body did not answer."; });
      }
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var title = input.value.trim();
        if (!title) return;
        postJSON("/api/next-ui/inheritance", { action: "add", title: title, corridor: "general" })
          .then(function () { input.value = ""; return reload(); }).catch(function () {});
      });
      reload();
    }

    function mayaViewConnections() {
      var w = door("mayaViewConnections", "Brain & drone"), grid = h("div", "mwc-grid-3");
      w.appendChild(grid);
      function slot(title) {
        var c = card(grid, title), v = h("p", "mwc-value", "Reading…"), s = h("p", "mwc-note", "");
        c.appendChild(v); c.appendChild(s);
        return { v: v, s: s, fail: function () { v.textContent = "Not reported"; s.textContent = "The body did not answer."; } };
      }
      var brain = slot("Brain"), drone = slot("Worker drone"), move = slot("Whose move");
      getJSON("/api/model").then(function (m) {
        var hit = (m.models || []).filter(function (x) { return x.id === m.current; })[0];
        brain.v.textContent = (hit && (hit.label || hit.display_name)) || m.current || "Not reported";
        brain.s.textContent = [m.provider, m.current].filter(Boolean).join(" · ");
      }).catch(brain.fail);
      getJSON("/api/drone").then(function (d) {
        var sel = d.selected;
        drone.v.textContent = (sel && (sel.model || sel.id)) || (typeof sel === "string" && sel) || "None chosen";
        drone.s.textContent = sel ? (d.running || 0) + " running · " + (d.waiting || 0) + " waiting" : "";
      }).catch(drone.fail);
      getJSON("/api/activity").then(function (a) {
        var state = (a.next_action || {}).state;
        move.v.textContent = { waiting_user: "Yours", working: "The mind's", ready: "Nobody's", completed: "Nobody's" }[state] || "Unknown";
        move.s.textContent = a.brain_busy ? "The brain is working." : state === "waiting_user" ? "A result is waiting for you." : "";
      }).catch(move.fail);
      // Which model carried each stretch of the conversation: signal-brain-strip.js.
      if (window.AeBrainStrip) {
        var line = card(w, "Which brain carried the conversation"), strip = h("div");
        strip.id = "brainStrip"; strip.setAttribute("aria-label", "Which brain carried each stretch of the conversation");
        line.appendChild(h("p", "mwc-note", "The whole conversation as one line, coloured by the model that carried each stretch."));
        line.appendChild(strip);
        window.AeBrainStrip.mount(strip);
      }
      // The guide, the drone suggestion and the economy view: signal-economy.js.
      if (window.AeEconomyMount) window.AeEconomyMount(w);
      else w.appendChild(h("p", "mwc-note", "Change the brain or the drone in the engine block, bottom left."));
    }

    function mayaViewSettings() {
      var w = door("mayaViewSettings", "Settings & help");
      var lc = card(w, "Livery"), row = h("div", "mwc-row"); row.id = "liveryRow"; lc.appendChild(row);
      function drawLivery(skins, active) {
        row.textContent = "";
        skins.forEach(function (s) {
          var b = h("button", "tb-btn", s.title || s.name || s.id); b.type = "button";
          b.setAttribute("data-livery-pick", s.id); b.setAttribute("aria-pressed", String(s.id === active));
          b.addEventListener("click", function () {
            setLivery(s.id).then(function (d) { drawLivery(skins, (d && d.active_skin) || s.id); }).catch(function () {});
          });
          row.appendChild(b);
        });
      }
      getJSON("/api/next-ui/livery").then(function (j) { drawLivery(j.skins || [], j.active); })
        .catch(function () { row.textContent = "The body did not answer."; });
      lc.appendChild(h("p", "mwc-note", "The request inspector now lives in Prompt Studio."));
      // The command guard, offered to other agents on the local network.
      var gc = card(w, "Command guard for other agents"), gRow = h("div", "mwc-row"), gBody = h("div"); gc.id = "guardMcp";
      gc.appendChild(h("p", "mwc-note", "Lets an agent on your local network ask this body to judge a shell command before running it. It judges; it runs nothing."));
      gc.appendChild(gRow); gc.appendChild(gBody);
      function copyBtn(label, text) {
        var b = h("button", "tb-btn", label); b.type = "button";
        b.addEventListener("click", function () {
          navigator.clipboard.writeText(text).then(function () { b.textContent = "Copied"; setTimeout(function () { b.textContent = label; }, 1500); }).catch(function () {});
        });
        return b;
      }
      function drawGuard(st) {
        gRow.textContent = ""; gBody.textContent = "";
        var sw = h("button", "tb-btn", st.enabled ? "On" : "Off"); sw.type = "button"; sw.id = "guardMcpSwitch";
        sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", String(!!st.enabled));
        sw.addEventListener("click", function () {
          sw.disabled = true;
          postJSON("/api/guard-mcp", { enabled: !st.enabled }).then(drawGuard).catch(function () { gBody.textContent = "The body did not answer."; });
        });
        gRow.appendChild(sw);
        gRow.appendChild(h("strong", "", st.running ? "Listening at " + st.url : (st.error ? "Could not open the port: " + st.error : "Off: the port is closed.")));
        if (!st.running) return;
        getJSON("/api/guard-mcp/setup").then(function (s) {
          var r = h("div", "mwc-row"), a = h("a", "tb-btn", "Download SKILL.md");
          a.href = "/api/guard-mcp/skill"; a.setAttribute("download", "SKILL.md");
          r.appendChild(copyBtn("Copy connect command", s.command)); r.appendChild(copyBtn("Copy token", s.token)); r.appendChild(a);
          gBody.appendChild(r);
          gBody.appendChild(h("p", "mwc-note", "Run the connect command on the other machine, then give its agent the skill so it asks before every command. Only private addresses holding the token are answered. The connection is not encrypted: use it on a network you trust."));
        }).catch(function () { gBody.textContent = "The body did not answer."; });
      }
      getJSON("/api/guard-mcp").then(drawGuard).catch(function () { gRow.textContent = "The body did not answer."; });
      // The autonomous rhythms: Steward (silent housekeeping) and Dreamer (quiet
      // reflection threads) run on separate scheduled ticks. Their switches are
      // drawn from what /api/scheduler reports, and a click asks the body to
      // change one rhythm and re-draws from the body's own answer. The dream
      // threads themselves are never shown here: what the Dreamer turns over is
      // shared only in conversation.
      var rc = card(w, "Autonomous Rhythms"); rc.id = "rhythmsCard"; rc.hidden = !STEWARD_DREAMER;
      rc.appendChild(h("p", "mwc-note", "Steward keeps the body's silent housekeeping; Dreamer turns ideas over in quiet threads. They run on separate scheduled ticks. Dream content is never shown here — it is shared only in conversation."));
      var rBody = h("div", "mwc-stack"); rc.appendChild(rBody);
      function drawRhythms(st) {
        st = (st && typeof st === "object") ? st : {};
        rBody.textContent = "";
        var rhythms = [
          { id: "toggleSteward", name: "Steward", key: "steward_enabled",
            times: st.steward_times, next: st.steward_next_at },
          { id: "toggleDreamer", name: "Dreamer", key: "dreamer_enabled",
            times: st.dreamer_times, next: st.dreamer_next_at },
        ].filter(function (r) { return r.key in st; });
        rhythms.forEach(function (r) {
          var on = !!st[r.key];
          var row = h("div", "mwc-step");
          var sw = h("button", "tb-btn", r.name + (on ? " On" : " Off")); sw.type = "button"; sw.id = r.id;
          sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", on ? "true" : "false");
          sw.addEventListener("click", function () {
            var payload = {}; payload[r.key] = !on;
            sw.disabled = true;
            postJSON("/api/scheduler/rhythms", payload).then(drawRhythms)
              .catch(function () { sw.disabled = false; });
          });
          row.appendChild(sw);
          var when = [];
          if (!on) when.push("paused");
          if (r.times) when.push(r.times);
          if (r.next) when.push("next tick " + r.next);
          row.appendChild(h("span", "mwc-note", when.length ? when.join(" · ") : "No schedule reported"));
          rBody.appendChild(row);
        });
        if (!rhythms.length) rBody.appendChild(h("p", "mwc-note", "The body did not report its rhythms."));
      }
      if (STEWARD_DREAMER) getJSON("/api/scheduler").then(drawRhythms)
        .catch(function () { rBody.textContent = "The body did not answer."; });
      var help = card(w, "Help"), hRow = h("div", "mwc-row"); help.appendChild(hRow);
      [["Send feedback", "feedback"], ["Body status", "status"]].forEach(function (b) {
        var x = h("button", "tb-btn", b[0]); x.type = "button"; x.setAttribute("data-open-view", b[1]); hRow.appendChild(x);
      });
      help.appendChild(h("p", "mwc-note", "Feedback goes to Aedelgard. Body status is the body's own report: brain, context, ledger and rhythms. Typing /status in the chat gives the same."));
    }

    function openDoor(door) {
      setDoorActive(door);
      // A note's address belongs to Mission only: leaving Mission drops it.
      if (door !== "mission" && window.location.hash.indexOf("#mission/") === 0 && window.history.replaceState) {
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      }
      // The cog's doors belong to no pillar tab: opening one shows its own rail.
      if (door === "status" || door === "settings_help") { setPillarActive("settings"); filterDoors("settings"); }
      if (!wsModeTabs) wsModeTabs = document.getElementById("wsModeTabs");
      if (wsModeTabs) {
        if (door === "workspace") wsModeTabs.style.display = "";
        else wsModeTabs.style.display = "none";
      }
      if (door === "workspace") {
        setModeActive("conversation");
        showChat();
      } else if (door === "mission") {
        setModeActive("mission");
        mayaViewMission();
      } else if (door === "your_mind") {
        showCanvas('<div class="mwc-wrap" id="mayaViewYourMind"></div>');   // signal-mind.js draws it in the shell
        var mind = document.getElementById("mayaViewYourMind");
        if (window.AeMindMount) window.AeMindMount(mind);
        else mind.appendChild(h("p", "mwc-note", "The mind page did not load. Reload Aedelgard to try again."));
      } else if (door === "prompt_studio") {
        mayaViewPromptStudio();
      } else if (door === "connections") {
        mayaViewConnections();
      } else if (door === "rhythms" && window.AeRhythmsMount) {
        showCanvas('<div class="mwc-wrap" id="mayaViewRhythms"></div>');   // signal-rhythms.js draws it in the shell
        window.AeRhythmsMount(document.getElementById("mayaViewRhythms"));
      } else if (door === "shelves") {
        showCanvas('<div class="mwc-wrap" id="mayaViewShelves"></div>');   // signal-shelves.js draws it in the shell
        var shelves = document.getElementById("mayaViewShelves");
        if (window.AeShelvesMount) window.AeShelvesMount(shelves);
        else shelves.appendChild(h("p", "mwc-note", "The shelves did not load. Reload Aedelgard to try again."));
      } else if (door === "palace") {
        showCanvas('<div class="mwc-wrap" id="mayaViewPalace"><iframe class="maya-embed-frame" src="/palace?embed=1" title="Memory Palace"></iframe></div>');
      } else if (door === "memory") {
        showChat();
        var aspMem = document.getElementById("aspMemory");
        if (aspMem) aspMem.click();
        if (memOvl) memOvl.classList.add("open");
      } else if (door === "backup") {
        showCanvas('<div class="mwc-wrap" id="mayaViewBackup"><iframe class="maya-embed-frame" src="/backup?embed=1" title="Vault &amp; Backups"></iframe></div>');
      } else if (door === "skills") {
        mayaViewSkills();
      } else if (door === "scars" && window.AeScars) {
        showCanvas('<div class="mwc-wrap" id="mayaViewScars"></div>');   // signal-scars.js draws it in the shell
        window.AeScars.mount(document.getElementById("mayaViewScars"));
      } else if (door === "scars") {
        showCanvas('<div class="mwc-wrap" id="mayaViewScars"><iframe class="maya-embed-frame" src="/scars?embed=1" title="Scars &amp; Grafts"></iframe></div>');
      } else if (door === "media") {
        showCanvas('<div class="mwc-wrap" id="mayaViewMedia"><iframe class="maya-embed-frame" src="/media?embed=1" title="Media"></iframe></div>');
      } else if (door === "evidence") {
        mayaViewEvidence();
      } else if (door === "settings_help") {
        mayaViewSettings();
      } else if (door === "status") {
        showCanvas('<div class="mwc-wrap" id="mayaViewStatus"></div>');   // signal-status.js draws it in the shell
        var status = document.getElementById("mayaViewStatus");
        if (window.AeStatusMount) window.AeStatusMount(status);
        else status.appendChild(h("p", "mwc-note", "The status page did not load. Reload Aedelgard to try again."));
      } else {
        showChat();
      }
    }

    // The panels that used to open from the cog open from their own pages now;
    // their openers (#aeOpeners in chat.html) still carry the wiring.
    // An opener's id is "asp" + its panel's name, capitalised (aspSoul, aspStatus…).
    function opener(name) {
      var el = document.getElementById("asp" + name.charAt(0).toUpperCase() + name.slice(1));
      if (el) el.click();
    }
    function openView(view) {
      if (view === "dreams" || view === "feedback") opener(view);
      else if (view === "lodge") opener("skills");
      else if (view === "schools") {
        opener("soul");
        var tab = document.querySelector('#soulOvl .mem-tab[data-tab="schools"]');
        if (tab) tab.click();
      } else if (view === "lessons") { setPillarActive("knowledge"); filterDoors("knowledge"); openDoor("scars"); }
      else if (view === "status") { openPillar("mind"); opener("status"); }
    }

    function openPillar(pillar) {
      setPillarActive(pillar);
      filterDoors(pillar);
      var first = PILLAR_DEFAULT_DOOR[pillar] || "workspace";
      // Memory opens on Steward & Dreamer (signal-rhythms.js); without that script, on the Palace.
      if (first === "rhythms" && !window.AeRhythmsMount) first = "palace";
      openDoor(first);
    }

    if (triadTabs) {
      triadTabs.addEventListener("click", function (e) {
        var b = e.target.closest("[data-pillar]");
        if (!b) return;
        openPillar(b.getAttribute("data-pillar"));
      });
    }

    sidebar.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-door]");
      if (!btn) return;
      openDoor(btn.getAttribute("data-door"));
    });

    canvas.addEventListener("click", function (e) {
      var t = e.target.closest("[data-open-view]");
      if (t && t.getAttribute("data-open-view") === "viewPromptStudio") {
        mayaViewPromptStudio();
      } else if (t && t.getAttribute("data-open-view") === "viewSoul" && window.AeSoulPicker) {
        window.AeSoulPicker.mount(door("mayaViewSoul"));
      } else if (t) {
        openView(t.getAttribute("data-open-view"));
      }
    });

    // A link to /chat#status opens the Status door: the Tower's own address (/) lands here.
    if (window.location.hash === "#status") openDoor("status");
    // A note's own address, /chat#mission/<heading>/<slug> (or /mission/<heading>/<slug>,
    // which redirects here), opens Mission on that note: on load and on an in-page link.
    function openMissionHash() {
      if (window.location.hash.indexOf("#mission/") !== 0) return;
      setPillarActive("mind"); filterDoors("mind"); openDoor("mission");
    }
    openMissionHash();
    window.addEventListener("hashchange", openMissionHash);

    if (wsModeTabs) {
      wsModeTabs.addEventListener("click", function (e) {
        var b = e.target.closest("[data-ws-mode]");
        if (!b) return;
        var mode = b.getAttribute("data-ws-mode");
        setModeActive(mode);
        setDoorActive("workspace");
        if (mode === "mission") {
          mayaViewMission();
        } else {
          showChat();
        }
      });
    }
  }

  // OUTWARD LINKS: a target="_blank" link normally asks the browser to open a
  // tab. Inside the pywebview desktop window (Win11/WebView2) the tab never
  // appears, so the click is handed to the Python side (open_external), which
  // opens the machine's real browser. In an ordinary browser tab — or for
  // anything that is not http(s) — nothing is touched and the link behaves as
  // the page wrote it. A new-tab gesture is the user's own choice, so modified
  // clicks are left alone as well.
  function isExternalHttpHref(href) {
    return typeof href === "string" && /^https?:\/\//i.test(href);
  }

  function initExternalLinks() {
    document.addEventListener("click", function (e) {
      if (!e || e.defaultPrevented) return;
      if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const bridge = window.pywebview && window.pywebview.api;
      if (!bridge || typeof bridge.open_external !== "function") return;
      const target = e.target;
      const anchor = target && typeof target.closest === "function"
        ? target.closest('a[href][target="_blank"]')
        : null;
      if (!anchor) return;
      if (anchor.getAttribute("target") !== "_blank") return;
      const href = anchor.href || anchor.getAttribute("href");
      if (!isExternalHttpHref(href)) return;
      e.preventDefault();
      try { bridge.open_external(href); } catch (err) {}
    });
  }

  function init() {
    markEmbedded();
    initExternalLinks();
    initLivery();
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", markEmbedded);
      document.addEventListener("DOMContentLoaded", initMayaShell);
      document.addEventListener("DOMContentLoaded", initChatSidebar);
    } else {
      initMayaShell();
      initChatSidebar();
    }
  }

  window.AedelgardUniformNav = {
    applySkinTokens: applySkinTokens,
    setLivery: setLivery,
    init: init,
  };

  init();
})();