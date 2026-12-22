/* THE HEARTBEAT — the top of the Routines door under Memory (aedelgard-nav.js, door "routines").
 *
 *   GET  /api/scheduler            whether the heartbeat is on, its interval and
 *                                  the intervals on offer; no card without a scheduler
 *   POST /api/scheduler/heartbeat  {enabled: bool, interval: minutes}; the card is
 *                                  redrawn from the body's own answer
 *   POST /api/scheduler/routine    {name: "morning"|"goodnight", enabled: bool}
 *                                  (harness/routine_switches.py)
 *   GET/POST /api/channel-models   each channel's own brain (tower/channel_model_routes.py)
 *
 * Scheduled work beyond the heartbeat is drawn below it (signal-shelves.js).
 *
 * A signal script (docs/SPEC_signal_convoy.md section 0): one IIFE, no
 * dependencies, its own CSS on the livery tokens, nothing fetched from
 * another host.
 */
(function () {
  "use strict";

  var CSS = [
    ".rh{display:flex;flex-direction:column;gap:16px;min-width:0}",
    ".rh p{margin:0 0 8px;color:var(--muted);font-size:13px;line-height:1.55}",
    ".rh-head{display:flex;align-items:center;gap:12px;margin-bottom:12px}",
    ".rh-name{font-size:17px;font-weight:600;color:var(--ink-strong);line-height:1.2}",
    ".rh-tag{font-size:12px;color:var(--muted)}",
    ".rh-switch{margin-left:auto;font:inherit;cursor:pointer;height:32px;min-width:64px;padding:0 14px;border-radius:16px;background:transparent;border:1px solid rgba(var(--ink-rgb),.3);color:var(--muted)}",
    ".rh-switch[aria-checked='true']{border-color:var(--rh-hue);color:var(--rh-hue)}",
    ".rh-switch[disabled],.rh-select[disabled]{opacity:.5;cursor:default}",
    ".rh-select{font:inherit;font-size:13px;width:100%;height:34px;padding:0 8px;border-radius:8px;background:var(--surface-2);color:var(--ink-strong);border:1px solid var(--line)}",
    ".rh-select option{background:var(--surface-2);color:var(--ink)}",
    ".rh-foot{font-size:12px;line-height:1.55;color:var(--muted)}",
    ".rh-row{display:flex;align-items:center;gap:12px;padding:10px 0}",
    ".rh-row+.rh-row,.rh-head+.rh-row{border-top:1px solid var(--line)}",
    ".rh-row>.rh-name{font-size:14px;font-weight:500;overflow-wrap:anywhere}",
    ".rh-row .rh-select{width:auto;flex:0 1 260px;margin-left:auto}"
  ].join("");

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  // The heartbeat: a check-in the mind starts by itself. One switch, one interval.
  function heartbeatCard(slot, st) {
    slot.textContent = "";
    if (!st || typeof st.heartbeat_enabled !== "boolean") return;
    var on = st.heartbeat_enabled, c = h("div", "mwc-card"), head = h("div", "rh-head"), names = h("div");
    c.id = "rh-heartbeat"; c.style.setProperty("--rh-hue", "var(--amber)");
    names.appendChild(h("div", "rh-name", "Heartbeat"));
    names.appendChild(h("div", "rh-tag", on ? "Every " + st.heartbeat_interval + " minutes" : "Off"));
    var sw = h("button", "rh-switch", on ? "On" : "Off"); sw.type = "button"; sw.id = "rhHeartbeatSwitch";
    sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", on ? "true" : "false");
    sw.setAttribute("aria-label", "Heartbeat is " + (on ? "on" : "off"));
    var sel = h("select", "rh-select"); sel.id = "rhHeartbeatEvery"; sel.setAttribute("aria-label", "Minutes between heartbeats");
    (st.valid_intervals || [st.heartbeat_interval]).forEach(function (m) {
      var o = h("option", "", "Every " + m + " minutes"); o.value = String(m); sel.appendChild(o);
    });
    sel.value = String(st.heartbeat_interval);
    function send(enabled) {
      sw.disabled = sel.disabled = true;
      fetch("/api/scheduler/heartbeat", { method: "POST", headers: { "Content-Type": "application/json" },
                                          body: JSON.stringify({ enabled: enabled, interval: Number(sel.value) }) })
        .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then(function (now) { heartbeatCard(slot, now); })
        .catch(function () { sw.disabled = sel.disabled = false; sel.value = String(st.heartbeat_interval); });
    }
    sw.addEventListener("click", function () { send(!on); });
    sel.addEventListener("change", function () { send(on); });
    head.appendChild(names); head.appendChild(sw);
    c.appendChild(head);
    c.appendChild(h("p", "rh-foot", "A check-in the mind starts by itself at this interval. " +
      "The goodnight at 21:00 switches it off."));
    c.appendChild(sel);
    slot.appendChild(c);
  }

  function switchButton(on, label, onClick) {
    var sw = h("button", "rh-switch", on ? "On" : "Off"); sw.type = "button";
    sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", on ? "true" : "false");
    sw.setAttribute("aria-label", label + " is " + (on ? "on" : "off"));
    sw.addEventListener("click", onClick);
    return sw;
  }

  // Morning and goodnight: the mind's own turn at each, switchable. Off skips
  // only the turn; the palace glean and the rest of the housekeeping still run.
  function routinesCard(slot, st) {
    slot.textContent = "";
    if (!st || !st.routines) return;
    var c = h("div", "mwc-card"); c.id = "rh-routines"; c.style.setProperty("--rh-hue", "var(--amber)");
    [["morning", "Morning", st.morning_time], ["goodnight", "Goodnight", st.goodnight_time]].forEach(function (r) {
      var on = st.routines[r[0]] !== false, row = h("div", "rh-row"), names = h("div");
      names.appendChild(h("div", "rh-name", r[1]));
      names.appendChild(h("div", "rh-tag", on ? r[2] : "Off"));
      var sw = switchButton(on, r[1], function () {
        sw.disabled = true;
        fetch("/api/scheduler/routine", { method: "POST", headers: { "Content-Type": "application/json" },
                                          body: JSON.stringify({ name: r[0], enabled: !on }) })
          .then(function (x) { if (!x.ok) throw new Error(String(x.status)); return x.json(); })
          .then(function (now) { routinesCard(slot, now); })
          .catch(function () { sw.disabled = false; });
      });
      sw.id = "rh" + r[1] + "Switch";
      row.appendChild(names); row.appendChild(sw); c.appendChild(row);
    });
    c.appendChild(h("p", "rh-foot", "The mind's greeting at each hour. Switched off, the turn is skipped; " +
      "the palace still gleans the day."));
    slot.appendChild(c);
  }

  var FIXED = { morning: "Morning", goodnight: "Goodnight", heartbeat: "Heartbeat", wake: "Self-wake", tower: "Tower chat" };
  function channelLabel(id) {
    if (FIXED[id]) return FIXED[id];
    if (/^[0-9]+$/.test(id)) return "Discord channel " + id;
    var i = id.indexOf(":");
    return i > 0 ? id.slice(0, i) + " \u00b7 " + id.slice(i + 1) : id;
  }

  // Each channel's own brain: a casual Discord room or a routine on a cheaper model.
  function channelsCard(slot, cm) {
    slot.textContent = "";
    if (!cm || !cm.chosen) return;
    var c = h("div", "mwc-card"); c.id = "rh-channels";
    var head = h("div", "rh-head"), names = h("div");
    names.appendChild(h("div", "rh-name", "Channel brains"));
    names.appendChild(h("div", "rh-tag", "Which model answers where"));
    head.appendChild(names); c.appendChild(head);
    var ids = ["morning", "goodnight", "heartbeat"];
    (cm.seen || []).concat(Object.keys(cm.chosen)).forEach(function (id) { if (ids.indexOf(id) < 0) ids.push(id); });
    var models = cm.models || [], tower = cm.tower || {};
    ids.forEach(function (id) {
      var row = h("div", "rh-row"), sel = h("select", "rh-select"), pick = cm.chosen[id] || "";
      row.appendChild(h("div", "rh-name", channelLabel(id)));
      sel.setAttribute("aria-label", "Model for " + channelLabel(id));
      var own = h("option", "", "The brain's own"); own.value = ""; sel.appendChild(own);
      models.forEach(function (m) { var o = h("option", "", m.label); o.value = m.id; sel.appendChild(o); });
      if (pick && !models.some(function (m) { return m.id === pick; })) {
        var o = h("option", "", pick + (tower[id] ? "" : " (set in env)")); o.value = pick; sel.appendChild(o);
      }
      sel.value = pick;
      sel.disabled = !models.length && !pick;
      sel.addEventListener("change", function () {
        sel.disabled = true;
        fetch("/api/channel-models", { method: "POST", headers: { "Content-Type": "application/json" },
                                       body: JSON.stringify({ channel: id, model: sel.value || null }) })
          .then(function (x) { if (!x.ok) throw new Error(String(x.status)); return x.json(); })
          .then(function (now) { cm.chosen = now.chosen; cm.tower = now.tower; channelsCard(slot, cm); })
          .catch(function () { sel.disabled = false; sel.value = pick; });
      });
      row.appendChild(sel); c.appendChild(row);
    });
    c.appendChild(h("p", "rh-foot", models.length
      ? "Only models your brain's provider can serve. A pick it cannot serve after a brain switch falls back to the brain's own."
      : "No model list yet: it comes from the Aedelsten catalogue for your brain's provider."));
    slot.appendChild(c);
  }

  function mount(host) {
    if (!host) return;
    if (!document.getElementById("aeRhythmsCss")) {
      var st = h("style"); st.id = "aeRhythmsCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    var only = h("div", "rh"); only.id = "aeRhythmsView"; host.appendChild(only);
    var beat = h("div"), days = h("div"), chans = h("div");
    only.appendChild(beat); only.appendChild(days); only.appendChild(chans);
    fetch("/api/scheduler").then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) { heartbeatCard(beat, s); routinesCard(days, s); }).catch(function () {});
    fetch("/api/channel-models").then(function (r) { return r.ok ? r.json() : null; })
      .then(function (cm) { channelsCard(chans, cm); }).catch(function () {});
  }

  window.AeRhythmsMount = mount;
})();
