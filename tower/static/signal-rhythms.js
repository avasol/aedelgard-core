/* THE HEARTBEAT — the first door under Memory (aedelgard-nav.js, door "rhythms").
 *
 *   GET  /api/scheduler            whether the heartbeat is on, its interval and
 *                                  the intervals on offer; no card without a scheduler
 *   POST /api/scheduler/heartbeat  {enabled: bool, interval: minutes}; the card is
 *                                  redrawn from the body's own answer
 *
 * Scheduled work beyond the heartbeat lives on Shelves (signal-shelves.js).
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
    ".rh-foot{font-size:12px;line-height:1.55;color:var(--muted)}"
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

  function mount(host) {
    if (!host) return;
    if (!document.getElementById("aeRhythmsCss")) {
      var st = h("style"); st.id = "aeRhythmsCss"; st.textContent = CSS; document.head.appendChild(st);
    }
    host.appendChild(h("h2", "mwc-title", "Heartbeat"));
    var only = h("div", "rh"); only.id = "aeRhythmsView"; host.appendChild(only);
    var beat = h("div"); only.appendChild(beat);
    fetch("/api/scheduler").then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) { heartbeatCard(beat, s); }).catch(function () {});
  }

  window.AeRhythmsMount = mount;
})();
