/* COPY A WHOLE MESSAGE — the ⋮ menu's "Copy message" and "Save as HTML".
   What you see is what you copy: the rendered words, code, tables, links,
   images (inlined as data: URLs, so the copy stands on its own) and whatever
   is open on screen, such as an expanded tool trail. Buttons, pills, menus and
   hidden parts are left out.
   The clipboard gets two flavours at once: text/html (pastes formatted, with
   images, into Word, Docs, mail) and text/plain carrying Markdown.
   It copies through a 'copy' event, which browsers allow on a plain-HTTP LAN
   address too, where navigator.clipboard does not exist. */
(function () {
  'use strict';
  var DROP = 'button,input,textarea,select,audio,video,script,style,.pills,.msg-menu,.chip-caret';
  var KEEP_ATTR = { href: 1, src: 1, alt: 1, title: 1, colspan: 1, rowspan: 1, start: 1 };

  function visible(el) {
    return !el.getClientRects || el.getClientRects().length > 0 || el.tagName === 'BR';
  }
  function imageData(img) {
    var src = img.getAttribute('src') || '';
    if (/^data:/i.test(src)) return src;
    try {
      if (!img.complete || !img.naturalWidth) throw 0;
      var c = document.createElement('canvas');
      c.width = img.naturalWidth; c.height = img.naturalHeight;
      c.getContext('2d').drawImage(img, 0, 0);
      return /\.jpe?g(\?|$)/i.test(src) ? c.toDataURL('image/jpeg', 0.92) : c.toDataURL('image/png');
    } catch (_) {
      return img.src; // not readable here: keep an absolute link
    }
  }
  // A clean copy of what is on screen: no handlers, classes or styles.
  function cleanClone(node) {
    if (node.nodeType === 3) return document.createTextNode(node.nodeValue);
    if (node.nodeType !== 1) return null;
    if (node.matches && node.matches(DROP)) return null;
    if (!visible(node)) return null;
    var tag = node.tagName.toLowerCase();
    if (tag === 'svg') return null;
    var out = document.createElement(tag === 'details' || tag === 'summary' ? 'div' : tag);
    for (var i = 0; i < node.attributes.length; i++) {
      var a = node.attributes[i];
      if (KEEP_ATTR[a.name] && !(a.name === 'href' && /^\s*javascript:/i.test(a.value))) out.setAttribute(a.name, a.value);
    }
    if (tag === 'a' && node.href) out.setAttribute('href', node.href);
    if (tag === 'img') { out.setAttribute('src', imageData(node)); return out; }
    for (var c = node.firstChild; c; c = c.nextSibling) {
      var k = cleanClone(c);
      if (k) out.appendChild(k);
    }
    // The turn strip's chip: its segments read as one line.
    if (node.classList && node.classList.contains('ts-chip')) {
      var segs = [].map.call(node.querySelectorAll('.ts-seg'), function (s) { return s.textContent; });
      out = document.createElement('p');
      var em = document.createElement('em'); em.textContent = segs.join(' \u00b7 ');
      out.appendChild(em);
    }
    return out;
  }

  // ── HTML → Markdown, enough for what md() renders plus images and tables ──
  function inline(n) {
    var s = '';
    for (var c = n.firstChild; c; c = c.nextSibling) s += mdNode(c, '');
    return s;
  }
  function fence(t) { var f = '```'; while (t.indexOf(f) >= 0) f += '`'; return f; }
  function mdNode(n, ind) {
    if (n.nodeType === 3) return n.nodeValue.replace(/\s+/g, ' ');
    if (n.nodeType !== 1) return '';
    var t = n.tagName.toLowerCase(), x;
    switch (t) {
      case 'br': return '  \n' + ind;
      case 'strong': case 'b': x = inline(n).trim(); return x ? '**' + x + '**' : '';
      case 'em': case 'i': x = inline(n).trim(); return x ? '*' + x + '*' : '';
      case 'del': case 's': x = inline(n).trim(); return x ? '~~' + x + '~~' : '';
      case 'code': x = n.textContent; var tick = x.indexOf('`') >= 0 ? '``' : '`'; return tick + x + tick;
      case 'a': x = inline(n).trim() || n.getAttribute('href'); return '[' + x + '](' + n.getAttribute('href') + ')';
      case 'img': return '![' + (n.getAttribute('alt') || 'image') + '](' + n.getAttribute('src') + ')';
      case 'pre': x = n.textContent.replace(/\n$/, ''); var f = fence(x);
        return '\n\n' + ind + f + '\n' + ind + x.split('\n').join('\n' + ind) + '\n' + ind + f + '\n\n';
      case 'h1': case 'h2': case 'h3': case 'h4': case 'h5': case 'h6':
        return '\n\n' + '######'.slice(0, +t[1]) + ' ' + inline(n).trim() + '\n\n';
      case 'hr': return '\n\n---\n\n';
      case 'blockquote':
        x = blocks(n).trim();
        return '\n\n' + x.split('\n').map(function (l) { return '> ' + l; }).join('\n') + '\n\n';
      case 'ul': case 'ol':
        var i = +(n.getAttribute('start') || 1), out = '\n\n';
        for (var c = n.firstChild; c; c = c.nextSibling) {
          if (c.nodeType !== 1 || c.tagName !== 'LI') continue;
          var mark = t === 'ol' ? (i++) + '. ' : '- ';
          var pad = ind + '          '.slice(0, mark.length);
          out += ind + mark + blocks(c, pad).trim().split('\n').join('\n' + pad).replace(/\n\s+\n/g, '\n\n') + '\n';
        }
        return out + '\n';
      case 'table':
        var rows = [].slice.call(n.querySelectorAll('tr'));
        if (!rows.length) return '';
        var cells = rows.map(function (r) {
          return [].map.call(r.children, function (td) { return inline(td).trim().replace(/\|/g, '\\|').replace(/\n+/g, ' '); });
        });
        var w = Math.max.apply(null, cells.map(function (r) { return r.length; }));
        var line = function (r) { while (r.length < w) r.push(''); return '| ' + r.join(' | ') + ' |'; };
        var sep = '|' + new Array(w + 1).join(' --- |');
        return '\n\n' + [line(cells[0]), sep].concat(cells.slice(1).map(line)).join('\n') + '\n\n';
      case 'p': case 'div': case 'section': case 'header': case 'footer': case 'li':
        return '\n\n' + blocks(n, ind).trim() + '\n\n';
      default: return inline(n);
    }
  }
  function blocks(n, ind) {
    var s = '';
    for (var c = n.firstChild; c; c = c.nextSibling) s += mdNode(c, ind || '');
    return s;
  }
  function toMarkdown(el) {
    return blocks(el).replace(/[ \t]+\n/g, function (m) { return /  \n$/.test(m) ? '  \n' : '\n'; })
      .replace(/\n{3,}/g, '\n\n').trim() + '\n';
  }

  function snapshot(body) {
    var box = document.createElement('div');
    for (var c = body.firstChild; c; c = c.nextSibling) {
      var k = cleanClone(c);
      if (k) box.appendChild(k);
    }
    return { html: box.innerHTML, markdown: toMarkdown(box) };
  }

  // Both flavours through one 'copy' event; true when the browser took it.
  function copy(body) {
    var snap = snapshot(body), done = false;
    function onCopy(e) {
      e.preventDefault();
      e.clipboardData.setData('text/html', snap.html);
      e.clipboardData.setData('text/plain', snap.markdown);
      done = true;
    }
    document.addEventListener('copy', onCopy, true);
    try { document.execCommand('copy'); } catch (_) {}
    document.removeEventListener('copy', onCopy, true);
    if (!done && window.ClipboardItem && navigator.clipboard && navigator.clipboard.write) {
      return navigator.clipboard.write([new ClipboardItem({
        'text/html': new Blob([snap.html], { type: 'text/html' }),
        'text/plain': new Blob([snap.markdown], { type: 'text/plain' })
      })]).then(function () { return true; }, function () { return false; });
    }
    return Promise.resolve(done);
  }

  // Plain text (a turn id) on any page, secure or not.
  function copyText(text) {
    var done = false;
    function onCopy(e) { e.preventDefault(); e.clipboardData.setData('text/plain', text); done = true; }
    document.addEventListener('copy', onCopy, true);
    try { document.execCommand('copy'); } catch (_) {}
    document.removeEventListener('copy', onCopy, true);
    if (!done && navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return false; });
    }
    return Promise.resolve(done);
  }

  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function stamp(d) {
    function p(n) { return (n < 10 ? '0' : '') + n; }
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }
  // A self-contained .html file: the message, its images inside, light styling.
  function pageFor(body, who, when) {
    var snap = snapshot(body), title = who + ' \u00b7 ' + stamp(when);
    return '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">' +
      '<meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<title>' + esc(title) + '</title><style>' +
      'body{font:16px/1.6 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#222}' +
      'img{max-width:100%}pre{background:#f4f4f4;padding:.8rem;overflow:auto;border-radius:6px}' +
      'code{font-family:ui-monospace,monospace;font-size:.92em}table{border-collapse:collapse}' +
      'td,th{border:1px solid #ccc;padding:.3rem .6rem}blockquote{border-left:3px solid #ccc;margin-left:0;padding-left:1rem;color:#555}' +
      'header{color:#777;font-size:.9rem;margin-bottom:1.5rem}</style></head><body>' +
      '<header>' + esc(title) + '</header>\n' + snap.html + '\n</body></html>\n';
  }
  function save(body, who, when) {
    var html = pageFor(body, who, when);
    var url = URL.createObjectURL(new Blob([html], { type: 'text/html' }));
    var a = document.createElement('a');
    a.href = url;
    a.download = 'aedelgard-' + stamp(when).replace(/[ :]/g, '-') + '.html';
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
  }

  window.AeCopyMessage = { copy: copy, copyText: copyText, save: save, snapshot: snapshot, pageFor: pageFor };
})();
