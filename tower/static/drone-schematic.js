/**
 * The live drone schematic — the work as it travels (/drone/briefs).
 *
 * The architecture diagram, but real: every lane of the tide (GET
 * /api/drone/tide, harness/drone_tide.py) is one token standing at the station
 * it has reached, and every token links to the brief the drone was given.
 * This view only watches: nothing here starts, stops or approves a job.
 * No dependency, and nothing fetched from anywhere but this body's own API.
 */
(function () {
  "use strict";

  var TIDE_URL = "/api/drone/tide";
  var EVERY_MS = 5000;

  // The five stations, in the order the work travels (docs/SPEC_palace_convoy.md §13).
  var STATIONS = [
    { stage: "handed_off", label: "Task handed off" },
    { stage: "copy", label: "Throwaway copy" },
    { stage: "tests", label: "Protected tests" },
    { stage: "patch", label: "Patch for review" },
    { stage: "verdict", label: "Verdict" },
  ];

  // Colours come from the page's own tokens (see the :root block of
  // drone_briefs.html); the alpha tints are the ones that page already uses.
  var CSS = [
    "#droneSchematic{margin:0 0 28px}",
    "#droneSchematic .ds-row{display:flex;align-items:stretch;gap:8px}",
    "#droneSchematic .ds-station{flex:1 1 0;min-width:0;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:10px 11px}",
    "#droneSchematic .ds-label{display:block;font-family:var(--mono);font-size:10px;letter-spacing:.04em;color:var(--amber);margin-bottom:8px;line-height:1.35}",
    "#droneSchematic .ds-tokens{display:flex;flex-wrap:wrap;gap:5px;min-height:21px}",
    "#droneSchematic .ds-job{display:inline-block;font-family:var(--mono);font-size:10.5px;line-height:1.3;padding:3px 8px;border:1px solid rgba(232,184,120,.45);border-radius:99px;background:rgba(232,184,120,.07);color:var(--amber);text-decoration:none}",
    "#droneSchematic .ds-job:hover{border-color:var(--amber);background:rgba(232,184,120,.16)}",
    "#droneSchematic .ds-job.stalled{border-style:dashed;border-color:var(--ink);color:var(--ink)}",
    "#droneSchematic .ds-empty{font-family:var(--mono);font-size:11px;color:var(--ink);opacity:.55;margin:10px 0 0}",
    "@media (max-width:640px){#droneSchematic .ds-row{flex-wrap:wrap}#droneSchematic .ds-station{flex:1 1 46%}}",
  ].join("");

  /** The station a lane has reached — a pure reading of state and last_tool. */
  function stageOf(lane) {
    var state = lane && lane.state;
    if (state === "done") return "verdict";
    if (state === "finished" || state === "reviewing") return "patch";
    if (state !== "running" && state !== "stalled") return "handed_off";
    var tool = lane.last_tool;
    if (tool === "run_tests") return "tests";
    if (tool === "finish") return "patch";
    if (!tool) return "handed_off";
    // Any other tool — list_dir, read_file, grep, write_file, replace_in_file and
    // whatever the drone reaches for next — is work inside the throwaway copy.
    return "copy";
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  var root = document.getElementById("droneSchematic");
  if (!root) return;

  var slots = {};       // stage -> the box this station's tokens live in

  function install() {
    document.head.appendChild(el("style", null, CSS));
    root.textContent = "";
    var row = el("div", "ds-row");
    for (var i = 0; i < STATIONS.length; i++) {
      var station = el("div", "ds-station");
      station.dataset.stage = STATIONS[i].stage;
      station.appendChild(el("span", "ds-label", STATIONS[i].label));
      var tokens = el("div", "ds-tokens");
      station.appendChild(tokens);
      slots[STATIONS[i].stage] = tokens;
      row.appendChild(station);
    }
    root.appendChild(row);
  }

  /** Every lane of every group, in the order the tide gives them. */
  function lanesOf(tide) {
    var out = [];
    var groups = (tide && tide.groups) || [];
    for (var i = 0; i < groups.length; i++) {
      var lanes = (groups[i] && groups[i].lanes) || [];
      for (var j = 0; j < lanes.length; j++) {
        if (lanes[j] && typeof lanes[j] === "object") out.push(lanes[j]);
      }
    }
    return out;
  }

  /** One token: a link to the brief the drone was handed, marked as the tide says. */
  function tokenFor(lane) {
    var id = lane.id == null ? "" : String(lane.id);
    var a = el("a", "ds-job", id);
    a.dataset.job = id;
    a.href = "/drone/brief/" + id;
    a.title = id + " · " + (lane.state || "unknown") + " · step " + (lane.steps || 0);
    if (lane.state === "stalled") a.classList.add("stalled");
    if (lane.verdict) a.dataset.verdict = String(lane.verdict);
    if (lane.convoy) a.dataset.convoy = String(lane.convoy);
    return a;
  }

  function render(tide) {
    for (var stage in slots) {
      if (Object.prototype.hasOwnProperty.call(slots, stage)) slots[stage].textContent = "";
    }
    var empty = root.querySelector(".ds-empty");
    if (empty) root.removeChild(empty);

    var lanes = lanesOf(tide);
    for (var i = 0; i < lanes.length; i++) {
      var slot = slots[stageOf(lanes[i])] || slots.handed_off;
      slot.appendChild(tokenFor(lanes[i]));
    }
    if (!lanes.length) root.appendChild(el("p", "ds-empty", "No drones at work."));
  }

  /** Redraw from the tide. A failed fetch keeps the last picture. */
  function refresh() {
    return fetch(TIDE_URL, { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("tide " + res.status);
        return res.json();
      })
      .then(render)
      .catch(function () {});
  }

  install();
  window.DroneSchematic = { stageOf: stageOf, refresh: refresh };
  refresh();
  window.setInterval(refresh, EVERY_MS);
})();
