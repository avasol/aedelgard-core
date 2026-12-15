/**
 * THE MARKDOWN READER — one reader for every Markdown file the Tower shows.
 *
 *   AeMarkdown.render(text, parentEl, {onWikilink: fn(target)})
 *       builds the document into parentEl from DOM nodes only (no innerHTML),
 *       so nothing in the file can become markup or script. Lifted from the
 *       Mission vault's reader (signal-notarize.js), which now calls this one.
 *   AeMarkdown.open({path})                       a file from /api/markdown
 *   AeMarkdown.open({text, name, editable, onSave})  text a page already holds
 *       a modal reader with Copy, Download and Edit. Saving is a button press,
 *       never automatic; a file save sends the sha it was edited from and the
 *       body keeps the old text (tower/markdown_routes.py).
 *
 * On /chat it also catches clicks on links to Markdown files (/api/artifact
 * ?path=...md, or any same-origin path ending in .md) and on code spans that
 * hold a .md path, and opens them here. A sealed note (notarized/) opens in
 * Mission instead, through AeNotarize.open, when that page part is loaded.
 * Ctrl/Cmd/Shift-click and ?download= links keep the browser's own behaviour.
 */
(function () {
  "use strict";

  var STYLE_ID = "aemdStyle";
  var NS = "http://www.w3.org/2000/svg";
  var MD_PATH = /\.(?:md|markdown)$/i;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function injectStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var css = [
      // the document
      ".aemd-p{margin:0 0 10px;line-height:1.6}",
      ".aemd-h{margin:16px 0 8px;color:var(--ink-strong);font-family:var(--sans,system-ui,sans-serif);line-height:1.25}",
      "h1.aemd-h{font-size:22px}h2.aemd-h{font-size:18px}h3.aemd-h{font-size:15.5px}h4.aemd-h,h5.aemd-h,h6.aemd-h{font-size:13.5px}",
      ".aemd-code{margin:0 0 12px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:rgba(var(--ink-rgb,245,235,220),.04);overflow:auto;font:12px/1.5 var(--mono,monospace);white-space:pre}",
      ".aemd-inline-code{padding:1px 5px;border-radius:4px;background:rgba(var(--ink-rgb,245,235,220),.07);font:.9em var(--mono,monospace)}",
      ".aemd-hr{border:0;border-top:1px solid var(--line);margin:16px 0}",
      ".aemd-list{margin:0 0 10px;padding-left:22px;line-height:1.55}",
      ".aemd-task{list-style:none;margin-left:-20px}.aemd-task-check{margin:0 7px 0 0;vertical-align:-1px}",
      ".aemd-quote{margin:0 0 12px;padding:2px 12px;border-left:3px solid rgba(var(--amber-rgb),.45);color:var(--muted)}",
      ".aemd-callout{margin:0 0 12px;padding:9px 12px;border:1px solid rgba(var(--amber-rgb),.35);border-radius:9px;background:rgba(var(--amber-rgb),.06)}",
      ".aemd-callout .aemd-p:last-child,.aemd-quote .aemd-p:last-child{margin-bottom:0}",
      ".aemd-callout-title{font-weight:600;color:var(--amber);margin-bottom:4px}",
      ".aemd-table-wrap{overflow:auto;margin:0 0 12px}",
      ".aemd-table{border-collapse:collapse;font-size:12.5px}",
      ".aemd-table th,.aemd-table td{border:1px solid var(--line);padding:5px 9px;vertical-align:top}",
      ".aemd-table th{color:var(--ink-strong);background:rgba(var(--amber-rgb),.06)}",
      ".aemd-link{color:var(--amber)}",
      ".aemd-img{max-width:100%;border-radius:6px}",
      ".aemd-wikilink{appearance:none;border:0;background:none;padding:0;color:var(--amber);font:inherit;text-decoration:underline dotted;cursor:pointer}",
      ".aemd-schematic{margin:0 0 12px}.aemd-schematic svg{max-width:100%;height:auto}",
      ".aemd-schematic-cap{color:var(--muted);font-size:11.5px;margin-top:4px}",
      // chat: code spans that name a Markdown file
      "code.aemd-pathcode{cursor:pointer;text-decoration:underline dotted rgba(var(--amber-rgb),.7);text-underline-offset:3px}",
      "code.aemd-pathcode:hover,code.aemd-pathcode:focus-visible{color:var(--amber);outline:none}",
      // the modal
      ".aemd-back [hidden]{display:none!important}",
      ".aemd-back{position:fixed;inset:0;z-index:9000;display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.55);padding:3vh 3vw}",
      ".aemd-panel{display:flex;flex-direction:column;width:min(1100px,100%);height:min(900px,100%);border:1px solid var(--line);border-radius:14px;background:var(--panel,var(--bg,#16130f));color:var(--ink);box-shadow:0 20px 60px rgba(0,0,0,.5);overflow:hidden}",
      ".aemd-head{display:flex;align-items:center;gap:12px;padding:12px 14px;border-bottom:1px solid var(--line)}",
      ".aemd-titles{flex:1;min-width:0}",
      ".aemd-name{display:block;color:var(--ink-strong);font:600 15px/1.25 var(--sans,system-ui,sans-serif);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".aemd-path{display:block;color:var(--muted);font:500 11px/1.4 var(--mono,monospace);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".aemd-actions{display:flex;gap:7px;flex-wrap:wrap;justify-content:flex-end}",
      ".aemd-btn{appearance:none;border:1px solid var(--line);border-radius:8px;background:rgba(var(--amber-rgb),.055);color:var(--ink-strong);padding:7px 11px;font:600 12px/1 var(--sans,system-ui,sans-serif);cursor:pointer}",
      ".aemd-btn:hover:not(:disabled),.aemd-btn:focus-visible{border-color:rgba(var(--amber-rgb),.55);background:rgba(var(--amber-rgb),.12);outline:none}",
      ".aemd-btn:disabled{opacity:.45;cursor:not-allowed}",
      ".aemd-btn-primary{background:var(--amber);border-color:var(--amber);color:var(--on-amber,#211c14)}",
      ".aemd-btn-primary:hover:not(:disabled){background:var(--amber);filter:brightness(1.06)}",
      ".aemd-note{padding:7px 14px;border-bottom:1px solid var(--line);color:var(--muted);font:500 11.5px/1.4 var(--mono,monospace)}",
      ".aemd-note[data-tone='bad']{color:var(--bad,#d98a8a)}.aemd-note[data-tone='ok']{color:var(--ok,#9cc28a)}",
      ".aemd-main{flex:1;min-height:0;display:flex}",
      ".aemd-view{flex:1;min-width:0;overflow:auto;padding:18px 22px;font-size:13.5px}",
      ".aemd-editor{flex:1;min-width:0;border:0;border-right:1px solid var(--line);resize:none;padding:16px 18px;background:rgba(var(--ink-rgb,245,235,220),.025);color:var(--ink);font:12.5px/1.55 var(--mono,monospace);outline:none}",
      ".aemd-foot{display:flex;align-items:center;gap:8px;padding:10px 14px;border-top:1px solid var(--line)}",
      ".aemd-foot-note{flex:1;color:var(--muted);font-size:11.5px}",
      "@media (max-width:760px){.aemd-main{flex-direction:column}.aemd-editor{border-right:0;border-bottom:1px solid var(--line)}.aemd-head{flex-wrap:wrap}}"
    ].join("\n");
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
  }

  // ── THE RENDERER (lifted from signal-notarize.js, classes renamed) ──

  function isHr(line) {
    return /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line);
  }

  function isBlockStart(line) {
    return /^\s*(```|#{1,6}\s|>\s*\[!|>|[-•*+]\s+|\d+[.)]\s+)/.test(line) ||
      /^\s*\|/.test(line) || isHr(line);
  }

  function safeUrl(raw) {
    var url = String(raw == null ? "" : raw).trim();
    if (!url) return "";
    if (/^(?:javascript|vbscript|data|file)\s*:/i.test(url)) return "";
    return url;
  }

  function Renderer(opts) {
    this.onWikilink = opts && typeof opts.onWikilink === "function" ? opts.onWikilink : null;
  }

  Renderer.prototype.wikilink = function (parent, target, label) {
    var t = String(target || "").trim();
    if (!t) return;
    if (!this.onWikilink) { parent.appendChild(document.createTextNode(label || t)); return; }
    var go = this.onWikilink;
    var b = el("button", "aemd-wikilink", label || t);
    b.type = "button";
    b.setAttribute("data-wikilink", t);
    b.title = "Open " + t;
    b.addEventListener("click", function (ev) { ev.preventDefault(); go(t); });
    parent.appendChild(b);
  };

  Renderer.prototype.image = function (parent, alt, src) {
    var url = safeUrl(src);
    if (!url) { if (alt) parent.appendChild(document.createTextNode(alt)); return; }
    var img = el("img", "aemd-img");
    img.setAttribute("alt", alt || "");
    img.setAttribute("src", url);
    img.setAttribute("loading", "lazy");
    parent.appendChild(img);
  };

  Renderer.prototype.link = function (parent, label, href) {
    var url = safeUrl(href);
    if (!url) { parent.appendChild(document.createTextNode(label || "")); return; }
    var a = el("a", "aemd-link", label || url);
    a.setAttribute("href", url);
    a.setAttribute("target", "_blank");
    a.setAttribute("rel", "noopener noreferrer");
    parent.appendChild(a);
  };

  Renderer.prototype.inline = function (parent, text) {
    var source = text == null ? "" : String(text);
    var re = /\[\[([^\]|]+)(?:\|([^\]]+))?\]\]|!\[([^\]]*)\]\(([^)\s]+)\)|\[([^\]]+)\]\(([^)\s]+)\)|`([^`]+)`|\*\*([^*]+)\*\*|\*([^*]+)\*|~~([^~]+)~~/g;
    var last = 0, m, box;
    while ((m = re.exec(source))) {
      if (m.index > last) parent.appendChild(document.createTextNode(source.slice(last, m.index)));
      if (m[1] != null) this.wikilink(parent, m[1].trim(), (m[2] || m[1]).trim());
      else if (m[3] != null) this.image(parent, m[3], m[4]);
      else if (m[5] != null) this.link(parent, m[5], m[6]);
      else if (m[7] != null) parent.appendChild(el("code", "aemd-inline-code", m[7]));
      else {
        box = el(m[8] != null ? "strong" : m[9] != null ? "em" : "del");
        this.inline(box, m[8] != null ? m[8] : m[9] != null ? m[9] : m[10]);
        parent.appendChild(box);
      }
      last = re.lastIndex;
    }
    if (last < source.length) parent.appendChild(document.createTextNode(source.slice(last)));
  };

  function splitTableRow(line) {
    var text = String(line == null ? "" : line).trim();
    if (text.charAt(0) === "|") text = text.slice(1);
    if (text.charAt(text.length - 1) === "|") text = text.slice(0, -1);
    var cells = [], buf = "", wikiDepth = 0, inCode = false;
    for (var k = 0; k < text.length; k++) {
      var ch = text.charAt(k), next = text.charAt(k + 1);
      if (ch === "`") { inCode = !inCode; buf += ch; continue; }
      if (!inCode && ch === "[" && next === "[") { wikiDepth += 1; buf += "[["; k++; continue; }
      if (!inCode && wikiDepth > 0 && ch === "]" && next === "]") { wikiDepth -= 1; buf += "]]"; k++; continue; }
      if (ch === "|" && !inCode && wikiDepth === 0) { cells.push(buf.trim()); buf = ""; continue; }
      buf += ch;
    }
    cells.push(buf.trim());
    return cells;
  }

  function isDelimiterRow(line) {
    if (line == null || String(line).indexOf("|") === -1) return false;
    var cells = splitTableRow(line);
    return cells.length > 0 && cells.every(function (cell) { return /^:?-{3,}:?$/.test(cell); });
  }

  function alignOf(cell) {
    var s = String(cell || "").trim();
    var left = s.charAt(0) === ":", right = s.charAt(s.length - 1) === ":";
    if (left && right) return "center";
    return right ? "right" : "left";
  }

  Renderer.prototype.table = function (headers, aligns, rows) {
    var self = this;
    var wrap = el("div", "aemd-table-wrap");
    var table = el("table", "aemd-table");
    var cols = headers.length;
    rows.forEach(function (row) { if (row.length > cols) cols = row.length; });
    function row(cells, tag) {
      var tr = el("tr");
      for (var c = 0; c < cols; c++) {
        var cell = el(tag);
        cell.style.textAlign = aligns[c] || "left";
        self.inline(cell, cells[c] != null ? cells[c] : "");
        tr.appendChild(cell);
      }
      return tr;
    }
    var thead = el("thead");
    thead.appendChild(row(headers, "th"));
    table.appendChild(thead);
    var tbody = el("tbody");
    rows.forEach(function (r) { tbody.appendChild(row(r, "td")); });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  };

  function parseCollapsedTable(line) {
    var tokens = splitTableRow(line);
    var delimStart = -1, delimCount = 0, k;
    for (k = 0; k < tokens.length; k++) {
      if (/^:?-{3,}:?$/.test(tokens[k])) {
        if (delimStart < 0) delimStart = k;
        delimCount += 1;
      } else if (delimStart >= 0) {
        break;
      }
    }
    if (delimStart < 0 || !delimCount) return null;
    var headers = tokens.slice(0, delimStart).filter(function (cell) { return cell !== ""; });
    if (!headers.length) return null;
    var delimCells = tokens.slice(delimStart, delimStart + delimCount);
    var rest = tokens.slice(delimStart + delimCount);
    while (rest.length && rest[0] === "") rest.shift();
    while (rest.length && rest[rest.length - 1] === "") rest.pop();
    if (!rest.length) return null;
    var cols = Math.max(headers.length, delimCells.length);
    var rows = [];
    for (k = 0; k < rest.length; k += cols) {
      var r = rest.slice(k, k + cols);
      while (r.length < cols) r.push("");
      rows.push(r);
    }
    while (headers.length < cols) headers.push("");
    return { headers: headers, aligns: delimCells.map(alignOf), rows: rows };
  }

  function stripUnsafeAttributes(node) {
    if (!node || !node.attributes) return;
    var attrs = [];
    for (var i = 0; i < node.attributes.length; i++) attrs.push(node.attributes[i]);
    attrs.forEach(function (attr) {
      var name = String(attr.name || ""), lower = name.toLowerCase(), value = String(attr.value || "");
      var unsafe = lower.indexOf("on") === 0 || /javascript\s*:/i.test(value);
      if (!unsafe && /(?:^|:)(?:href|src)$/.test(lower)) unsafe = /^\s*(?:javascript|vbscript|data|file)\s*:/i.test(value);
      if (!unsafe && lower === "style") unsafe = /vbscript\s*:/i.test(value);
      if (unsafe) node.removeAttribute(name);
    });
  }

  function parseSvg(text) {
    if (typeof DOMParser === "undefined") return null;
    var doc, root;
    try {
      doc = new DOMParser().parseFromString(String(text == null ? "" : text).trim(), "image/svg+xml");
      if (!doc || !doc.documentElement || doc.getElementsByTagName("parsererror").length) return null;
      if (String(doc.documentElement.namespaceURI) !== NS) return null;
      root = document.importNode(doc.documentElement, true);
    } catch (err) {
      return null;
    }
    var all = root.querySelectorAll("*");
    for (var i = all.length - 1; i >= 0; i--) {
      var tag = String(all[i].localName || "").toLowerCase();
      if (tag === "script" || tag === "foreignobject" || tag === "iframe" || tag === "object" || tag === "embed") {
        all[i].parentNode.removeChild(all[i]);
      } else {
        stripUnsafeAttributes(all[i]);
      }
    }
    stripUnsafeAttributes(root);
    return root;
  }

  Renderer.prototype.simpleLines = function (lines, parent) {
    var self = this;
    (lines || []).forEach(function (line) {
      if (!line || !line.trim()) return;
      var p = el("p", "aemd-p");
      self.inline(p, line.trim());
      parent.appendChild(p);
    });
  };

  // One block starting at lines[i]; returns the index after it.
  Renderer.prototype.block = function (lines, i, parent) {
    var line = lines[i], m, k, box;
    if ((m = line.match(/^\s*```\s*(.*)$/))) {
      var info = m[1].trim().split(/\s+/), tag = (info.shift() || "").toLowerCase(), caption = info.join(" ");
      var code = [];
      for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) code.push(lines[i]);
      var text = code.join("\n"), trimmed = text.trim();
      var svg = (tag === "svg" || tag === "schematic" || tag === "diagram" ||
        (/^<svg[\s>]/i.test(trimmed) && /<\/svg>$/i.test(trimmed))) ? parseSvg(text) : null;
      if (svg) {
        box = el("figure", "aemd-schematic");
        box.appendChild(svg);
        if (caption) box.appendChild(el("figcaption", "aemd-schematic-cap", caption));
      } else {
        box = el("pre", "aemd-code");
        box.appendChild(el("code", null, text));
      }
      parent.appendChild(box);
      return i + 1;
    }
    if (isHr(line)) { parent.appendChild(el("hr", "aemd-hr")); return i + 1; }
    if ((m = line.match(/^(#{1,6})\s+(.*)$/))) {
      box = el("h" + m[1].length, "aemd-h");
      this.inline(box, m[2]);
      parent.appendChild(box);
      return i + 1;
    }
    if (line.indexOf("|") !== -1 && i + 1 < lines.length && isDelimiterRow(lines[i + 1])) {
      var headers = splitTableRow(line), aligns = splitTableRow(lines[i + 1]).map(alignOf), rows = [];
      for (i += 2; i < lines.length && lines[i].trim() && lines[i].indexOf("|") !== -1 && !isDelimiterRow(lines[i]); i++) {
        rows.push(splitTableRow(lines[i]));
      }
      parent.appendChild(this.table(headers, aligns, rows));
      return i;
    }
    if (/\|\s*:?-{3,}:?\s*\|/.test(line) && (m = parseCollapsedTable(line))) {
      parent.appendChild(this.table(m.headers, m.aligns, m.rows));
      return i + 1;
    }
    if ((m = line.match(/^\s*>\s*\[!([^\]]+)\]\s*(.*)$/))) {
      var body = [];
      for (i++; i < lines.length && /^\s*>/.test(lines[i]); i++) {
        var quoted = lines[i].replace(/^\s*>\s?/, "");
        if (/^\s*\[!/.test(quoted)) break;
        body.push(quoted);
      }
      box = el("div", "aemd-callout");
      box.setAttribute("data-callout", m[1].trim().toLowerCase().replace(/[^a-z0-9_-]/g, ""));
      if (m[2].trim()) { var t = el("div", "aemd-callout-title"); this.inline(t, m[2].trim()); box.appendChild(t); }
      if (body.length) { var b = el("div", "aemd-callout-body"); this.simpleLines(body, b); box.appendChild(b); }
      parent.appendChild(box);
      return i;
    }
    if (/^\s*>/.test(line)) {
      var q = [];
      for (; i < lines.length && /^\s*>/.test(lines[i]); i++) q.push(lines[i].replace(/^\s*>\s?/, ""));
      box = el("blockquote", "aemd-quote");
      this.simpleLines(q, box);
      parent.appendChild(box);
      return i;
    }
    var bullet = /^\s*[-*•+]\s+/, numbered = /^\s*\d+[.)]\s+/;
    if (bullet.test(line) || numbered.test(line)) {
      var marker = bullet.test(line) ? bullet : numbered;
      box = el(marker === bullet ? "ul" : "ol", "aemd-list");
      for (; i < lines.length && marker.test(lines[i]); i++) {
        var li = el("li"), item = lines[i].replace(marker, ""), task = marker === bullet && item.match(/^\[([ xX])\]\s*(.*)$/);
        if (task) {
          li.className = "aemd-task";
          var check = el("input", "aemd-task-check");
          check.type = "checkbox";
          check.disabled = true;
          check.checked = task[1].toLowerCase() === "x";
          li.appendChild(check);
          item = task[2];
        }
        this.inline(li, item);
        box.appendChild(li);
      }
      parent.appendChild(box);
      return i;
    }
    var para = [];
    for (k = i; k < lines.length && lines[k].trim() && (k === i || !isBlockStart(lines[k])); k++) para.push(lines[k].trim());
    box = el("p", "aemd-p");
    this.inline(box, para.join(" "));
    parent.appendChild(box);
    return k;
  };

  function render(text, parent, opts) {
    injectStyle();
    var r = new Renderer(opts);
    var lines = String(text == null ? "" : text).replace(/\r\n?/g, "\n").split("\n");
    var i = 0;
    while (i < lines.length) {
      if (/^\s*$/.test(lines[i])) { i++; continue; }
      i = r.block(lines, i, parent);
    }
    return parent;
  }

  // ── THE VIEWER ──

  var current = null;   // the one open viewer

  function dirOf(path) {
    var cut = String(path || "").lastIndexOf("/");
    return cut < 0 ? "" : path.slice(0, cut + 1);
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise(function (resolve, reject) {
      var ta = el("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      ta.parentNode.removeChild(ta);
      if (ok) resolve(); else reject(new Error("copy refused"));
    });
  }

  function download(name, text) {
    var url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
    var a = el("a");
    a.href = url;
    a.download = name || "note.md";
    document.body.appendChild(a);
    a.click();
    a.parentNode.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function button(label, cls) {
    var b = el("button", "aemd-btn" + (cls ? " " + cls : ""), label);
    b.type = "button";
    return b;
  }

  function Viewer(doc) {
    // doc: {name, path, text, sha, writable, sealed, onSave}
    this.doc = doc;
    this.editing = false;
    this.build();
    this.show();
  }

  Viewer.prototype.build = function () {
    var self = this, doc = this.doc;
    var back = this.back = el("div", "aemd-back");
    var panel = el("div", "aemd-panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    panel.setAttribute("aria-label", doc.name || "Markdown");
    var head = el("header", "aemd-head");
    var titles = el("div", "aemd-titles");
    titles.appendChild(el("span", "aemd-name", doc.name || "Markdown"));
    if (doc.path) titles.appendChild(el("span", "aemd-path", doc.path));
    head.appendChild(titles);
    var actions = el("div", "aemd-actions");
    this.copyBtn = button("Copy");
    this.downloadBtn = button("Download");
    this.editBtn = button("Edit");
    this.closeBtn = button("Close");
    this.closeBtn.setAttribute("aria-label", "Close the reader");
    if (!doc.writable) {
      this.editBtn.disabled = true;
      this.editBtn.title = doc.sealed ? "Sealed note: editing would break its seal" : "This file is read-only here";
    }
    [this.copyBtn, this.downloadBtn, this.editBtn, this.closeBtn].forEach(function (b) { actions.appendChild(b); });
    head.appendChild(actions);
    this.note = el("div", "aemd-note");
    this.note.hidden = true;
    var main = el("div", "aemd-main");
    this.editor = el("textarea", "aemd-editor");
    this.editor.spellcheck = false;
    this.editor.setAttribute("aria-label", "Markdown source");
    this.editor.hidden = true;
    this.view = el("div", "aemd-view");
    main.appendChild(this.editor);
    main.appendChild(this.view);
    var foot = this.foot = el("footer", "aemd-foot");
    foot.hidden = true;
    foot.appendChild(el("span", "aemd-foot-note", doc.path
      ? "Saving keeps a copy of the old text in memory/md_backups/."
      : "Saving hands the text back to the page that opened it."));
    this.cancelBtn = button("Cancel");
    this.saveBtn = button("Save", "aemd-btn-primary");
    foot.appendChild(this.cancelBtn);
    foot.appendChild(this.saveBtn);
    panel.appendChild(head);
    panel.appendChild(this.note);
    panel.appendChild(main);
    panel.appendChild(foot);
    back.appendChild(panel);
    this.panel = panel;

    this.copyBtn.addEventListener("click", function () {
      copyText(self.text()).then(function () { self.say("Copied.", "ok"); },
        function () { self.say("The browser refused the copy. Select the text and copy it by hand.", "bad"); });
    });
    this.downloadBtn.addEventListener("click", function () { download(doc.name, self.text()); });
    this.editBtn.addEventListener("click", function () { self.setEditing(true); });
    this.cancelBtn.addEventListener("click", function () {
      if (self.dirty() && !window.confirm("Discard your edits?")) return;
      self.setEditing(false);
    });
    this.saveBtn.addEventListener("click", function () { self.save(); });
    this.closeBtn.addEventListener("click", function () { self.close(); });
    back.addEventListener("mousedown", function (ev) { if (ev.target === back) self.close(); });
    var timer = 0;
    this.editor.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () { self.paint(self.editor.value); }, 150);
    });
    // on the document, not the panel: a hidden Save button drops focus to <body>
    this.onKey = function (ev) {
      if (ev.key === "Escape") { ev.preventDefault(); self.close(); }
      if (self.editing && (ev.ctrlKey || ev.metaKey) && (ev.key === "s" || ev.key === "S")) { ev.preventDefault(); self.save(); }
    };
  };

  Viewer.prototype.text = function () { return this.editing ? this.editor.value : this.doc.text; };
  Viewer.prototype.dirty = function () { return this.editing && this.editor.value !== this.doc.text; };

  Viewer.prototype.say = function (message, tone) {
    this.note.hidden = !message;
    this.note.textContent = message || "";
    this.note.setAttribute("data-tone", tone || "");
  };

  Viewer.prototype.paint = function (text) {
    var self = this, base = dirOf(this.doc.path);
    while (this.view.firstChild) this.view.removeChild(this.view.firstChild);
    render(text, this.view, {
      onWikilink: function (target) {
        if (self.doc.path) openPath(base + target.replace(/\.(?:md|markdown)$/i, "") + ".md");
      }
    });
  };

  // A relative .md link inside a file names its sibling: the path it opens, or "".
  Viewer.prototype.relative = function (href) {
    var bare = String(href || "").split(/[?#]/)[0];
    if (!this.doc.path || /^(?:[a-z][a-z0-9+.-]*:|\/)/i.test(bare) || !MD_PATH.test(bare)) return "";
    try {
      return decodeURIComponent(new URL(bare, "http://x/" + dirOf(this.doc.path)).pathname.slice(1));
    } catch (e) {
      return "";
    }
  };

  Viewer.prototype.setEditing = function (on) {
    this.editing = !!on;
    this.editor.hidden = !on;
    this.foot.hidden = !on;
    this.editBtn.hidden = on;
    if (on) {
      this.editor.value = this.doc.text;
      this.say("");
      this.editor.focus();
    } else {
      this.paint(this.doc.text);
    }
  };

  Viewer.prototype.save = function () {
    var self = this, doc = this.doc, text = this.editor.value;
    if (!this.dirty()) { this.setEditing(false); return; }
    this.saveBtn.disabled = true;
    this.say("Saving…");
    var done = doc.onSave
      ? Promise.resolve(doc.onSave(text)).then(function () { return {}; })
      : fetch("/api/markdown", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: doc.path, text: text, sha: doc.sha })
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok || !d.ok) throw new Error(d.error || ("save failed (" + r.status + ")"));
          return d;
        });
      });
    done.then(function (d) {
      doc.text = text;
      if (d.sha) doc.sha = d.sha;
      self.saveBtn.disabled = false;
      self.setEditing(false);
      self.say(d.backup ? "Saved. The old text is kept in " + d.backup + "." : "Saved.", "ok");
    }, function (err) {
      self.saveBtn.disabled = false;
      self.say("Not saved: " + (err && err.message || "error") + ". Your edits are still here; copy them before closing.", "bad");
    });
  };

  Viewer.prototype.show = function () {
    if (current) current.remove();
    current = this;
    injectStyle();
    this.paint(this.doc.text);
    document.body.appendChild(this.back);
    document.addEventListener("keydown", this.onKey, true);
    this.closeBtn.focus();
  };

  Viewer.prototype.remove = function () {
    if (this.back.parentNode) this.back.parentNode.removeChild(this.back);
    document.removeEventListener("keydown", this.onKey, true);
    if (current === this) current = null;
  };

  Viewer.prototype.close = function () {
    if (this.dirty() && !window.confirm("Close and discard your edits?")) return;
    this.remove();
  };

  function openSealedInMission(path) {
    var vault = window.AeNotarize;
    if (!vault || typeof vault.open !== "function") return false;
    try { vault.open(path); } catch (e) { return false; }
    return true;
  }

  function openPath(path) {
    return fetch("/api/markdown?path=" + encodeURIComponent(path), { headers: { Accept: "application/json" } })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok || !d.ok) throw new Error(d.error || ("could not open (" + r.status + ")"));
          return d;
        });
      })
      .then(function (d) {
        if (d.sealed && openSealedInMission(d.path)) return null;
        return new Viewer({ name: d.name, path: d.path, text: d.text, sha: d.sha, writable: !!d.writable, sealed: !!d.sealed });
      }, function (err) {
        var v = new Viewer({ name: path.split("/").pop(), path: path, text: "", writable: false });
        v.say("Could not open this file: " + err.message, "bad");
        return v;
      });
  }

  function open(opts) {
    opts = opts || {};
    if (opts.path) return openPath(String(opts.path));
    return Promise.resolve(new Viewer({
      name: opts.name || "note.md", path: "", text: String(opts.text == null ? "" : opts.text), sha: "",
      writable: !!(opts.editable && typeof opts.onSave === "function"), sealed: false,
      onSave: typeof opts.onSave === "function" ? opts.onSave : null
    }));
  }

  // ── CHAT: links and code spans that point at Markdown ──

  // The file a chat link points at, or "" when it is not a Markdown file.
  function markdownTarget(href) {
    var url;
    try { url = new URL(href, window.location.href); } catch (e) { return ""; }
    if (url.origin !== window.location.origin) return "";
    if (url.pathname === "/api/artifact") {
      var dl = url.searchParams.get("download");
      if (dl != null && !/^(?:|0|false|no|off|none|null)$/i.test(dl.trim())) return "";
      var p = url.searchParams.get("path") || "";
      return MD_PATH.test(p) ? p : "";
    }
    var path;
    try { path = decodeURIComponent(url.pathname); } catch (e2) { return ""; }
    return MD_PATH.test(path) ? path.replace(/^\/+/, "") : "";
  }

  function pathInCode(code) {
    if (code.closest("pre, a, .aemd-panel")) return "";
    var t = (code.textContent || "").trim();
    if (!/^[^\s`<>"'|*?]+\.(?:md|markdown)$/i.test(t)) return "";
    return t.replace(/\\/g, "/");
  }

  function markCodes(root) {
    if (!root || root.nodeType !== 1) return;
    var codes = root.tagName === "CODE" ? [root] : root.querySelectorAll("code");
    for (var i = 0; i < codes.length; i++) {
      var c = codes[i];
      if (c.classList.contains("aemd-pathcode") || !pathInCode(c)) continue;
      c.classList.add("aemd-pathcode");
      c.setAttribute("role", "link");
      c.setAttribute("tabindex", "0");
      c.title = "Open in the Markdown reader";
    }
  }

  function onClick(ev) {
    if (ev.defaultPrevented || ev.button !== 0 || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return;
    var t = ev.target;
    if (!t || !t.closest) return;
    var code = t.closest("code.aemd-pathcode");
    var a = code ? null : t.closest("a[href]");
    var href = a && !a.hasAttribute("download") ? a.getAttribute("href") : "";
    var inView = current && a && current.view.contains(a);
    var path = code ? pathInCode(code) : href ? (inView && current.relative(href)) || markdownTarget(href) : "";
    if (!path) return;
    ev.preventDefault();
    ev.stopPropagation();
    openPath(path);
  }

  function onKey(ev) {
    if (ev.key !== "Enter" || !ev.target || !ev.target.classList || !ev.target.classList.contains("aemd-pathcode")) return;
    ev.preventDefault();
    openPath(pathInCode(ev.target));
  }

  function watch() {
    injectStyle();
    markCodes(document.body);
    var pending = [];
    var queued = false;
    new MutationObserver(function (records) {
      records.forEach(function (r) { for (var i = 0; i < r.addedNodes.length; i++) pending.push(r.addedNodes[i]); });
      if (queued) return;
      queued = true;
      requestAnimationFrame(function () {
        queued = false;
        var nodes = pending;
        pending = [];
        nodes.forEach(markCodes);
      });
    }).observe(document.body, { childList: true, subtree: true });
    document.addEventListener("click", onClick, true);
    document.addEventListener("keydown", onKey, true);
  }

  window.AeMarkdown = { render: render, open: open, markdownTarget: markdownTarget };
  if (document.body) watch(); else document.addEventListener("DOMContentLoaded", watch);
})();
