/* THE MODELS YOU CAN USE — the list behind "See the models you can use" on
 * the setup page (tower/templates/setup.html, movement 1).
 *
 * Reads GET /api/setup/models (the body's catalogue: live from Aedelsten, or
 * its cached or built-in copy) once, on first open, and draws each provider
 * with its current text models. Every name is written as text. Nothing is
 * fetched from another host.
 */
(function () {
  "use strict";

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function render(panel, data) {
    panel.textContent = "";
    (data.providers || []).forEach(function (p) {
      var row = el("div", "", null);
      row.style.cssText = "margin-top:12px;";
      var head = el("div", "", p.name + " · " + p.models.length);
      head.style.cssText = "font-weight:600;font-size:.85rem;color:var(--ink);";
      row.appendChild(head);
      if (p.note) {
        var note = el("div", "hint", p.note);
        note.style.marginTop = "2px";
        row.appendChild(note);
      }
      var chips = el("div", "modality-chips", null);
      p.models.forEach(function (name) { chips.appendChild(el("span", "chip", name)); });
      row.appendChild(chips);
      panel.appendChild(row);
    });
    var tail = "Plus any model you run yourself with Ollama, LM Studio or vLLM, and any " +
      "OpenAI-compatible API (OpenRouter, DeepSeek, xAI, Groq…). You add those in the next step or on the Keys page.";
    if (data.updated_at) tail += " Catalogue updated " + String(data.updated_at).slice(0, 10) + ".";
    var foot = el("p", "hint", tail);
    foot.style.marginTop = "12px";
    panel.appendChild(foot);
  }

  function init() {
    var toggle = document.getElementById("modelsToggle");
    var panel = document.getElementById("modelsPanel");
    if (!toggle || !panel) return;
    var loaded = false;
    toggle.addEventListener("click", function (ev) {
      ev.preventDefault();
      var open = panel.style.display !== "none";
      panel.style.display = open ? "none" : "block";
      toggle.textContent = open ? "See the models you can use →" : "Hide the model list";
      if (open || loaded) return;
      panel.textContent = "Loading…";
      fetch("/api/setup/models", { cache: "no-store" })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          loaded = true;
          render(panel, data);
          if (data.total) toggle.textContent = "Hide the list of " + data.total + " models";
        })
        .catch(function () { panel.textContent = "The model list could not be read. It is also on the Brain picker once you're in."; });
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
