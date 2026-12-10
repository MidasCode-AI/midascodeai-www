/* MidasCode.AI review mode: the founder's overlay for unconfirmed claims.
 *
 * scripts/preview.py adds this file (and review.css, and a JSON block with
 * id="mcr-data") to every HTML page it serves, unless review mode is off. It
 * is never published: GitHub Pages does not publish scripts/, and no site
 * file refers to it.
 *
 * A claim is an element with data-confirm="<question for the founder>",
 * data-tier="core|detail" and data-fallback="<what the page says if the
 * answer is no>" (the contract is at the top of scripts/claims.py).
 *
 * Marked view (the page as written): each claim is outlined and numbered in
 * document order (the same numbers as /__review__/claims). Hovering or
 * focusing a claim shows its question, its tier and its fallback. A panel in
 * the bottom-right corner lists the page's claims with their core and detail
 * counts, and links to the launch-safe view. ?confirm=<n> scrolls to claim n.
 *
 * Launch-safe view (?claims=safe): the server has replaced each claim by its
 * fallback. Fallback text is outlined in teal, a removed claim leaves a
 * struck-through number where it was, and a claim that breaks the contract
 * stays as written, outlined in magenta. Hover, focus and the panel show
 * what each place said before. The panel links back to the marked view.
 *
 * Everything it draws lives in a shadow root, so the site's CSS never
 * reaches it and it never touches the site's CSS. Vanilla JS, no
 * dependencies.
 */
