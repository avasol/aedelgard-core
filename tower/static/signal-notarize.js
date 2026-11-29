/**
 * THE NOTARIZED OBSIDIAN VAULT — a zero-prompt constellation inside Mind -> Mission.
 *
 * The body keeps a sealed vault of markdown documents. This file draws that
 * vault as a corridor switcher, a small SVG constellation, a document list and
 * a rich reader. It asks only the notarize routes for data and never changes a
 * document; reading and re-graphing are the whole surface.
 */
(function () {
  "use strict";

  var STYLE_ID = "nvStyle";
  var NS = "http://www.w3.org/2000/svg";

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function svgEl(tag, attrs) {
    var n = document.createElementNS(NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    }
    return n;
  }

  function clear(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function asArray(value) {
    if (Array.isArray(value)) return value;
    if (value && typeof value === "object") {
      return Object.keys(value).map(function (k) {
        var item = value[k];
        if (item && typeof item === "object") {
          if (item.id == null) item.id = k;
          return item;
        }
        return { id: k };
      });
    }
    return [];
  }

  function idOf(item) {
    if (item == null) return "";
    if (typeof item === "string") return item.trim();
    return String(item.id || item.node_id || [item.heading, item.slug].filter(Boolean).join("/") || "").trim();
  }

  function slugOf(item) {
    if (item == null) return "";
    if (typeof item === "string") return item.trim();
    return String(item.slug || item.heading || item.id || item.name || "").trim();
  }

  function prettyId(id) {
    var tail = String(id || "").split("/").pop() || String(id || "");
    return tail.replace(/[-_]+/g, " ");
  }

  function injectStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var css = [
      "#notarizeVault.nv-wrap{position:relative;margin:18px 0 0;padding:18px;border:1px solid var(--line);border-radius:16px;background:radial-gradient(circle at 12% -18%,rgba(var(--amber-rgb),.13),transparent 44%),radial-gradient(circle at 96% 4%,rgba(var(--amber-rgb),.05),transparent 30%),linear-gradient(155deg,var(--surface-2),var(--surface-1) 62%,#080706);color:var(--ink);font:14px/1.55 var(--sans,system-ui,sans-serif);box-shadow:0 26px 80px rgba(0,0,0,.44),inset 0 1px 0 rgba(255,255,255,.035);overflow:hidden}",
      "#notarizeVault.nv-wrap *{box-sizing:border-box}",
      "#notarizeVault .nv-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:0 0 14px}",
      "#notarizeVault .nv-eyebrow{display:block;color:var(--amber);font:600 10px/1 var(--mono,monospace);letter-spacing:.22em;text-transform:uppercase}",
      "#notarizeVault .nv-heading-title{margin:4px 0 0;color:var(--ink-strong);font:600 20px/1.15 var(--sans,system-ui,sans-serif);letter-spacing:-.015em}",
      "#notarizeVault .nv-sub{margin:5px 0 0;color:var(--muted);font-size:12px;max-width:58ch}",
      "#notarizeVault .nv-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}",
      "#notarizeVault .nv-btn{appearance:none;border:1px solid var(--line);border-radius:9px;background:rgba(var(--amber-rgb),.055);color:var(--ink-strong);padding:8px 12px;font:600 12px/1 var(--sans,system-ui,sans-serif);letter-spacing:.01em;cursor:pointer;transition:border-color .16s ease,background .16s ease,color .16s ease}",
      "#notarizeVault .nv-btn:hover,#notarizeVault .nv-btn:focus-visible{border-color:rgba(var(--amber-rgb),.55);background:rgba(var(--amber-rgb),.12);color:var(--ink-strong);outline:none}",
      "#notarizeVault .nv-btn-primary{background:var(--amber);border-color:rgba(var(--amber-rgb),.9);color:var(--on-amber,#211c14)}",
      "#notarizeVault .nv-btn-primary:hover,#notarizeVault .nv-btn-primary:focus-visible{background:var(--amber);color:var(--on-amber,#211c14);filter:brightness(1.06)}",
      "#notarizeVault #nvHeadings{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:0 0 10px}",
      "#notarizeVault .nv-pill{appearance:none;border:1px solid var(--line);border-radius:999px;background:transparent;color:var(--muted);padding:6px 11px;font:600 11px/1 var(--mono,monospace);letter-spacing:.02em;cursor:pointer;transition:border-color .16s ease,color .16s ease,background .16s ease}",
      "#notarizeVault .nv-pill:hover,#notarizeVault .nv-pill:focus-visible{border-color:rgba(var(--amber-rgb),.46);color:var(--ink-strong);outline:none}",
      "#notarizeVault .nv-pill[aria-pressed='true']{background:rgba(var(--amber-rgb),.14);border-color:rgba(var(--amber-rgb),.52);color:var(--ink-strong)}",
      "#notarizeVault .nv-pill.nv-compass{border-color:rgba(var(--amber-rgb),.3);color:var(--amber)}",
      "#notarizeVault #nvStatusNote{min-height:16px;margin:2px 0 12px;color:var(--muted);font:500 11.5px/1.4 var(--mono,monospace);letter-spacing:.01em}",
      "#notarizeVault .nv-grid{display:grid;grid-template-columns:minmax(280px,1.08fr) minmax(260px,.92fr);gap:12px;align-items:stretch}",
      "#notarizeVault .nv-panel{border:1px solid var(--line);border-radius:13px;background:rgba(var(--ink-rgb,245,235,220),.018);padding:12px;min-width:0}",
      "#notarizeVault .nv-graph-panel{grid-column:1}",
      "#notarizeVault .nv-docs-panel{grid-column:2}",
      "#notarizeVault .nv-reader-panel{grid-column:1/-1}",
      "#notarizeVault .nv-panel-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:0 0 9px}",
      "#notarizeVault .nv-panel-label{color:var(--muted);font:600 10px/1 var(--mono,monospace);letter-spacing:.18em;text-transform:uppercase}",
      "#notarizeVault .nv-panel-count{color:var(--amber);font:600 10px/1 var(--mono,monospace)}",
      "#notarizeVault .nv-graph{display:block;width:100%;height:286px;border-radius:10px;background:radial-gradient(circle at 50% 45%,rgba(var(--amber-rgb),.055),transparent 64%),var(--surface-1);border:1px solid var(--line);overflow:visible}",
      "#notarizeVault .nv-edge{stroke:rgba(var(--amber-rgb),.18);stroke-width:1.15}",
      "#notarizeVault .nv-edge[data-kind='supersedes']{stroke:rgba(214,110,96,.45);stroke-dasharray:5 4}",
      "#notarizeVault .nv-edge[data-kind='cross_corridor']{stroke:rgba(var(--amber-rgb),.26);stroke-dasharray:2 4}",
      "#notarizeVault .nv-node{cursor:pointer;outline:none}",
      "#notarizeVault .nv-node circle.nv-node-halo{fill:transparent;stroke:transparent;stroke-width:7}",
      "#notarizeVault .nv-node circle.nv-node-dot{fill:var(--surface-2);stroke:rgba(var(--amber-rgb),.62);stroke-width:1.5;transition:fill .16s ease,stroke .16s ease,r .16s ease}",
      "#notarizeVault .nv-node:hover circle.nv-node-dot,#notarizeVault .nv-node:focus-visible circle.nv-node-dot{fill:rgba(var(--amber-rgb),.22);stroke:var(--amber);r:15}",
      "#notarizeVault .nv-node[data-status='superseded'] circle.nv-node-dot{opacity:.55;stroke-dasharray:3 2}",
      "#notarizeVault .nv-node.nv-node-active circle.nv-node-dot{fill:var(--amber);stroke:var(--amber)}",
      "#notarizeVault .nv-node text.nv-node-label{fill:var(--muted);font:500 10px/1 var(--mono,monospace);text-anchor:middle;pointer-events:none}",
      "#notarizeVault .nv-node.nv-node-active text.nv-node-label{fill:var(--ink-strong)}",
      "#notarizeVault #nvDocList{display:flex;flex-direction:column;gap:7px;max-height:286px;overflow:auto;padding-right:2px}",
      "#notarizeVault .nv-doc-card{appearance:none;display:block;width:100%;text-align:left;border:1px solid var(--line);border-radius:10px;background:var(--surface-1);color:var(--ink);padding:9px 10px;cursor:pointer;font:inherit;transition:border-color .16s ease,background .16s ease,transform .16s ease}",
      "#notarizeVault .nv-doc-card:hover,#notarizeVault .nv-doc-card:focus-visible{border-color:rgba(var(--amber-rgb),.46);background:var(--surface-2);outline:none;transform:translateX(1px)}",
      "#notarizeVault .nv-doc-card.nv-active{border-color:rgba(var(--amber-rgb),.62);background:rgba(var(--amber-rgb),.07)}",
      "#notarizeVault .nv-doc-top{display:flex;align-items:center;justify-content:space-between;gap:8px}",
      "#notarizeVault .nv-doc-title{color:var(--ink-strong);font-weight:600;font-size:12.5px;line-height:1.3}",
      "#notarizeVault .nv-doc-meta{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin-top:5px}",
      "#notarizeVault .nv-chip,#notarizeVault .nv-badge{display:inline-flex;align-items:center;gap:3px;border:1px solid var(--line);border-radius:999px;padding:2px 6px;color:var(--muted);font:500 9.5px/1.25 var(--mono,monospace);letter-spacing:.02em;white-space:nowrap}",
      "#notarizeVault .nv-badge[data-status='active']{color:var(--amber);border-color:rgba(var(--amber-rgb),.36);background:rgba(var(--amber-rgb),.08)}",
      "#notarizeVault .nv-badge[data-status='superseded']{color:var(--muted);border-style:dashed}",
      "#notarizeVault .nv-verified{color:var(--amber);border-color:rgba(var(--amber-rgb),.42);background:rgba(var(--amber-rgb),.09)}",
      "#notarizeVault .nv-unverified{color:#e08b7c;border-color:rgba(224,139,124,.38)}",
      "#notarizeVault #nvReader{min-height:94px;color:var(--ink)}",
      "#notarizeVault .nv-reader-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--line);padding-bottom:10px;margin-bottom:12px}",
      "#notarizeVault .nv-reader-title{margin:0;color:var(--ink-strong);font:600 20px/1.15 var(--sans,system-ui,sans-serif);letter-spacing:-.015em}",
      "#notarizeVault .nv-reader-meta{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin-top:7px}",
      "#notarizeVault .nv-reader-stamp{color:var(--muted);font:500 10px/1.35 var(--mono,monospace);text-align:right}",
      "#notarizeVault .nv-reader-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 12px}",
      "#notarizeVault .nv-reader-actions .nv-btn{padding:7px 12px;font-size:11.5px}",
      "#notarizeVault .nv-reader-actions .nv-copied{border-color:rgba(var(--amber-rgb),.6);background:rgba(var(--amber-rgb),.16);color:var(--amber)}",
      "#notarizeVault .nv-reader-actions .nv-copy-failed{border-color:rgba(var(--bad-rgb,217,138,138),.45);color:var(--bad,#d98a8a)}",
      "#notarizeVault .nv-banner{display:flex;align-items:center;gap:6px;flex-wrap:wrap;border:1px solid rgba(var(--amber-rgb),.24);border-left:2px solid var(--amber);border-radius:8px;background:rgba(var(--amber-rgb),.055);padding:8px 10px;margin:0 0 11px;color:var(--muted);font-size:12px}",
      "#notarizeVault .nv-banner-label{color:var(--ink-strong);font-weight:600}",
      "#notarizeVault .nv-markdown{color:var(--ink);max-width:78ch}",
      "#notarizeVault .nv-md-h{margin:16px 0 6px;color:var(--ink-strong);font-weight:600;line-height:1.25}",
      "#notarizeVault h3.nv-md-h{font-size:16px}",
      "#notarizeVault h4.nv-md-h{font-size:14px}",
      "#notarizeVault h5.nv-md-h,#notarizeVault h6.nv-md-h{font-size:12.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.09em}",
      "#notarizeVault .nv-p{margin:7px 0;color:var(--ink)}",
      "#notarizeVault .nv-list{margin:7px 0 7px 18px;padding:0;color:var(--ink)}",
      "#notarizeVault .nv-list li{margin:3px 0}",
      "#notarizeVault .nv-quote{margin:9px 0;padding:7px 11px;border-left:2px solid var(--line);color:var(--muted);background:rgba(var(--ink-rgb,245,235,220),.02);border-radius:0 7px 7px 0}",
      "#notarizeVault .nv-callout{margin:11px 0;border:1px solid rgba(var(--amber-rgb),.24);border-left:3px solid var(--amber);border-radius:4px 10px 10px 4px;background:linear-gradient(90deg,rgba(var(--amber-rgb),.075),rgba(var(--amber-rgb),.025));padding:10px 12px}",
      "#notarizeVault .nv-callout[data-callout='abstract']{border-left-color:var(--amber)}",
      "#notarizeVault .nv-callout[data-callout='note']{border-left-color:rgba(var(--amber-rgb),.7)}",
      "#notarizeVault .nv-callout[data-callout='warning']{border-left-color:#d08a76}",
      "#notarizeVault .nv-callout-title{margin:0 0 4px;color:var(--ink-strong);font-weight:600;font-size:12.5px;letter-spacing:.02em}",
      "#notarizeVault .nv-callout-body .nv-p{margin:4px 0;color:var(--ink)}",
      "#notarizeVault .nv-code{margin:10px 0;padding:10px 12px;overflow:auto;border:1px solid var(--line);border-radius:9px;background:var(--surface-1);color:var(--ink-strong);font:12px/1.55 var(--mono,monospace)}",
      "#notarizeVault .nv-link-groups{display:flex;flex-direction:column;gap:8px;margin-top:15px;border-top:1px solid var(--line);padding-top:11px}",
      "#notarizeVault .nv-link-group{display:flex;align-items:flex-start;gap:9px;flex-wrap:wrap}",
      "#notarizeVault .nv-link-label{flex:0 0 86px;color:var(--muted);font:600 9.5px/1.7 var(--mono,monospace);letter-spacing:.13em;text-transform:uppercase}",
      "#notarizeVault .nv-link-box{display:flex;align-items:center;gap:5px;flex-wrap:wrap;min-width:0}",
      "#notarizeVault .nv-wikilink{appearance:none;border:1px solid rgba(var(--amber-rgb),.26);border-radius:6px;background:rgba(var(--amber-rgb),.055);color:var(--amber);padding:2px 6px;font:500 11px/1.4 var(--sans,system-ui,sans-serif);cursor:pointer;text-decoration:none;transition:background .16s ease,border-color .16s ease,color .16s ease}",
      "#notarizeVault .nv-wikilink:hover,#notarizeVault .nv-wikilink:focus-visible{background:rgba(var(--amber-rgb),.16);border-color:rgba(var(--amber-rgb),.6);color:var(--ink-strong);outline:none}",
      "#notarizeVault .nv-inline-code{padding:1px 4px;border:1px solid var(--line);border-radius:5px;background:rgba(var(--ink-rgb,245,235,220),.05);color:var(--ink-strong);font:11.5px/1.4 var(--mono,monospace)}",
      "#notarizeVault .nv-md-link{color:var(--amber);text-decoration:underline;text-underline-offset:2px}",
      "#notarizeVault .nv-md-link:hover,#notarizeVault .nv-md-link:focus-visible{color:var(--ink-strong);outline:none}",
      "#notarizeVault .nv-md-img{display:block;max-width:100%;height:auto;margin:6px 0;border:1px solid var(--line);border-radius:8px}",
      "#notarizeVault .nv-hr{border:0;border-top:1px solid var(--line);margin:14px 0}",
      "#notarizeVault .nv-task-check{appearance:none;-webkit-appearance:none;position:relative;width:13px;height:13px;margin:0 6px 0 0;border:1px solid rgba(var(--amber-rgb),.5);border-radius:3px;background:var(--surface-1);vertical-align:-2px}",
      "#notarizeVault .nv-task-check:checked::after{content:'';position:absolute;left:3px;top:0;width:3px;height:7px;border:solid var(--amber);border-width:0 1.5px 1.5px 0;transform:rotate(42deg)}",
      "#notarizeVault .nv-table-wrap{margin:12px 0;overflow-x:auto;border:1px solid var(--line);border-radius:9px;background:var(--surface-1)}",
      "#notarizeVault table.nv-table{width:100%;border-collapse:collapse;font-size:12.5px;line-height:1.45}",
      "#notarizeVault table.nv-table th,#notarizeVault table.nv-table td{padding:7px 9px;border-right:1px solid var(--line);border-bottom:1px solid var(--line);vertical-align:top}",
      "#notarizeVault table.nv-table th:last-child,#notarizeVault table.nv-table td:last-child{border-right:0}",
      "#notarizeVault table.nv-table tbody tr:last-child td{border-bottom:0}",
      "#notarizeVault table.nv-table th{background:rgba(var(--amber-rgb),.07);color:var(--ink-strong);font-weight:600;text-align:left;white-space:nowrap}",
      "#notarizeVault table.nv-table tbody tr:nth-child(even){background:rgba(var(--ink-rgb,245,235,220),.02)}",
      "#notarizeVault .nv-schematic{display:flex;flex-direction:column;gap:8px;margin:14px 0;padding:10px;border:1px solid var(--line);border-radius:11px;background:radial-gradient(circle at 30% 0%,rgba(var(--amber-rgb),.06),transparent 60%),var(--surface-1)}",
      "#notarizeVault .nv-schematic svg{display:block;width:100%;height:auto;max-width:100%;overflow:visible}",
      "#notarizeVault .nv-schematic-cap{color:var(--muted);font:500 10.5px/1.4 var(--mono,monospace);letter-spacing:.04em;text-align:center}",
      "#notarizeVault .nv-empty{margin:8px 0;color:var(--muted);font-size:12px}",
      "#notarizeVault .nv-reader-empty{display:flex;align-items:center;justify-content:center;min-height:90px;border:1px dashed var(--line);border-radius:9px;color:var(--muted)}",
      "#notarizeVault .nv-form{display:none;grid-template-columns:1fr 1fr;gap:9px;margin:2px 0 14px;padding:12px;border:1px solid var(--line);border-radius:11px;background:var(--surface-1)}",
      "#notarizeVault .nv-form.nv-open{display:grid}",
      "#notarizeVault .nv-field{display:flex;flex-direction:column;gap:4px;min-width:0}",
      "#notarizeVault .nv-field.nv-wide{grid-column:1/-1}",
      "#notarizeVault .nv-field label{color:var(--muted);font:600 9.5px/1 var(--mono,monospace);letter-spacing:.12em;text-transform:uppercase}",
      "#notarizeVault .nv-field input,#notarizeVault .nv-field textarea{width:100%;border:1px solid var(--line);border-radius:7px;background:var(--surface-2);color:var(--ink-strong);padding:7px 8px;font:12px/1.45 var(--sans,system-ui,sans-serif)}",
      "#notarizeVault .nv-field textarea{min-height:74px;resize:vertical;font-family:var(--mono,monospace)}",
      "#notarizeVault .nv-field input:focus,#notarizeVault .nv-field textarea:focus{outline:none;border-color:rgba(var(--amber-rgb),.58)}",
      "#notarizeVault .nv-form-actions{grid-column:1/-1;display:flex;justify-content:flex-end;gap:7px}",
      "@media (max-width:760px){#notarizeVault .nv-grid{grid-template-columns:1fr}#notarizeVault .nv-graph-panel,#notarizeVault .nv-docs-panel,#notarizeVault .nv-reader-panel{grid-column:1}#notarizeVault .nv-form{grid-template-columns:1fr}}"
    ].join("\n");
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
  }

  function normalizeLinks(value) {
    var out = [];
    function add(raw) {
      if (raw == null) return;
      if (Array.isArray(raw)) { raw.forEach(add); return; }
      if (typeof raw === "object") {
        var linkTarget = raw.target || raw.id || raw.href || raw.link || "";
        if (linkTarget) {
          out.push({
            target: String(linkTarget).trim(),
            label: String(raw.label || raw.title || linkTarget).trim()
          });
        }
        return;
      }
      var s = String(raw).trim();
      if (!s) return;
      var re = /\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g;
      var m, found = false;
      while ((m = re.exec(s))) {
        found = true;
        out.push({ target: m[1].trim(), label: (m[2] || m[1]).trim() });
      }
      if (!found) out.push({ target: s, label: s });
    }
    add(value);
    return out;
  }

  function linkCount(doc) {
    if (!doc) return 0;
    var total = 0;
    ["supersedes", "superseded_by", "backlinks", "outgoing_links"].forEach(function (k) {
      total += normalizeLinks(doc[k]).length;
    });
    return total;
  }

  function headingList(vault) {
    var rows = asArray(vault && vault.headings);
    var seen = {};
    return rows.filter(function (row) {
      var slug = slugOf(row);
      if (!slug || slug === "all" || seen[slug]) return false;
      seen[slug] = 1;
      return true;
    });
  }

  function documentsFromVault(vault) {
    var rows = asArray(vault && vault.documents);
    if (!rows.length) rows = asArray(vault && vault.nodes);
    var seen = {};
    return rows.filter(function (row) {
      var id = idOf(row);
      if (!id || seen[id]) return false;
      seen[id] = 1;
      return true;
    });
  }

  function nodesFromVault(vault) {
    var rows = asArray(vault && vault.nodes);
    if (!rows.length) rows = documentsFromVault(vault);
    var seen = {};
    return rows.filter(function (row) {
      var id = idOf(row);
      if (!id || seen[id]) return false;
      seen[id] = 1;
      return true;
    });
  }

  function isHr(line) {
    return /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line);
  }

  function isBlockStart(line) {
    return /^\s*(```|#{1,6}\s|>\s*\[!|>|[-\u2022*+]\s+|\d+[.)]\s+)/.test(line) ||
      /^\s*\|/.test(line) || isHr(line);
  }

  function safeUrl(raw) {
    var url = String(raw == null ? "" : raw).trim();
    if (!url) return "";
    if (/^(?:javascript|vbscript|data|file)\s*:/i.test(url)) return "";
    return url;
  }

  function appendWikilink(parent, target, label) {
    var t = String(target || "").trim();
    if (!t) return null;
    var b = el("button", "nv-wikilink", label || t);
    b.type = "button";
    b.setAttribute("data-wikilink", t);
    b.title = "Open " + t;
    b.addEventListener("click", function (ev) {
      if (ev && ev.preventDefault) ev.preventDefault();
      loadDoc(t);
    });
    parent.appendChild(b);
    return b;
  }

  function appendImage(parent, alt, src) {
    var url = safeUrl(src);
    if (!url) {
      if (alt) parent.appendChild(document.createTextNode(alt));
      return;
    }
    var img = el("img", "nv-md-img");
    img.setAttribute("alt", alt || "");
    img.setAttribute("src", url);
    img.setAttribute("loading", "lazy");
    parent.appendChild(img);
  }

  function appendLink(parent, label, href) {
    var url = safeUrl(href);
    if (!url) {
      parent.appendChild(document.createTextNode(label || ""));
      return;
    }
    var a = el("a", "nv-md-link", label || url);
    a.setAttribute("href", url);
    a.setAttribute("target", "_blank");
    a.setAttribute("rel", "noopener noreferrer");
    parent.appendChild(a);
  }

  function appendInline(parent, text) {
    var source = text == null ? "" : String(text);
    var re = /\[\[([^\]|]+)(?:\|([^\]]+))?\]\]|!\[([^\]]*)\]\(([^)\s]+)\)|\[([^\]]+)\]\(([^)\s]+)\)|`([^`]+)`|\*\*([^*]+)\*\*|\*([^*]+)\*|~~([^~]+)~~/g;
    var last = 0, m;
    while ((m = re.exec(source))) {
      if (m.index > last) parent.appendChild(document.createTextNode(source.slice(last, m.index)));
      if (m[1] != null) {
        appendWikilink(parent, m[1].trim(), (m[2] || m[1]).trim());
      } else if (m[3] != null) {
        appendImage(parent, m[3], m[4]);
      } else if (m[5] != null) {
        appendLink(parent, m[5], m[6]);
      } else if (m[7] != null) {
        parent.appendChild(el("code", "nv-inline-code", m[7]));
      } else if (m[8] != null) {
        var strong = el("strong");
        appendInline(strong, m[8]);
        parent.appendChild(strong);
      } else if (m[9] != null) {
        var em = el("em");
        appendInline(em, m[9]);
        parent.appendChild(em);
      } else if (m[10] != null) {
        var del = el("del");
        appendInline(del, m[10]);
        parent.appendChild(del);
      }
      last = re.lastIndex;
    }
    if (last < source.length) parent.appendChild(document.createTextNode(source.slice(last)));
  }

  function splitTableRow(line) {
    var text = String(line == null ? "" : line).trim();
    if (text.charAt(0) === "|") text = text.slice(1);
    if (text.charAt(text.length - 1) === "|") text = text.slice(0, -1);
    var cells = [], buf = "", wikiDepth = 0, inCode = false;
    for (var k = 0; k < text.length; k++) {
      var ch = text.charAt(k);
      var next = text.charAt(k + 1);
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
    if (!cells.length) return false;
    return cells.every(function (cell) { return /^:?-{3,}:?$/.test(cell); });
  }

  function alignOf(cell) {
    var s = String(cell || "").trim();
    var left = s.charAt(0) === ":";
    var right = s.charAt(s.length - 1) === ":";
    if (left && right) return "center";
    if (right) return "right";
    return "left";
  }

  function buildTable(headers, aligns, rows) {
    var wrap = el("div", "nv-table-wrap");
    var table = el("table", "nv-table");
    var cols = headers.length;
    rows.forEach(function (row) { if (row.length > cols) cols = row.length; });
    var thead = el("thead");
    var headRow = el("tr");
    for (var c = 0; c < cols; c++) {
      var th = el("th");
      th.style.textAlign = aligns[c] || "left";
      appendInline(th, headers[c] != null ? headers[c] : "");
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);
    var tbody = el("tbody");
    rows.forEach(function (row) {
      var tr = el("tr");
      for (var k = 0; k < cols; k++) {
        var td = el("td");
        td.style.textAlign = aligns[k] || "left";
        appendInline(td, row[k] != null ? row[k] : "");
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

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
      var row = rest.slice(k, k + cols);
      while (row.length < cols) row.push("");
      rows.push(row);
    }
    while (headers.length < cols) headers.push("");
    return { headers: headers, aligns: delimCells.map(alignOf), rows: rows };
  }

  function stripUnsafeAttributes(node) {
    if (!node || !node.attributes) return;
    var attrs = [];
    for (var i = 0; i < node.attributes.length; i++) attrs.push(node.attributes[i]);
    attrs.forEach(function (attr) {
      var name = String(attr.name || "");
      var lower = name.toLowerCase();
      var value = String(attr.value || "");
      var unsafe = lower.indexOf("on") === 0 || /javascript\s*:/i.test(value);
      if (!unsafe && /(?:^|:)(?:href|src)$/.test(lower)) {
        unsafe = /^\s*(?:javascript|vbscript|data|file)\s*:/i.test(value);
      }
      if (!unsafe && lower === "style") unsafe = /vbscript\s*:/i.test(value);
      if (unsafe) node.removeAttribute(name);
    });
  }

  function sanitizeSvg(root) {
    var all = root.querySelectorAll("*");
    for (var i = all.length - 1; i >= 0; i--) {
      var node = all[i];
      var tag = String(node.localName || node.nodeName || "").toLowerCase();
      if (tag === "script" || tag === "foreignobject" || tag === "iframe" || tag === "object" || tag === "embed") {
        if (node.parentNode) node.parentNode.removeChild(node);
      } else {
        stripUnsafeAttributes(node);
      }
    }
    stripUnsafeAttributes(root);
    return root;
  }

  function parseSvg(text) {
    if (typeof DOMParser === "undefined") return null;
    var doc;
    try {
      doc = new DOMParser().parseFromString(String(text == null ? "" : text).trim(), "image/svg+xml");
    } catch (err) {
      return null;
    }
    if (!doc || !doc.documentElement) return null;
    if (String(doc.documentElement.nodeName).toLowerCase() === "parsererror") return null;
    if (doc.getElementsByTagName("parsererror").length) return null;
    var imported;
    try {
      imported = document.importNode(doc.documentElement, true);
    } catch (err2) {
      return null;
    }
    return sanitizeSvg(imported);
  }

  function renderSchematic(text, caption, parent) {
    var svg = parseSvg(text);
    if (!svg) return false;
    var figure = el("figure", "nv-schematic");
    figure.appendChild(svg);
    if (caption) figure.appendChild(el("figcaption", "nv-schematic-cap", caption));
    parent.appendChild(figure);
    return true;
  }

  function renderSimpleLines(lines, parent) {
    (lines || []).forEach(function (line) {
      if (!line || !line.trim()) return;
      var p = el("p", "nv-p");
      appendInline(p, line.replace(/^\s+|\s+$/g, ""));
      parent.appendChild(p);
    });
  }

  function renderMarkdown(markdown, parent) {
    var lines = String(markdown == null ? "" : markdown).replace(/\r\n?/g, "\n").split("\n");
    var i = 0;
    while (i < lines.length) {
      var line = lines[i];
      if (/^\s*$/.test(line)) { i++; continue; }

      var fence = line.match(/^\s*```\s*(.*)$/);
      if (fence) {
        var info = fence[1].trim();
        var fenceTag = "", caption = "";
        if (info) {
          var infoParts = info.split(/\s+/);
          fenceTag = infoParts.shift().toLowerCase();
          caption = infoParts.join(" ").trim();
        }
        var code = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) { code.push(lines[i]); i++; }
        if (i < lines.length) i++;
        var blockText = code.join("\n");
        var trimmed = blockText.trim();
        var schematic = fenceTag === "svg" || fenceTag === "schematic" || fenceTag === "diagram" ||
          (/^<svg[\s>]/i.test(trimmed) && /<\/svg>$/i.test(trimmed));
        if (schematic && renderSchematic(blockText, caption, parent)) continue;
        var pre = el("pre", "nv-code");
        pre.appendChild(el("code", null, blockText));
        parent.appendChild(pre);
        continue;
      }

      if (isHr(line)) {
        parent.appendChild(el("hr", "nv-hr"));
        i++;
        continue;
      }

      var heading = line.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        var level = Math.min(heading[1].length + 2, 6);
        var h = el("h" + level, "nv-md-h");
        appendInline(h, heading[2]);
        parent.appendChild(h);
        i++;
        continue;
      }

      if (line.indexOf("|") !== -1 && i + 1 < lines.length && isDelimiterRow(lines[i + 1])) {
        var headers = splitTableRow(line);
        var aligns = splitTableRow(lines[i + 1]).map(alignOf);
        i += 2;
        var rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].indexOf("|") !== -1) {
          if (isDelimiterRow(lines[i])) break;
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        parent.appendChild(buildTable(headers, aligns, rows));
        continue;
      }

      if (/\|\s*:?-{3,}:?\s*\|/.test(line)) {
        var collapsed = parseCollapsedTable(line);
        if (collapsed) {
          parent.appendChild(buildTable(collapsed.headers, collapsed.aligns, collapsed.rows));
          i++;
          continue;
        }
      }

      var callout = line.match(/^\s*>\s*\[!([^\]]+)\]\s*(.*)$/);
      if (callout) {
        var kind = callout[1].trim().toLowerCase();
        var title = callout[2].trim();
        var bodyLines = [];
        i++;
        while (i < lines.length && /^\s*>/.test(lines[i])) {
          var quoted = lines[i].replace(/^\s*>\s?/, "");
          if (/^\s*\[!/.test(quoted)) break;
          bodyLines.push(quoted);
          i++;
        }
        var box = el("div", "nv-callout");
        box.setAttribute("data-callout", kind.replace(/[^a-z0-9_-]/g, ""));
        if (title) {
          var titleEl = el("div", "nv-callout-title");
          appendInline(titleEl, title);
          box.appendChild(titleEl);
        }
        if (bodyLines.length) {
          var bodyBox = el("div", "nv-callout-body");
          renderSimpleLines(bodyLines, bodyBox);
          box.appendChild(bodyBox);
        }
        parent.appendChild(box);
        continue;
      }

      if (/^\s*>/.test(line)) {
        var quoteLines = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) {
          quoteLines.push(lines[i].replace(/^\s*>\s?/, ""));
          i++;
        }
        var quote = el("blockquote", "nv-quote");
        renderSimpleLines(quoteLines, quote);
        parent.appendChild(quote);
        continue;
      }

      if (/^\s*[-*\u2022+]\s+/.test(line)) {
        var ul = el("ul", "nv-list");
        while (i < lines.length && /^\s*[-*\u2022+]\s+/.test(lines[i])) {
          var li = el("li");
          var item = lines[i].replace(/^\s*[-*\u2022+]\s+/, "");
          var task = item.match(/^\[([ xX])\]\s*(.*)$/);
          if (task) {
            li.className = "nv-task";
            var check = el("input", "nv-task-check");
            check.type = "checkbox";
            check.disabled = true;
            check.checked = task[1].toLowerCase() === "x";
            li.appendChild(check);
            appendInline(li, task[2]);
          } else {
            appendInline(li, item);
          }
          ul.appendChild(li);
          i++;
        }
        parent.appendChild(ul);
        continue;
      }

      if (/^\s*\d+[.)]\s+/.test(line)) {
        var ol = el("ol", "nv-list");
        while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
          var oli = el("li");
          appendInline(oli, lines[i].replace(/^\s*\d+[.)]\s+/, ""));
          ol.appendChild(oli);
          i++;
        }
        parent.appendChild(ol);
        continue;
      }

      var para = [];
      while (i < lines.length && lines[i].trim() && !isBlockStart(lines[i])) {
        para.push(lines[i].trim());
        i++;
      }
      if (!para.length) { para.push(line.trim()); i++; }
      var p = el("p", "nv-p");
      appendInline(p, para.join(" "));
      parent.appendChild(p);
    }
  }

  var state = {
    heading: "all",
    vault: {},
    docs: [],
    nodes: [],
    nodeIndex: {},
    selectedId: "",
    wrap: null,
    headingsEl: null,
    statusEl: null,
    graphSvg: null,
    docList: null,
    docCount: null,
    graphCount: null,
    reader: null,
    form: null,
    docToken: 0,
    vaultToken: 0
  };

  function fetchJSON(url, options) {
    return fetch(url, options).then(function (res) {
      if (!res.ok) throw new Error("HTTP " + res.status);
      return res.json();
    });
  }

  function setStatus(text) {
    if (state.statusEl) state.statusEl.textContent = text || "";
  }

  function setSelected(id) {
    state.selectedId = id || "";
    if (!state.docList) return;
    var cards = state.docList.querySelectorAll("[data-doc-id]");
    for (var i = 0; i < cards.length; i++) {
      cards[i].classList.toggle("nv-active", cards[i].getAttribute("data-doc-id") === state.selectedId);
    }
    if (state.graphSvg) {
      var nodes = state.graphSvg.querySelectorAll(".nv-node[data-node-id]");
      for (var j = 0; j < nodes.length; j++) {
        nodes[j].classList.toggle("nv-node-active", nodes[j].getAttribute("data-node-id") === state.selectedId);
      }
    }
  }

  function renderEmptyReader() {
    if (!state.reader) return;
    clear(state.reader);
    var box = el("div", "nv-reader-empty");
    box.appendChild(el("p", "nv-empty", "Select a document to read."));
    state.reader.appendChild(box);
  }

  function renderHeadings() {
    if (!state.headingsEl) return;
    clear(state.headingsEl);
    state.headingsEl.appendChild(headingButton("all", "All corridors", state.heading === "all", false));
    headingList(state.vault).forEach(function (heading) {
      var slug = slugOf(heading);
      state.headingsEl.appendChild(headingButton(
        slug,
        slug,
        state.heading === slug,
        !!(heading && heading.active)
      ));
    });
  }

  function headingButton(slug, label, active, compass) {
    var b = el("button", "nv-pill", label || slug);
    b.type = "button";
    b.setAttribute("data-heading", slug);
    b.setAttribute("aria-pressed", active ? "true" : "false");
    if (compass) b.classList.add("nv-compass");
    b.title = "Read the " + slug + " corridor";
    b.addEventListener("click", function () {
      if (state.heading === slug) return;
      refreshVault(slug, true);
    });
    return b;
  }

  function renderGraph() {
    if (!state.graphSvg) return;
    clear(state.graphSvg);
    var nodes = state.nodes.slice();
    if (!nodes.length) {
      var quiet = svgEl("text", {
        x: "50%", y: "50%", "text-anchor": "middle",
        fill: "var(--muted)", "font-size": "11", "font-family": "var(--mono, monospace)"
      });
      quiet.textContent = "No constellation yet";
      state.graphSvg.appendChild(quiet);
      return;
    }

    var width = 720, height = 286;
    var cx = width / 2, cy = height / 2 - 6;
    var radiusX = nodes.length === 1 ? 0 : Math.min(260, 92 + nodes.length * 22);
    var radiusY = nodes.length === 1 ? 0 : Math.min(98, 52 + nodes.length * 9);
    var positions = {};

    nodes.forEach(function (node, index) {
      var id = idOf(node);
      if (!id) return;
      var angle = -Math.PI / 2 + (2 * Math.PI * index / nodes.length);
      positions[id] = {
        x: cx + Math.cos(angle) * radiusX,
        y: cy + Math.sin(angle) * radiusY
      };
    });

    asArray(state.vault && state.vault.edges).forEach(function (edge) {
      if (!edge || typeof edge !== "object") return;
      var source = idOf(edge.source || edge.from || edge.src);
      var target = idOf(edge.target || edge.to || edge.dst);
      if (!positions[source] || !positions[target]) return;
      var line = svgEl("line", {
        x1: positions[source].x, y1: positions[source].y,
        x2: positions[target].x, y2: positions[target].y
      });
      line.setAttribute("class", "nv-edge");
      line.setAttribute("data-source", source);
      line.setAttribute("data-target", target);
      if (edge.kind) line.setAttribute("data-kind", String(edge.kind));
      state.graphSvg.appendChild(line);
    });

    nodes.forEach(function (node) {
      var id = idOf(node);
      if (!id || !positions[id]) return;
      var x = positions[id].x, y = positions[id].y;
      var status = node && node.status ? String(node.status) : "";
      var title = (node && node.title) || prettyId(id);
      var g = svgEl("g", { "class": "nv-node" });
      g.setAttribute("data-node-id", id);
      if (status) g.setAttribute("data-status", status);
      g.setAttribute("tabindex", "0");
      g.setAttribute("role", "button");
      g.setAttribute("aria-label", "Open " + title);

      g.appendChild(svgEl("circle", { cx: x, cy: y, r: "21", "class": "nv-node-halo" }));
      g.appendChild(svgEl("circle", { cx: x, cy: y, r: "14", "class": "nv-node-dot" }));
      var label = svgEl("text", { x: x, y: y + 29, "class": "nv-node-label" });
      label.textContent = title.length > 20 ? title.slice(0, 19) + "\u2026" : title;
      g.appendChild(label);

      g.addEventListener("click", function () { loadDoc(id); });
      g.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " " || ev.keyCode === 13 || ev.keyCode === 32) {
          if (ev.preventDefault) ev.preventDefault();
          loadDoc(id);
        }
      });
      state.graphSvg.appendChild(g);
    });
  }

  function renderDocList() {
    if (!state.docList) return;
    clear(state.docList);
    var docs = state.docs.slice();
    if (state.docCount) state.docCount.textContent = String(docs.length);
    if (!docs.length) {
      state.docList.appendChild(el("p", "nv-empty", "No notarized documents in this corridor."));
      return;
    }
    docs.forEach(function (doc) {
      var id = idOf(doc);
      if (!id) return;
      var status = (doc && doc.status) || "unknown";
      var card = el("button", "nv-doc-card");
      card.type = "button";
      card.setAttribute("data-doc-id", id);
      if (id === state.selectedId) card.classList.add("nv-active");

      var top = el("span", "nv-doc-top");
      top.appendChild(el("span", "nv-doc-title", doc.title || prettyId(id)));
      var badge = el("span", "nv-badge", status);
      badge.setAttribute("data-status", status);
      top.appendChild(badge);
      card.appendChild(top);

      var meta = el("span", "nv-doc-meta");
      if (doc.kind) meta.appendChild(el("span", "nv-chip", doc.kind));
      var heading = doc.heading || String(id).split("/")[0];
      if (heading) meta.appendChild(el("span", "nv-chip", heading));
      if (doc.verified) meta.appendChild(el("span", "nv-chip nv-verified", "\u2713 Verified"));
      var links = linkCount(doc);
      if (links) meta.appendChild(el("span", "nv-chip", links + " links"));
      card.appendChild(meta);

      card.addEventListener("click", function () { loadDoc(id); });
      state.docList.appendChild(card);
    });
  }

  function updateStats() {
    var stats = (state.vault && state.vault.stats) || {};
    if (state.graphCount) {
      state.graphCount.textContent = String(state.nodes.length);
    }
    if (state.docCount) state.docCount.textContent = String(state.docs.length);
    var parts = [];
    if (stats.total_docs != null) parts.push(stats.total_docs + " documents");
    else parts.push(state.docs.length + " documents");
    if (stats.total_edges != null) parts.push(stats.total_edges + " edges");
    else parts.push(asArray(state.vault && state.vault.edges).length + " edges");
    if (stats.cross_corridor_edges) parts.push(stats.cross_corridor_edges + " bridges");
    if (stats.superseded_count) parts.push(stats.superseded_count + " superseded");
    return parts.join(" \u00b7 ");
  }

  function applyVault(vault, heading) {
    state.vault = vault && typeof vault === "object" ? vault : {};
    if (heading) state.heading = heading;
    state.docs = documentsFromVault(state.vault);
    state.nodes = nodesFromVault(state.vault);
    state.nodeIndex = {};
    state.nodes.forEach(function (node) {
      var id = idOf(node);
      if (id) state.nodeIndex[id] = node;
    });
    renderHeadings();
    renderGraph();
    renderDocList();
    return updateStats();
  }

  function refreshVault(heading, autoOpen) {
    var requested = heading || "all";
    state.heading = requested;
    var token = ++state.vaultToken;
    setStatus("Reading the vault\u2026");
    return fetchJSON("/api/notarize/vault?heading=" + encodeURIComponent(requested), {
      headers: { Accept: "application/json" }
    }).then(function (vault) {
      if (token !== state.vaultToken) return;
      var stats = applyVault(vault, requested);
      if (!state.docs.length && !state.nodes.length) {
        setStatus("The vault is quiet. Nothing has been notarized yet.");
        renderEmptyReader();
      } else {
        setStatus(stats);
        if (autoOpen && state.docs.length) loadDoc(idOf(state.docs[0]));
      }
    }).catch(function (err) {
      if (token !== state.vaultToken) return;
      applyVault({}, requested);
      renderEmptyReader();
      setStatus("The vault did not answer: " + (err && err.message ? err.message : "unknown error"));
    });
  }

  function stripNotarizationHeader(markdown) {
    var text = String(markdown == null ? "" : markdown).replace(/\r\n?/g, "\n");
    if (text.charAt(0) === "\uFEFF") text = text.slice(1);
    var frontmatter = text.match(/^---[ \t]*\n[\s\S]*?\n---[ \t]*(?:\n|$)/);
    if (frontmatter) text = text.slice(frontmatter[0].length);
    var lines = text.split("\n");
    var i = 0;
    while (i < lines.length && !lines[i].trim()) i++;
    if (!/^\s*>\s*\[!abstract\]\s*notarized\b/i.test(lines[i] || "")) return text;
    i++;
    while (i < lines.length && /^\s*>/.test(lines[i])) i++;
    while (i < lines.length && !lines[i].trim()) i++;
    return lines.slice(i).join("\n");
  }

  function legacyCopyText(value) {
    var area = document.createElement("textarea");
    area.value = value;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    var copied = false;
    try {
      area.select();
      copied = document.execCommand("copy");
    } catch (err) {
      copied = false;
    }
    document.body.removeChild(area);
    return copied;
  }

  function writeClipboardText(text) {
    var value = String(text == null ? "" : text);
    var clip = navigator.clipboard;
    if (clip && typeof clip.writeText === "function") {
      try {
        var attempt = clip.writeText(value);
        if (attempt && typeof attempt.then === "function") {
          return attempt.catch(function (err) {
            return legacyCopyText(value) ? null : Promise.reject(err);
          });
        }
        return Promise.resolve();
      } catch (err) {
        return legacyCopyText(value) ? Promise.resolve() : Promise.reject(err);
      }
    }
    if (legacyCopyText(value)) return Promise.resolve();
    return Promise.reject(new Error("clipboard unavailable"));
  }

  function flashButton(button, label, restore, cls) {
    if (!button) return;
    button.textContent = label;
    if (cls) button.classList.add(cls);
    window.clearTimeout(button.__nvFlash);
    button.__nvFlash = window.setTimeout(function () {
      button.textContent = restore;
      if (cls) button.classList.remove(cls);
    }, 2000);
  }

  function copyMarkdown(button, text) {
    var restore = button && button.getAttribute("data-nv-label") ? button.getAttribute("data-nv-label") : "Copy";
    writeClipboardText(text).then(function () {
      flashButton(button, "Copied", restore, "nv-copied");
    }).catch(function () {
      flashButton(button, "Copy failed", restore, "nv-copy-failed");
    });
  }

  function downloadFilename(data, id) {
    var raw = String((data && data.slug) || "").trim();
    if (!raw) raw = String((data && data.title) || "").trim();
    if (!raw) raw = String(id || "").split("/").pop() || "";
    var slug = raw.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
    return (slug || "notarized-document") + ".md";
  }

  function downloadMarkdown(text, filename) {
    var blob = new Blob([String(text == null ? "" : text)], { type: "text/markdown;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 0);
  }

  function renderReaderActions(markdown, data, id) {
    var actions = el("div", "nv-reader-actions");
    var clean = stripNotarizationHeader(markdown);
    var copyBtn = el("button", "nv-btn", "Copy");
    copyBtn.type = "button";
    copyBtn.id = "nvCopyBtn";
    copyBtn.setAttribute("data-nv-label", "Copy");
    copyBtn.title = "Copy this document without its notarization header";
    copyBtn.addEventListener("click", function () { copyMarkdown(copyBtn, clean); });
    actions.appendChild(copyBtn);
    var downloadBtn = el("button", "nv-btn", "Download .md");
    downloadBtn.type = "button";
    downloadBtn.id = "nvDownloadBtn";
    downloadBtn.title = "Download this document as clean Markdown";
    downloadBtn.addEventListener("click", function () {
      downloadMarkdown(clean, downloadFilename(data, id));
    });
    actions.appendChild(downloadBtn);
    return actions;
  }

  function renderReader(doc) {
    if (!state.reader) return;
    clear(state.reader);
    var data = doc && typeof doc === "object" ? doc : {};
    var id = idOf(data) || state.selectedId || "";
    var title = data.title || prettyId(id) || "Untitled document";
    var status = data.status || "unknown";
    var markdown = data.body_markdown != null ? data.body_markdown : (data.body || "");

    var head = el("div", "nv-reader-head");
    var titles = el("div", "nv-reader-titles");
    titles.appendChild(el("h2", "nv-reader-title", title));
    var meta = el("div", "nv-reader-meta");
    var statusBadge = el("span", "nv-badge", status);
    statusBadge.setAttribute("data-status", status);
    meta.appendChild(statusBadge);
    if (data.verified === true) {
      meta.appendChild(el("span", "nv-badge nv-verified", "\u2713 Seal Verified"));
    } else if (data.verified === false) {
      meta.appendChild(el("span", "nv-badge nv-unverified", "Seal mismatch"));
    }
    if (data.kind) meta.appendChild(el("span", "nv-chip", data.kind));
    if (data.heading) meta.appendChild(el("span", "nv-chip", data.heading));
    if (data.notarized_at) meta.appendChild(el("span", "nv-chip", String(data.notarized_at)));
    titles.appendChild(meta);
    head.appendChild(titles);

    if (data.sha256) {
      var stamp = el("div", "nv-reader-stamp");
      stamp.appendChild(el("div", null, "SHA-256"));
      stamp.appendChild(el("div", null, String(data.sha256).slice(0, 16) + "\u2026"));
      head.appendChild(stamp);
    }
    state.reader.appendChild(head);
    state.reader.appendChild(renderReaderActions(markdown, data, id));

    var supersession = normalizeLinks(data.superseded_by);
    if (supersession.length) {
      var banner = el("div", "nv-banner");
      banner.appendChild(el("span", "nv-banner-label", "Superseded by"));
      supersession.forEach(function (link) { appendWikilink(banner, link.target, link.label); });
      state.reader.appendChild(banner);
    }

    if (String(markdown).trim()) {
      var body = el("div", "nv-markdown");
      renderMarkdown(markdown, body);
      state.reader.appendChild(body);
    }

    var groups = [
      ["Supersedes", normalizeLinks(data.supersedes)],
      ["Superseded by", normalizeLinks(data.superseded_by)],
      ["Backlinks", normalizeLinks(data.backlinks)],
      ["Outgoing links", normalizeLinks(data.outgoing_links)]
    ];
    var withLinks = groups.filter(function (pair) { return pair[1].length > 0; });
    if (withLinks.length) {
      var linksBox = el("div", "nv-link-groups");
      withLinks.forEach(function (pair) {
        var row = el("div", "nv-link-group");
        row.appendChild(el("div", "nv-link-label", pair[0]));
        var box = el("div", "nv-link-box");
        pair[1].forEach(function (link) { appendWikilink(box, link.target, link.label); });
        row.appendChild(box);
        linksBox.appendChild(row);
      });
      state.reader.appendChild(linksBox);
    }
  }

  function loadDoc(id) {
    var docId = String(id || "").trim();
    if (!docId) return;
    var token = ++state.docToken;
    state.selectedId = docId;
    setSelected(docId);
    if (state.reader) {
      clear(state.reader);
      state.reader.appendChild(el("p", "nv-empty", "Reading " + docId + "\u2026"));
    }
    fetchJSON("/api/notarize/doc?id=" + encodeURIComponent(docId), {
      headers: { Accept: "application/json" }
    }).then(function (doc) {
      if (token !== state.docToken) return;
      renderReader(doc);
      setSelected(docId);
    }).catch(function (err) {
      if (token !== state.docToken) return;
      clear(state.reader);
      state.reader.appendChild(el("p", "nv-empty", "The document did not answer: " + (err && err.message ? err.message : "unknown error")));
    });
  }

  function regraphVault() {
    state.vaultToken += 1;
    setStatus("Re-graphing vault\u2026");
    fetchJSON("/api/notarize/regraph", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: "{}"
    }).then(function (vault) {
      if (vault && typeof vault === "object") applyVault(vault, state.heading);
      var stats = (vault && vault.stats) || {};
      var files = stats.regraphed_files != null ? stats.regraphed_files : stats.total_docs;
      setStatus("Re-graphed vault" + (files != null ? " \u00b7 " + files + " files" : "") + ".");
    }).catch(function (err) {
      setStatus("Re-graph failed: " + (err && err.message ? err.message : "unknown error"));
    });
  }

  function buildForm() {
    var form = el("form", "nv-form");
    form.id = "nvForm";
    var titleField = el("div", "nv-field");
    titleField.appendChild(el("label", null, "Title"));
    var titleInput = el("input");
    titleInput.id = "nvTitle";
    titleInput.name = "title";
    titleInput.autocomplete = "off";
    titleInput.placeholder = "A title worth sealing";
    titleField.appendChild(titleInput);
    form.appendChild(titleField);

    var headingField = el("div", "nv-field");
    headingField.appendChild(el("label", null, "Corridor"));
    var headingInput = el("input");
    headingInput.id = "nvHeading";
    headingInput.name = "heading";
    headingInput.autocomplete = "off";
    headingInput.placeholder = state.heading === "all" ? "corridor" : state.heading;
    headingField.appendChild(headingInput);
    form.appendChild(headingField);

    var kindField = el("div", "nv-field");
    kindField.appendChild(el("label", null, "Kind"));
    var kindInput = el("input");
    kindInput.id = "nvKind";
    kindInput.name = "kind";
    kindInput.autocomplete = "off";
    kindInput.placeholder = "note, spec, decision";
    kindField.appendChild(kindInput);
    form.appendChild(kindField);

    var bodyField = el("div", "nv-field nv-wide");
    bodyField.appendChild(el("label", null, "Markdown body"));
    var bodyInput = el("textarea");
    bodyInput.id = "nvBody";
    bodyInput.name = "body";
    bodyInput.placeholder = "> [!note] A sealed thought\n\nWrite it plainly. Link with [[corridor/slug|Title]].";
    bodyField.appendChild(bodyInput);
    form.appendChild(bodyField);

    var actions = el("div", "nv-form-actions");
    var cancel = el("button", "nv-btn", "Cancel");
    cancel.type = "button";
    cancel.addEventListener("click", function () { form.classList.remove("nv-open"); });
    actions.appendChild(cancel);
    var save = el("button", "nv-btn nv-btn-primary", "Seal it");
    save.type = "submit";
    actions.appendChild(save);
    form.appendChild(actions);

    form.addEventListener("submit", function (ev) {
      if (ev && ev.preventDefault) ev.preventDefault();
      var payload = {
        title: titleInput.value.trim(),
        heading: headingInput.value.trim(),
        kind: kindInput.value.trim(),
        body: bodyInput.value
      };
      if (!payload.title || !payload.body.trim()) {
        setStatus("A title and a body are required to notarize.");
        return;
      }
      setStatus("Notarizing\u2026");
      fetchJSON("/api/notarize", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload)
      }).then(function (answer) {
        var title = (answer && (answer.title || (answer.doc && answer.doc.title))) || payload.title;
        form.classList.remove("nv-open");
        bodyInput.value = "";
        titleInput.value = "";
        setStatus("Notarized \u201c" + title + "\u201d.");
        refreshVault(state.heading, false);
      }).catch(function (err) {
        setStatus("Notarize failed: " + (err && err.message ? err.message : "unknown error"));
      });
    });
    return form;
  }

  function mount(container, liveData) {
    injectStyle();
    var host = container || document.getElementById("mayaViewMission");
    if (!host) return null;

    state.docToken += 1;
    state.vaultToken += 1;
    var prior = host.querySelector("#notarizeVault");
    if (prior && prior.parentNode) prior.parentNode.removeChild(prior);
    var stale = document.getElementById("notarizeVault");
    if (stale && stale !== prior && stale.parentNode) stale.parentNode.removeChild(stale);

    state.wrap = el("section", "nv-wrap");
    state.wrap.id = "notarizeVault";
    state.wrap.setAttribute("aria-label", "Notarized Obsidian Vault");
    state.wrap.setAttribute("data-live", liveData ? "live" : "direct");

    var head = el("header", "nv-head");
    var titleBlock = el("div", "nv-title-block");
    titleBlock.appendChild(el("span", "nv-eyebrow", "Notarized vault"));
    titleBlock.appendChild(el("h3", "nv-heading-title", "Obsidian Constellation"));
    titleBlock.appendChild(el("p", "nv-sub", "Sealed markdown, its backlinks and bridges, drawn without a prompt."));
    head.appendChild(titleBlock);

    var actions = el("div", "nv-actions");
    var regraphBtn = el("button", "nv-btn", "Re-graph vault");
    regraphBtn.type = "button";
    regraphBtn.id = "nvRegraphBtn";
    regraphBtn.addEventListener("click", regraphVault);
    actions.appendChild(regraphBtn);
    var newBtn = el("button", "nv-btn nv-btn-primary", "+ Notarize");
    newBtn.type = "button";
    newBtn.id = "nvNewBtn";
    newBtn.addEventListener("click", function () {
      if (!state.form) return;
      state.form.classList.toggle("nv-open");
      var field = state.form.querySelector("#nvTitle");
      if (field && state.form.classList.contains("nv-open")) field.focus();
    });
    actions.appendChild(newBtn);
    head.appendChild(actions);
    state.wrap.appendChild(head);

    state.form = buildForm();
    state.wrap.appendChild(state.form);

    state.headingsEl = el("div", "nv-pills");
    state.headingsEl.id = "nvHeadings";
    state.headingsEl.setAttribute("role", "tablist");
    state.headingsEl.setAttribute("aria-label", "Corridor folder switcher");
    state.wrap.appendChild(state.headingsEl);

    state.statusEl = el("p", "nv-status");
    state.statusEl.id = "nvStatusNote";
    state.statusEl.setAttribute("role", "status");
    state.statusEl.setAttribute("aria-live", "polite");
    state.wrap.appendChild(state.statusEl);

    var grid = el("div", "nv-grid");

    var graphPanel = el("section", "nv-panel nv-graph-panel");
    var graphHead = el("div", "nv-panel-head");
    graphHead.appendChild(el("span", "nv-panel-label", "Constellation graph"));
    state.graphCount = el("span", "nv-panel-count", "0");
    graphHead.appendChild(state.graphCount);
    graphPanel.appendChild(graphHead);
    state.graphSvg = svgEl("svg", {
      id: "nvGraphSvg",
      "class": "nv-graph",
      viewBox: "0 0 720 286",
      role: "img",
      "aria-label": "Notarized document constellation"
    });
    graphPanel.appendChild(state.graphSvg);
    grid.appendChild(graphPanel);

    var docsPanel = el("section", "nv-panel nv-docs-panel");
    var docsHead = el("div", "nv-panel-head");
    docsHead.appendChild(el("span", "nv-panel-label", "Documents"));
    state.docCount = el("span", "nv-panel-count", "0");
    docsHead.appendChild(state.docCount);
    docsPanel.appendChild(docsHead);
    state.docList = el("div", "nv-doc-list");
    state.docList.id = "nvDocList";
    docsPanel.appendChild(state.docList);
    grid.appendChild(docsPanel);

    var readerPanel = el("section", "nv-panel nv-reader-panel");
    var readerHead = el("div", "nv-panel-head");
    readerHead.appendChild(el("span", "nv-panel-label", "Reader"));
    readerHead.appendChild(el("span", "nv-panel-count", "sealed markdown"));
    readerPanel.appendChild(readerHead);
    state.reader = el("div", "nv-reader");
    state.reader.id = "nvReader";
    state.reader.setAttribute("aria-live", "polite");
    readerPanel.appendChild(state.reader);
    grid.appendChild(readerPanel);

    state.wrap.appendChild(grid);
    host.appendChild(state.wrap);

    renderEmptyReader();
    refreshVault("all", true);
    return state.wrap;
  }

  window.AeNotarize = { mount: mount };
})();