(function () {
  'use strict';

  if (window.__mcrReview) return;
  window.__mcrReview = true;

  var STORE_KEY = 'mcr-review-panel';
  var BLOCK = new Set(('address article aside blockquote br button caption dd desc details div dl dt ' +
    'figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section summary ' +
    'svg table tbody td text tfoot th thead title tr ul').split(' '));
  var FOCUSABLE = 'a[href], area[href], button, input:not([type="hidden"]), select, textarea, iframe, ' +
    'summary, [tabindex], [contenteditable]:not([contenteditable="false"]), audio[controls], video[controls]';
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var HTML_NS = 'http://www.w3.org/1999/xhtml';

  function store(value) {
    try {
      if (value === undefined) return window.sessionStorage.getItem(STORE_KEY);
      window.sessionStorage.setItem(STORE_KEY, value);
    } catch (e) { /* storage blocked: the panel just starts collapsed */ }
    return null;
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function norm(text) { return (text || '').replace(/\s+/g, ' ').trim(); }

  // Text of a claim with word breaks at block boundaries, like the claims page.
  function textOf(node) {
    var name = node.localName;
    if (name === 'meta') return norm(node.getAttribute('content'));
    if (name === 'img' || name === 'area' || name === 'input') return norm(node.getAttribute('alt'));
    var parts = [];
    (function walk(n) {
      for (var c = n.firstChild; c; c = c.nextSibling) {
        if (c.nodeType === 3) parts.push(c.data);
        else if (c.nodeType === 1 && c.localName !== 'script' && c.localName !== 'style' && c.localName !== 'template') {
          var block = BLOCK.has(c.localName);
          if (block) parts.push(' ');
          walk(c);
          if (block) parts.push(' ');
        }
      }
    })(node);
    return norm(parts.join(''));
  }

  function clip(text, max) {
    return text.length > max ? text.slice(0, max - 1).replace(/\s+$/, '') + '…' : text;
  }

  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

  function urlWith(change) {
    try {
      var u = new URL(window.location.href);
      u.searchParams.delete('confirm');
      change(u.searchParams);
      return u.pathname + u.search + u.hash;
    } catch (e) { return null; }
  }

  // ---------------------------------------------------------------------
  // Data from the server, and the claims on this page
  // ---------------------------------------------------------------------

  // A server older than the launch-safe view sends no data: tiers and
  // fallbacks then come from the attributes, and ?claims=safe does nothing.
  var DATA = null;
  try {
    var dataNode = document.getElementById('mcr-data');
    if (dataNode) DATA = JSON.parse(dataNode.textContent);
  } catch (e) { DATA = null; }
  var WANT_SAFE = /[?&]claims=safe(?:&|$)/.test(window.location.search);
  var SAFE = !!(DATA && DATA.mode === 'safe' && !DATA.error);

  function validTier(t) { return t === 'core' || t === 'detail' ? t : null; }

  function item(fields) {
    var c = {
      n: 0, el: null, marker: null, kind: 'marked', question: '', tier: null, hasFallback: false,
      fallback: null, outcome: null, problems: [], text: '', key: null, inHead: false,
      svg: false, visible: false, rect: null, tag: null, box: null
    };
    for (var k in fields) if (Object.prototype.hasOwnProperty.call(fields, k)) c[k] = fields[k];
    if (c.el) {
      c.inHead = !!(c.el.closest && c.el.closest('head'));
      c.svg = c.el.namespaceURI === SVG_NS && c.el.localName !== 'svg';
    } else if (c.marker) {
      var p = c.marker.parentNode;
      c.inHead = !!(p && p.closest && p.closest('head'));
    }
    return c;
  }

  function fromData(d) {
    return {
      n: d.n, key: d.key, question: d.question || '', tier: validTier(d.tier), hasFallback: !!d.hasFallback,
      fallback: d.fallback, outcome: d.outcome, text: d.text || '',
      problems: (d.problems || []).concat(d.lint || [])
    };
  }

  function markedItems() {
    var byN = {};
    ((DATA && DATA.claims) || []).forEach(function (d) { byN[d.n] = d; });
    return Array.prototype.map.call(document.querySelectorAll('[data-confirm]'), function (node, i) {
      var q = norm(node.getAttribute('data-confirm'));
      var d = byN[i + 1];
      var f = d && d.question === q ? fromData(d) : {
        question: q, tier: validTier(node.getAttribute('data-tier')),
        hasFallback: node.hasAttribute('data-fallback'),
        fallback: node.hasAttribute('data-fallback') ? (node.getAttribute('data-fallback') || '') : null
      };
      f.n = i + 1;
      f.el = node;
      f.kind = 'marked';
      f.text = textOf(node);
      return item(f);
    });
  }

  function safeItems() {
    var comments = {};
    var walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_COMMENT);
    for (var node = walker.nextNode(); node; node = walker.nextNode()) {
      var m = /^mcr-safe:(\d+)$/.exec(node.data);
      if (m) comments[m[1]] = node;
    }
    return ((DATA && DATA.claims) || []).map(function (d) {
      var f = fromData(d);
      f.kind = d.outcome === 'remove' ? 'removed' : (d.outcome ? 'fallback' : 'kept');
      if (f.kind === 'removed') f.marker = comments[d.i] || null;
      else f.el = document.querySelector('[data-mcr-safe="' + d.i + '"]');
      if (f.kind === 'fallback' && f.el) f.shown = textOf(f.el);
      return item(f);
    });
  }

  var claims = SAFE ? safeItems() : markedItems();
  var SELECTOR = SAFE ? '[data-mcr-safe]' : '[data-confirm]';
  var counts = { core: 0, detail: 0, none: 0, problems: 0, fallback: 0, removed: 0, kept: 0 };
  claims.forEach(function (c) {
    counts[c.tier || 'none'] += 1;
    if (c.problems.length) counts.problems += 1;
    if (SAFE) counts[c.kind] += 1;
  });

  function tierWord(c) { return c.tier || 'no tier yet'; }

  function header(c) {
    var head = 'Claim ' + c.n + ' · ' + tierWord(c);
    if (c.kind === 'fallback') return head + ' · fallback shown';
    if (c.kind === 'removed') return head + ' · removed';
    if (c.kind === 'kept') return head + ' · no usable fallback, shown as marked';
    return head;
  }

  function ifNo(c) {
    if (!c.hasFallback) return 'No fallback yet: the page owner must add data-fallback.';
    if (c.fallback === '') return 'If not confirmed: removed.';
    return 'If not confirmed: “' + clip(c.fallback || '', 220) + '”';
  }

  function detail(c) {
    if (c.kind === 'fallback' || c.kind === 'removed') return 'Marked text: “' + clip(c.text, 220) + '”';
    return ifNo(c);
  }

  // Keyboard focus shows a claim's question. Claims (and, launch-safe, fallback
  // text) that are not focusable and hold nothing focusable get tabindex="0",
  // except where a focus stop would be wrong: inside aria-hidden content, SVG,
  // a link or a control.
  claims.forEach(function (c) {
    var node = c.el;
    if (!node || c.inHead || node.namespaceURI !== HTML_NS) return;
    if (node.matches(FOCUSABLE) || node.querySelector(FOCUSABLE)) return;
    if (node.closest('[aria-hidden="true"], svg, a[href], button, label, summary, select, textarea')) return;
    node.setAttribute('tabindex', '0');
    var what = c.kind === 'fallback' ? 'Fallback for claim ' : 'Claim ';
    node.setAttribute('aria-description', what + c.n + ' (' + tierWord(c) + '): ' + c.question + ' ' + detail(c));
  });

  // ---------------------------------------------------------------------
  // Overlay: host, shadow root, styles
  // ---------------------------------------------------------------------

  var host = document.createElement('div');
  host.id = 'mcr-host';
  var root = host.attachShadow({ mode: 'open' });

  (function adoptStyles() {
    var sheet = null;
    try {
      for (var i = 0; i < document.styleSheets.length; i++) {
        var s = document.styleSheets[i];
        if (s.href && s.href.indexOf('/__review__/review.css') !== -1) {
          var css = Array.prototype.map.call(s.cssRules, function (r) { return r.cssText; }).join('\n');
          sheet = new CSSStyleSheet();
          sheet.replaceSync(css);
          break;
        }
      }
    } catch (e) { sheet = null; }
    if (sheet && 'adoptedStyleSheets' in root) {
      root.adoptedStyleSheets = [sheet];
    } else {
      var link = document.createElement('link');
      link.rel = 'stylesheet';
      link.href = '/__review__/review.css';
      host.style.setProperty('visibility', 'hidden');
      link.addEventListener('load', function () { host.style.removeProperty('visibility'); });
      root.appendChild(link);
      setTimeout(function () { host.style.removeProperty('visibility'); }, 1500);
    }
  })();

  var ui = el('div', 'mcr-root');
  root.appendChild(ui);

  var layer = el('div', 'mcr-layer');
  layer.setAttribute('aria-hidden', 'true');
  ui.appendChild(layer);

  claims.forEach(function (c) {
    if (c.inHead || (!c.el && !c.marker)) return;
    var cls = 'mcr-tag' + (c.kind === 'fallback' ? ' mcr-tag--fb' : c.kind === 'removed' ? ' mcr-tag--rm' : '');
    c.tag = el('span', cls, String(c.n));
    c.tag.hidden = true;
    layer.appendChild(c.tag);
    if (c.kind === 'removed') {
      c.tag.addEventListener('mouseenter', function () { showTip(c, false); });
      c.tag.addEventListener('mouseleave', function () { if (!pinned) hideTip(); });
    }
    if (c.svg) {
      c.box = el('span', 'mcr-box' + (c.kind === 'fallback' ? ' mcr-box--fb' : ''));
      c.box.hidden = true;
      layer.appendChild(c.box);
    }
  });

  var tip = el('div', 'mcr-tip');
  tip.setAttribute('role', 'tooltip');
  tip.hidden = true;
  var tipK = el('span', 'mcr-tip-k');
  var tipQ = el('span', 'mcr-tip-q');
  var tipF = el('span', 'mcr-tip-f');
  var tipP = el('span', 'mcr-tip-p');
  tip.appendChild(tipK);
  tip.appendChild(tipQ);
  tip.appendChild(tipF);
  tip.appendChild(tipP);
  layer.appendChild(tip);

  // ---------------------------------------------------------------------
  // Panel
  // ---------------------------------------------------------------------

  var panel = el('aside', 'mcr-panel');
  panel.setAttribute('aria-label', SAFE ? 'Review mode, launch-safe view' : 'Review mode');
  if (SAFE) panel.setAttribute('data-mode', 'safe');
  var toggle = el('button', 'mcr-toggle');
  toggle.type = 'button';
  toggle.setAttribute('aria-expanded', 'false');
  toggle.setAttribute('aria-controls', 'mcr-body');
  var mark = el('span', 'mcr-mark');
  mark.setAttribute('aria-hidden', 'true');
  var label = el('span', 'mcr-label');
  var tiers = counts.core + ' core · ' + counts.detail + ' detail' + (counts.none ? ' · ' + counts.none + ' no tier' : '');
  if (SAFE) {
    label.appendChild(document.createTextNode('Launch-safe view'));
    label.appendChild(el('span', 'mcr-long', claims.length ? ' · ' + plural(claims.length, 'claim') + ' not confirmed' : ' · no claims on this page'));
  } else if (claims.length) {
    label.appendChild(document.createTextNode('Review mode · '));
    label.appendChild(el('span', 'mcr-count', plural(claims.length, 'claim')));
    label.appendChild(el('span', 'mcr-long', ' to confirm'));
    label.appendChild(document.createTextNode(' · ' + counts.core + ' core'));
    label.appendChild(el('span', 'mcr-long', ', ' + counts.detail + ' detail' + (counts.none ? ', ' + counts.none + ' no tier' : '')));
  } else {
    label.textContent = 'Review mode · no claims on this page';
  }
  toggle.appendChild(mark);
  toggle.appendChild(label);
  var chev = document.createElementNS(SVG_NS, 'svg');
  chev.setAttribute('class', 'mcr-chev');
  chev.setAttribute('viewBox', '0 0 12 12');
  chev.setAttribute('aria-hidden', 'true');
  chev.setAttribute('focusable', 'false');
  var chevPath = document.createElementNS(SVG_NS, 'path');
  chevPath.setAttribute('d', 'M2.5 7.5L6 4l3.5 3.5');
  chev.appendChild(chevPath);
  toggle.appendChild(chev);
  panel.appendChild(toggle);

  var body = el('div', 'mcr-body');
  body.id = 'mcr-body';
  body.hidden = true;
  var notice = el('p', 'mcr-notice');
  notice.setAttribute('role', 'status');
  notice.hidden = true;
  body.appendChild(notice);

  if (claims.length) {
    var sum = el('p', 'mcr-sum');
    if (SAFE) {
      sum.textContent = counts.fallback + ' show their fallback · ' + counts.removed + ' removed' +
        (counts.kept ? ' · ' + counts.kept + ' kept as marked (no usable fallback yet)' : '') + ' · ' + tiers;
    } else {
      sum.textContent = counts.core + ' core (answer before launch) · ' + counts.detail + ' detail' +
        (counts.none ? ' · ' + counts.none + ' without a tier yet' : '') +
        (counts.problems ? ' · ' + plural(counts.problems, 'claim') + ' with problems' : '');
    }
    body.appendChild(sum);
    if (!DATA) {
      notice.textContent = WANT_SAFE
        ? 'This preview server started before the launch-safe view existed, so the page is shown as written. Restart scripts/preview.py to see the launch-safe edition.'
        : 'This preview server started before the launch-safe view was added: tiers and fallbacks come from the page’s attributes, and the launch-safe view needs scripts/preview.py restarted.';
      notice.hidden = false;
    }
    var list = el('ol', 'mcr-list');
    claims.forEach(function (c) {
      var li = el('li');
      var row = el('button', 'mcr-item');
      row.type = 'button';
      var num = el('span', 'mcr-num' + (c.kind === 'fallback' ? ' mcr-num--fb' : c.kind === 'removed' ? ' mcr-num--rm' : ''), String(c.n));
      row.appendChild(num);
      var q = el('span', 'mcr-q');
      q.appendChild(el('span', 'mcr-tier mcr-tier--' + (c.tier || 'none'), c.tier || 'no tier'));
      q.appendChild(document.createTextNode(c.question || '(no question written)'));
      row.appendChild(q);
      var x = el('span', 'mcr-x');
      if (c.kind === 'fallback') x.textContent = 'Shows: “' + clip(c.shown || c.fallback || '', 80) + '” · was “' + clip(c.text, 60) + '”';
      else if (c.kind === 'removed') x.textContent = 'Removed: “' + clip(c.text, 90) + '”';
      else {
        x.textContent = (c.text ? '“' + clip(c.text, 70) + '”' : '(no text)') + ' · ' +
          (!c.hasFallback ? 'no fallback yet' : c.fallback === '' ? 'if not confirmed: removed' : 'if not: “' + clip(c.fallback, 50) + '”');
      }
      if (c.problems.length) x.appendChild(el('em', 'mcr-bad', ' · ' + plural(c.problems.length, 'problem')));
      if (c.inHead) {
        x.appendChild(el('em', '', ' · in the page head'));
        row.setAttribute('aria-disabled', 'true');
      }
      row.appendChild(x);
      c.item = row;
      c.where = x;
      row.addEventListener('click', function () { go(c, true); });
      li.appendChild(row);
      list.appendChild(li);
    });
    body.appendChild(list);
  } else {
    body.appendChild(el('p', 'mcr-empty', SAFE ? 'This page has no claims, so its launch-safe edition is the page as written.'
      : 'Nothing on this page needs the founder’s confirmation.'));
  }
  if (DATA && DATA.error) {
    notice.textContent = 'The claims on this page could not be read (' + DATA.error + '), so the page is shown as written' +
      (WANT_SAFE ? ', not as its launch-safe edition.' : '; tiers and fallbacks come from the attributes.');
    notice.hidden = false;
  } else if (!DATA && WANT_SAFE && !claims.length) {
    notice.textContent = 'This preview server started before the launch-safe view existed. Restart scripts/preview.py to see the launch-safe edition.';
    notice.hidden = false;
  }

  var foot = el('p', 'mcr-foot');
  var modeLink = el('a', 'mcr-mode', WANT_SAFE ? 'Back to the marked view' : 'Launch-safe view');
  modeLink.href = urlWith(function (p) { if (WANT_SAFE) p.delete('claims'); else p.set('claims', 'safe'); }) ||
    (WANT_SAFE ? window.location.pathname : '?claims=safe');
  var answer = el('a', '', 'Answer the claims');
  answer.href = '/__review__/answer';
  var all = el('a', '', 'All decisions');
  all.href = '/__review__/claims';
  var hide = el('a', '', 'Hide review mode');
  hide.href = urlWith(function (p) { p.set('review', 'off'); }) || '?review=off';
  foot.appendChild(modeLink);
  foot.appendChild(answer);
  foot.appendChild(all);
  foot.appendChild(hide);
  body.appendChild(foot);
  panel.appendChild(body);
  ui.appendChild(panel);

  function setOpen(open, remember) {
    body.hidden = !open;
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) panel.setAttribute('data-open', ''); else panel.removeAttribute('data-open');
    if (remember && claims.length) store(open ? 'open' : 'closed');
  }

  toggle.addEventListener('click', function () { setOpen(body.hidden, true); });
  panel.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !body.hidden) {
      setOpen(false, true);
      toggle.focus();
    }
  });
  setOpen((claims.length > 0 && store() === 'open') || !notice.hidden && (WANT_SAFE || !!(DATA && DATA.error)), false);

  // ---------------------------------------------------------------------
  // Layout. Each claim's number goes next to its outline, in the first of
  // these places that covers no text, picture, control or other number:
  // the margin left of its first line, above its top-left corner, after its
  // first line, above its top-right corner, after its last line, the page's
  // right edge level with its first line. When none is free (dense text on
  // a narrow screen) it goes above the top-left corner anyway. A removed
  // claim (launch-safe view) has no box: its number sits where it was, beside
  // the numbers of other claims removed at the same place. No number goes
  // past the page's right edge, which would widen the page on a phone.
  // Positions are worked out in viewport coordinates and written as offsets
  // from the host, so the numbers scroll with the page.
  // ---------------------------------------------------------------------

  var NO_TEXT = new Set(['script', 'style', 'template', 'noscript', 'title']);
  var HIDDEN_TEXT = ['vh', 'sr-only', 'visually-hidden'];
  var SOLID = 'img, video, canvas, iframe, object, embed, input, select, textarea, button, svg';

  function firstRect(node) {
    var rects = node.getClientRects();
    for (var i = 0; i < rects.length; i++) {
      if (rects[i].width > 1 || rects[i].height > 1) return rects[i];
    }
    return null;
  }

  function hasBox(r) { return r && (r.width > 1 || r.height > 1); }

  // Where a removed claim was: just after the text before it, else just
  // before the text after it, else between the elements around it.
  function markerRect(comment) {
    var range = document.createRange();
    var prev = comment.previousSibling;
    var next = comment.nextSibling;
    if (prev && prev.nodeType === 3 && /\S/.test(prev.data)) {
      var k = prev.data.replace(/\s+$/, '').length;
      range.setStart(prev, k - 1);
      range.setEnd(prev, k);
      var a = range.getClientRects();
      if (a.length) { var q = a[a.length - 1]; return { left: q.right, right: q.right, top: q.top, bottom: q.bottom, inline: true }; }
    }
    if (next && next.nodeType === 3 && /\S/.test(next.data)) {
      var j = next.data.length - next.data.replace(/^\s+/, '').length;
      range.setStart(next, j);
      range.setEnd(next, j + 1);
      var b = range.getClientRects();
      if (b.length) return { left: b[0].left, right: b[0].left, top: b[0].top, bottom: b[0].bottom, inline: true };
    }
    var p = prev;
    while (p && (p.nodeType === 8 || (p.nodeType === 3 && !/\S/.test(p.data)))) p = p.previousSibling;
    if (p && p.nodeType === 1) {
      var r1 = p.getBoundingClientRect();
      if (hasBox(r1)) return { left: r1.left, right: r1.left, top: r1.bottom, bottom: r1.bottom };
    }
    var n = next;
    while (n && (n.nodeType === 8 || (n.nodeType === 3 && !/\S/.test(n.data)))) n = n.nextSibling;
    if (n && n.nodeType === 1) {
      var r2 = n.getBoundingClientRect();
      if (hasBox(r2)) return { left: r2.left, right: r2.left, top: r2.top, bottom: r2.top };
    }
    var parent = comment.parentNode;
    if (parent && parent.nodeType === 1) {
      var r3 = parent.getBoundingClientRect();
      if (hasBox(r3)) return { left: r3.left, right: r3.left, top: r3.top, bottom: r3.top };
    }
    return null;
  }

  function rendered(c) {
    if (c.inHead) return null;
    if (c.marker) return markerRect(c.marker);
    if (!c.el) return null;
    var r = c.svg ? c.el.getBoundingClientRect() : firstRect(c.el);
    if (!r || (r.width <= 1 && r.height <= 1)) return null;
    var cs = window.getComputedStyle(c.el);
    if (cs.visibility === 'hidden' || cs.display === 'none') return null;
    return r;
  }

  // Boxes of the visible text under a node: one per line of each text node.
  function textRects(top) {
    var out = [];
    var range = document.createRange();
    var walker = document.createTreeWalker(top, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: function (n) {
        if (n.nodeType === 3) return /\S/.test(n.data) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
        if (n === host || NO_TEXT.has(n.localName)) return NodeFilter.FILTER_REJECT;
        for (var i = 0; i < HIDDEN_TEXT.length; i++) {
          if (n.classList && n.classList.contains(HIDDEN_TEXT[i])) return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_SKIP;
      }
    });
    for (var t = walker.nextNode(); t; t = walker.nextNode()) {
      range.selectNodeContents(t);
      var rects = range.getClientRects();
      for (var i = 0; i < rects.length; i++) {
        if (rects[i].width > 1 && rects[i].height > 1) out.push(rects[i]);
      }
    }
    return out;
  }

  // What a number must not cover: text, pictures, controls and icons. A large
  // SVG is a figure: its labels are text and count, its lines may be covered.
  function obstacles() {
    var out = textRects(document.body);
    var solid = document.body.querySelectorAll(SOLID);
    for (var i = 0; i < solid.length; i++) {
      var r = solid[i].getBoundingClientRect();
      if (r.width < 1 || r.height < 1) continue;
      if (solid[i].localName === 'svg' && (r.width > 48 || r.height > 48)) continue;
      out.push(r);
    }
    return out;
  }

  function overlap(x, y, w, h, list, pad) {
    for (var i = 0; i < list.length; i++) {
      var o = list[i];
      if (x - pad < o.right && x + w + pad > o.left && y - pad < o.bottom && y + h + pad > o.top) return o;
    }
    return null;
  }

  // A claim's text as lines, top to bottom (its first box if it has no text).
  function lineBoxes(node, r) {
    var lines = [];
    var rects = textRects(node);
    if (!rects.length) rects = [r];
    rects.forEach(function (q) {
      var mid = (q.top + q.bottom) / 2;
      for (var i = 0; i < lines.length; i++) {
        var l = lines[i];
        if (mid >= l.top && mid <= l.bottom) {
          l.left = Math.min(l.left, q.left);
          l.right = Math.max(l.right, q.right);
          l.top = Math.min(l.top, q.top);
          l.bottom = Math.max(l.bottom, q.bottom);
          return;
        }
      }
      lines.push({ left: q.left, right: q.right, top: q.top, bottom: q.bottom });
    });
    return lines.sort(function (a, b) { return a.top - b.top; });
  }

  // Places for a w x h number beside a claim whose first box is r, best first.
  // The last, the page's right edge level with the first line, is for phones:
  // it is offered only when that edge is close to where the line ends.
  function spots(r, lines, w, h, maxX) {
    var first = lines[0];
    var last = lines[lines.length - 1];
    var firstY = (first.top + first.bottom - h) / 2;
    var options = [
      [r.left - w - 8, firstY],
      [r.left - 4, r.top - h - 2],
      [first.right + 8, firstY],
      [r.right + 4 - w, r.top - h - 2],
      [last.right + 8, (last.top + last.bottom - h) / 2]
    ];
    if (maxX - w - first.right <= 48) options.push([maxX - w, firstY]);
    return options;
  }

  function place() {
    var origin = host.getBoundingClientRect();
    var width = document.documentElement.clientWidth;
    var reads = claims.map(function (c) {
      var r = rendered(c);
      return r ? { left: r.left, top: r.top, right: r.right, bottom: r.bottom, inline: !!r.inline } : null;
    });
    claims.forEach(function (c, i) {
      var r = reads[i];
      c.visible = !!r;
      c.rect = r;
      if (c.item && !c.inHead) {
        c.item.setAttribute('aria-disabled', r ? 'false' : 'true');
        var note = c.where.querySelector('em.mcr-off');
        if (!r && !note) c.where.appendChild(el('em', 'mcr-off', ' · not visible now'));
        if (r && note) c.where.removeChild(note);
      }
      if (c.tag) c.tag.hidden = !r;
      if (c.box) c.box.hidden = !r;
    });

    // Reads only from here to the writes at the end.
    var minX = origin.left + 2;
    var maxX = width - 2;
    var minY = origin.top;
    var blocked = reads.some(Boolean) ? obstacles() : [];
    var taken = [];
    var placed = claims.map(function (c, i) {
      var r = reads[i];
      if (!c.tag || !r) return null;
      var w = c.tag.offsetWidth || 20;
      var h = c.tag.offsetHeight || 18;
      var spot = null;
      if (c.marker) {
        // Where the removed claim was: on the line (inline) or across the gap between blocks.
        spot = r.inline ? { x: r.left - w / 2, y: r.top - h + 4 } : { x: r.left, y: r.top - h / 2 };
        spot.x = Math.max(minX, Math.min(spot.x, maxX - w));
        spot.y = Math.max(minY, spot.y);
        // Several removed claims at one place (rows of a table): side by side, and on
        // the next line down when the row of numbers reaches the right edge.
        var start = spot.x;
        for (var nudge = 0; nudge < 64; nudge++) {
          var clash = overlap(spot.x, spot.y, w, h, taken, 2);
          if (!clash) break;
          spot.x = clash.right + 4;
          if (spot.x + w > maxX) { spot.x = start; spot.y += h + 2; }
        }
      } else {
        var options = spots(r, lineBoxes(c.el, r), w, h, maxX);
        for (var k = 0; k < options.length && !spot; k++) {
          var x = options[k][0];
          var y = options[k][1];
          if (x < minX || x + w > maxX || y < minY) continue;
          if (overlap(x, y, w, h, blocked, 1) || overlap(x, y, w, h, taken, 3)) continue;
          spot = { x: x, y: y };
        }
      }
      if (!spot) {
        // Nowhere free: above the top-left corner, clear of the other numbers.
        var home = Math.max(minX, Math.min(r.left - 4, maxX - w));
        spot = { x: home, y: Math.max(minY, r.top - h - 2) };
        for (var guard = 0; guard < 12; guard++) {
          var hit = overlap(spot.x, spot.y, w, h, taken, 2);
          if (!hit) break;
          spot.x = hit.right + 4;
          if (spot.x + w > maxX) { spot.x = home; spot.y += h + 2; }
        }
      }
      // Never past either edge: a number beyond the right edge would widen the page.
      spot.x = Math.max(minX, Math.min(spot.x, maxX - w));
      taken.push({ left: spot.x, top: spot.y, right: spot.x + w, bottom: spot.y + h });
      return spot;
    });

    claims.forEach(function (c, i) {
      var spot = placed[i];
      var r = reads[i];
      if (!spot) return;
      c.tag.style.transform = 'translate(' + Math.round(spot.x - origin.left) + 'px, ' + Math.round(spot.y - origin.top) + 'px)';
      if (c.box) {
        var bl = Math.max(origin.left, r.left - 4);
        var br = Math.min(width - 1, r.right + 4);
        c.box.style.transform = 'translate(' + Math.round(bl - origin.left) + 'px, ' + Math.round(r.top - 4 - origin.top) + 'px)';
        c.box.style.width = Math.max(0, Math.round(br - bl)) + 'px';
        c.box.style.height = Math.round(r.bottom - r.top + 8) + 'px';
      }
    });
    if (shown) positionTip(shown);
  }

  var queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    window.requestAnimationFrame(function () {
      queued = false;
      try { place(); } catch (e) { /* never break the page */ }
    });
  }

  // ---------------------------------------------------------------------
  // Tooltip
  // ---------------------------------------------------------------------

  var shown = null;
  var pinned = null;
  var pinTimer = 0;

  // Above the claim and its number, or below them both if there is no room.
  function positionTip(c) {
    var r = c.marker ? markerRect(c.marker) : (c.svg ? c.el.getBoundingClientRect() : firstRect(c.el));
    if (!r) { hideTip(); return; }
    var origin = host.getBoundingClientRect();
    var width = document.documentElement.clientWidth;
    // As wide as the page allows: 100vw in the CSS also counts a scrollbar.
    tip.style.maxWidth = Math.min(380, width - 16) + 'px';
    var tw = tip.offsetWidth;
    var th = tip.offsetHeight;
    var top = r.top - 4;
    var bottom = (c.el ? c.el.getBoundingClientRect().bottom : r.bottom) + 4;
    if (c.tag && !c.tag.hidden) {
      var t = c.tag.getBoundingClientRect();
      top = Math.min(top, t.top);
      bottom = Math.max(bottom, t.bottom);
    }
    var x = Math.max(8, Math.min(r.left, width - tw - 8)) - origin.left;
    var above = top - th - 8;
    var y = (above >= 8 ? above : bottom + 8) - origin.top;
    tip.style.transform = 'translate(' + Math.round(x) + 'px, ' + Math.round(y) + 'px)';
  }

  function showTip(c, pin) {
    if (!c || c.inHead) return;
    clearTimeout(pinTimer);
    pinned = pin ? c : null;
    if (pin) pinTimer = setTimeout(function () { if (pinned === c) { pinned = null; hideTip(); } }, 6000);
    shown = c;
    tip.setAttribute('data-kind', c.kind);
    tipK.textContent = header(c);
    tipQ.textContent = c.question || '(no question written)';
    tipF.textContent = detail(c);
    tipP.textContent = c.problems.length ? 'Problem: ' + clip(c.problems[0], 200) +
      (c.problems.length > 1 ? ' (+' + (c.problems.length - 1) + ' more in the panel’s “All decisions”)' : '') : '';
    tipP.hidden = !c.problems.length;
    tip.hidden = false;
    positionTip(c);
  }

  function hideTip() {
    shown = null;
    tip.hidden = true;
  }

  function claimOf(target) {
    var node = target && target.nodeType === 1 ? target : target && target.parentElement;
    var hit = node && node.closest ? node.closest(SELECTOR) : null;
    if (!hit) return null;
    for (var i = 0; i < claims.length; i++) if (claims[i].el === hit) return claims[i];
    return null;
  }

  document.addEventListener('mouseover', function (e) {
    var c = claimOf(e.target);
    if (c) {
      if (c !== shown) showTip(c, false);
    } else if (shown && !pinned && !shown.marker) {
      hideTip();
    }
  });
  document.documentElement.addEventListener('mouseleave', function () { if (!pinned) hideTip(); });
  document.addEventListener('focusin', function (e) {
    var c = claimOf(e.target);
    if (c) {
      if (c !== shown) showTip(c, false);
    } else if (!pinned) {
      hideTip();
    }
  });
  document.addEventListener('focusout', function (e) {
    if (!claimOf(e.relatedTarget) && !pinned) hideTip();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && shown) { pinned = null; hideTip(); }
  });

  // ---------------------------------------------------------------------
  // Go to a claim (panel entries and ?confirm=<n>)
  // ---------------------------------------------------------------------

  function flash(c) {
    var target = c.marker ? c.tag : (c.box || c.el);
    if (!target) return;
    target.removeAttribute('data-mcr-flash');
    void target.getBoundingClientRect();
    // An attribute, not a class: page CSS such as .doc-sec p:not([class]) must keep matching
    // a page element while it flashes, or the paragraph loses its margin, measure and colour.
    target.setAttribute('data-mcr-flash', '');
    setTimeout(function () { target.removeAttribute('data-mcr-flash'); }, 2000);
  }

  function say(message) {
    notice.textContent = message;
    notice.hidden = !message;
  }

  function go(c, fromPanel) {
    place();
    if (c.inHead) {
      say('Claim ' + c.n + ' is in the page head (the title or a meta tag), so it has no place on the page. Its text: “' + clip(c.text, 160) + '”');
      return;
    }
    if (!c.visible) {
      say(c.marker || c.el
        ? 'Claim ' + c.n + ' is not visible on the page right now. It may be hidden at this width, or inside something closed such as a collapsed section.'
        : 'Claim ' + c.n + ' could not be found on the page.');
      return;
    }
    say('');
    if (c.marker) {
      var r = c.rect;
      window.scrollBy({ top: (r.top + r.bottom) / 2 - window.innerHeight / 2, behavior: 'auto' });
    } else {
      c.el.scrollIntoView({ block: 'center', inline: 'nearest' });
    }
    place();
    flash(c);
    showTip(c, true);
    if (fromPanel && c.el && c.el.matches(FOCUSABLE)) {
      try { c.el.focus({ preventScroll: true }); } catch (e) { /* not focusable after all */ }
    }
  }

  function fromQuery() {
    var m = /[?&]confirm=(\d+)/.exec(window.location.search);
    if (!m) return;
    var n = parseInt(m[1], 10);
    var c = null;
    for (var i = 0; i < claims.length; i++) if (claims[i].n === n) c = claims[i];
    if (!c) {
      setOpen(true, false);
      say(claims.length
        ? 'There is no claim ' + n + ' on this page; it has ' + plural(claims.length, 'claim') + '. The page may have changed since the list was made.'
        : 'There is no claim ' + n + ' on this page; it has no claims now.');
      return;
    }
    if (c.inHead || !c.visible) setOpen(true, false);
    go(c, false);
  }

  // ---------------------------------------------------------------------
  // Start
  // ---------------------------------------------------------------------

  document.body.appendChild(host);
  place();
  window.addEventListener('resize', function () { hideTip(); schedule(); });
  window.addEventListener('load', schedule);
  // A claim inside a box that scrolls on its own (a wide table on a phone)
  // moves when that box scrolls; the page's own scrolling moves the numbers.
  document.addEventListener('scroll', function (e) { if (e.target !== document) schedule(); }, true);
  if ('ResizeObserver' in window) new ResizeObserver(schedule).observe(document.body);
  var ready = document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve();
  ready.then(function () {
    place();
    fromQuery();
  }).catch(function () { /* fonts API failed: tags still placed on resize and load */ });
})();
