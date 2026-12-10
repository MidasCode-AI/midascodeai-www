/* MidasCode.AI review mode: the answer page, /__review__/answer (scripts/answers.py renders it).
 *
 * Each card is one question. Choosing Yes, No or Not sure yet saves that card at
 * once; a note or a value saves after a short pause in typing, or when the field
 * loses focus. Saving is POST /__review__/answers; the preview server keeps
 * .review/answers.json. A card has one save in flight at a time, and a change
 * made meanwhile is sent after it, so an older save never lands last.
 *
 * Each save sends the revision of the card's answer in the file (data-rev) and
 * the answer the page believes the file holds there. If the file has anything
 * else (another tab or window saved the card, or the file was reset or restored),
 * the server refuses the save, and the card shows the saved answer and offers to
 * use it, or to replace it with this page's. The page reads the file again when it
 * comes back into view (and once more a moment later, for a save the other tab
 * sent as it left view) and when another tab of this preview saves: a card with
 * no change of its own pending takes a newer answer, and one whose answer the
 * file lost or went back on says so, as above.
 *
 * The bar counts the answers, names the cards that aren't saved ("Show it" goes to
 * each in turn), filters and searches the cards (typed notes and values included),
 * and jumps to the next unanswered card after the one last worked on. The page
 * warns before closing while anything is unsaved. Local preview only: the
 * published site never loads this file.
 */
(function () {
  'use strict';

  var body = document.body;
  var cards = Array.prototype.slice.call(document.querySelectorAll('article.card[data-key]'));
  var statusEl = document.getElementById('save-status');
  var retryBtn = document.getElementById('retry');
  var showBtn = document.getElementById('show-failed');
  var progressEl = document.getElementById('progress');
  var shownEl = document.getElementById('shown');
  var emptyEl = document.getElementById('empty');
  var searchEl = document.getElementById('search');
  var nextBtn = document.getElementById('next-open');
  var bar = document.querySelector('.bar');
  var filterBtns = Array.prototype.slice.call(document.querySelectorAll('button[data-filter]'));
  var groups = Array.prototype.slice.call(document.querySelectorAll('main section.group'));
  var extras = Array.prototype.slice.call(document.querySelectorAll(
    'details.intro, section.gone-group, section.optional-note'));
  if (!cards.length || !statusEl) return;

  var READONLY = body.hasAttribute('data-readonly');
  var TYPE_DELAY = 700;
  var TIERS = [['core', 'Questions'], ['detail', 'Optional'], ['policy', 'Policy'], ['none', 'No tier']];
  // Words every card has (labels, buttons, help, the tier chip), left out of search so they don't match every card.
  var HELP = '.choice, .hint, .vals-lead, .needs, .note label, .saved, summary, .k, .show, .src, .pl, ' +
    '.typed-after > p, .chead .tier';
  var CHANGED = 'this answer was changed in another tab or window after this page loaded';
  var RESET = 'the answers file was reset or restored after this page loaded';

  var byKey = {};
  var order = {};      // key -> its place on the page
  var fixedText = {};  // key -> the card's own words, for search
  var haystack = {};   // key -> those words and what is typed in the card now
  var timers = {};     // key -> a save waiting for typing to pause
  var busy = {};       // key -> a save in flight
  var inflight = {};   // key -> the answer that save sends: what the file holds once it is taken
  var again = {};      // key -> changed while its save was in flight
  var failed = {};     // key -> why its last save failed
  var stuck = {};      // key -> that failure needs a reload or a change on the card: "Try saving again" skips it
  var keptBy = {};     // key -> the server kept what that refused save held (its question is gone): a reload loses nothing
  var conflict = {};   // key -> {rev, entry, held, typed}: the file's revision and answer, when it has another than this page
  var fileWas = {};    // key -> the answer this page believes the file holds at the card's revision
  var edited = {};     // key -> its fields no longer hold what the page came with (changed here, or from the file)
  var sentSig = {};    // key -> what the file has, or what this page last sent: no need to send it again
  var replies = 0;     // save replies so far
  var repliedAt = {};  // key -> the number of its last reply: a read of the file sent before it may be older
  var shownLast = null; // the card "Show it" went to last
  var lastSaved = body.getAttribute('data-saved') || '';
  var filter = 'all';
  var words = [];
  var current = null;  // the card worked on last: Next unanswered goes on from it
  var channel = null;  // tells the other tabs of this preview that an answer was saved
  try { channel = window.BroadcastChannel ? new BroadcastChannel('review-answers') : null; } catch (e) { channel = null; }

  function each(list, fn) { Array.prototype.forEach.call(list, fn); }

  function norm(s) {
    return (s || '').toLowerCase().replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"')
      .replace(/\s+/g, ' ').trim();
  }

  function clip(s, n) { return s.length > n ? s.slice(0, n - 1) + '…' : s; }

  function keyOf(card) { return card.getAttribute('data-key'); }

  function revOf(card) { return Number(card.getAttribute('data-rev')) || 0; }

  function pending(key) { return !!(timers[key] || busy[key] || failed[key]); }

  // What the server strips from a note or a value: Python's strip() also takes \x1c-\x1f and \x85, which trim() keeps.
  function strip(s) { return s.replace(/^[\s\x1c-\x1f\x85]+|[\s\x1c-\x1f\x85]+$/g, ''); }

  // What a save would store, so a change that ends where it began sends nothing.
  function sig(s) {
    return JSON.stringify([s.answer, strip(s.note.replace(/\r\n?/g, '\n')), Object.keys(s.values).sort().map(function (k) {
      return [k, strip(s.values[k])];
    })]);
  }

  function hhmm(stamp) {
    var m = /T(\d\d:\d\d)/.exec(stamp || '');
    return m ? m[1] : '';
  }

  // ---------------------------------------------------------------------
  // A card's state, and what the page shows about it
  // ---------------------------------------------------------------------

  function stateOf(card) {
    var checked = card.querySelector('input[type="radio"]:checked');
    var note = card.querySelector('textarea');
    var q = card.querySelector('.q');
    var values = {};
    each(card.querySelectorAll('input[data-ph]'), function (input) {
      values[input.getAttribute('data-ph')] = input.value;
    });
    return {
      key: keyOf(card),
      base: revOf(card),
      answer: checked && checked.value ? checked.value : null,
      note: note ? note.value : '',
      values: values,
      question: q ? q.textContent : ''
    };
  }

  // The answer the page came with: what the file held when the server rendered the card.
  function defaultsOf(card) {
    var checked = null;
    each(card.querySelectorAll('input[type="radio"]'), function (r) { if (r.defaultChecked) checked = r; });
    var note = card.querySelector('textarea');
    var values = {};
    each(card.querySelectorAll('input[data-ph]'), function (input) {
      values[input.getAttribute('data-ph')] = input.defaultValue;
    });
    return { answer: checked && checked.value ? checked.value : null, note: note ? note.defaultValue : '', values: values };
  }

  // An answer from the file (or a card's state) as {answer, note, values}, or null if it has none.
  function pub(e) {
    if (!e || typeof e !== 'object') return null;
    var answer = e.answer === 'yes' || e.answer === 'no' ? e.answer : null;
    var note = typeof e.note === 'string' ? e.note : '';
    var v = e.values && typeof e.values === 'object' ? e.values : {};
    var values = {};
    Object.keys(v).forEach(function (k) { if (typeof v[k] === 'string') values[k] = v[k]; });
    var some = Object.keys(values).some(function (k) { return strip(values[k]); });
    return answer || strip(note) || some ? { answer: answer, note: note, values: values } : null;
  }

  // The same, never null: what a save sends as the answer it believes the file holds.
  function canon(e) { return pub(e) || { answer: null, note: '', values: {} }; }

  // What the card would show for an answer from the file, in stateOf's form, to compare with sig().
  function shownFor(card, entry) {
    var e = entry && typeof entry === 'object' ? entry : {};
    var v = e.values && typeof e.values === 'object' ? e.values : {};
    var values = {};
    each(card.querySelectorAll('input[data-ph]'), function (input) {
      var name = input.getAttribute('data-ph');
      values[name] = typeof v[name] === 'string' ? v[name] : '';
    });
    return { answer: e.answer === 'yes' || e.answer === 'no' ? e.answer : null,
      note: typeof e.note === 'string' ? e.note : '', values: values };
  }

  // Show an answer from the file on a card.
  function fill(card, entry) {
    var s = shownFor(card, entry);
    each(card.querySelectorAll('input[type="radio"]'), function (r) { r.checked = r.value === (s.answer || ''); });
    var note = card.querySelector('textarea');
    if (note) note.value = s.note;
    each(card.querySelectorAll('input[data-ph]'), function (input) { input.value = s.values[input.getAttribute('data-ph')]; });
    edited[keyOf(card)] = true;
  }

  // An answer from the file in a few words: "No · note “…” · [name] = value".
  function said(entry) {
    if (!entry || typeof entry !== 'object') return 'no answer';
    var bits = [entry.answer === 'yes' ? 'Yes' : entry.answer === 'no' ? 'No' : 'Not sure yet'];
    if (typeof entry.note === 'string' && entry.note.trim()) bits.push('note “' + clip(entry.note.trim(), 300) + '”');
    var v = entry.values && typeof entry.values === 'object' ? entry.values : {};
    var vs = Object.keys(v).filter(function (k) { return typeof v[k] === 'string' && v[k].trim(); })
      .map(function (k) { return k + ' = ' + v[k]; });
    if (vs.length) bits.push(clip(vs.join('; '), 200));
    return bits.join(' · ');
  }

  // The same for the bar, shorter: "there it is now No, with a note".
  function told(entry) {
    if (!entry) return 'there it has no answer now';
    var extras = [];
    if (entry.note && entry.note.trim()) extras.push('a note');
    if (Object.keys(entry.values || {}).some(function (k) { return entry.values[k].trim(); })) extras.push('values');
    return 'there it is now ' + (entry.answer === 'yes' ? 'Yes' : entry.answer === 'no' ? 'No' : 'Not sure yet') +
      (extras.length ? ', with ' + extras.join(' and ') : '');
  }

  // The card's line when the file turns out to hold just what the card shows: the same change, made elsewhere.
  function hasIt(entry) { return entry ? 'The answers file has this answer now' : 'The answers file has no answer here now'; }

  // What was typed on a card while its question was off the site, as the file (or a conflict reply) keeps it.
  function typedOf(raw) {
    var kept = raw && typeof raw === 'object' && Array.isArray(raw.after_gone) ? raw.after_gone : [];
    return kept.filter(function (t) { return t && typeof t === 'object'; }).map(said);
  }

  function reflect(card) {
    var s = stateOf(card);
    var vals = Object.keys(s.values).map(function (k) { return s.values[k]; });
    card.setAttribute('data-answer', s.answer || '');
    card.setAttribute('data-note', s.note.trim() ? '1' : '0');
    var missing = s.answer === 'yes' && vals.some(function (v) { return !v.trim(); });
    if (missing) card.setAttribute('data-missing', ''); else card.removeAttribute('data-missing');
    haystack[s.key] = fixedText[s.key] + ' ' + norm(s.note) + ' ' + norm(vals.join(' '));
  }

  // The card's status line; `actions` adds a button for each {id, label, run}. A button that had focus keeps it.
  function mark(card, text, bad, actions) {
    var p = card.querySelector('.saved');
    if (!p) return;
    var had = p.contains(document.activeElement) ? document.activeElement.getAttribute('data-action') : null;
    // Only the card being worked on speaks: a read of the file can redraw dozens of lines at once, and the bar says
    // what matters about the others. Set before the text, so the change is not announced from elsewhere.
    p.setAttribute('aria-live', card === current || card.contains(document.activeElement) ? 'polite' : 'off');
    p.textContent = text;
    if (bad) p.setAttribute('data-bad', ''); else p.removeAttribute('data-bad');
    (actions || []).forEach(function (action) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'keep';
      b.setAttribute('data-action', action.id);
      b.textContent = action.label;
      b.addEventListener('click', action.run);
      p.appendChild(document.createTextNode(' '));
      p.appendChild(b);
    });
    if (had) {
      var same = p.querySelector('button[data-action="' + had + '"]');
      if (same) same.focus({ preventScroll: true }); else focusAnswer(card);
    }
  }

  function focusAnswer(card) {
    var radio = card.querySelector('input[type="radio"]:checked') || card.querySelector('input[type="radio"]');
    if (radio) radio.focus({ preventScroll: true });
  }

  // Whether the card says the file holds its answer back from export: something was typed on it while its
  // question was off the site. The block the page came with says so, or the status line (data-held).
  function heldShown(card) { return !!card.querySelector('.typed-after') || card.hasAttribute('data-held'); }

  function dropHeld(card) {
    var block = card.querySelector('.typed-after');
    if (block) {
      var had = block.contains(document.activeElement);
      block.remove();
      if (had) focusAnswer(card);
    }
    card.removeAttribute('data-held');
  }

  // Say `text` on the card (it may be empty), and whether the file holds the answer shown back (`held`);
  // `answered`: the file has an answer there, not just what was typed while the question was gone; `typed`: what
  // was typed then, in a few words each, so the founder sees what confirming would set aside.
  function markHeld(card, held, text, answered, typed) {
    if (!held) { dropHeld(card); mark(card, text); return; }
    card.setAttribute('data-held', '');
    var block = card.querySelector('.typed-after');
    var lead = text ? text + '. ' : '';
    if (block && (!answered || block.querySelector('button[data-confirm]'))) { mark(card, text); return; }  // it says so
    var list = typed && typed.length ? typed.slice(-3) : [];
    var what = list.length ? ' Typed then, not saved: ' + list.join('; ') +
      (typed.length > list.length ? ' (and ' + (typed.length - list.length) + ' earlier)' : '') + '.' : '';
    if (!answered) {
      mark(card, lead + 'Something was typed on this card while its question was off the site: nothing is applied ' +
        'until you answer it again.' + what);
      return;
    }
    mark(card, lead + 'This answer is held back until you confirm it' +
      (block ? '.' : ': something was typed on this card while its question was off the site.' + what), false,
      [{ id: 'confirm', label: 'Confirm the answer shown', run: function () { send(card); } }]);
  }

  function count() {
    var n = {}, done = {}, yes = 0, no = 0, notes = 0, missing = 0;
    cards.forEach(function (card) {
      var t = card.getAttribute('data-tier');
      var a = card.getAttribute('data-answer');
      n[t] = (n[t] || 0) + 1;
      if (a) done[t] = (done[t] || 0) + 1;
      if (a === 'yes') yes++;
      if (a === 'no') no++;
      if (card.getAttribute('data-note') === '1') notes++;
      if (card.hasAttribute('data-missing')) missing++;
    });
    var parts = TIERS.filter(function (t) { return n[t[0]]; }).map(function (t) {
      return t[1] + ' ' + (done[t[0]] || 0) + ' of ' + n[t[0]];
    });
    progressEl.textContent = parts.join(' · ') + ' answered · ' + yes + ' yes · ' + no + ' no · ' +
      notes + (notes === 1 ? ' note' : ' notes') +
      (missing ? ' · ' + missing + (missing === 1 ? ' yes needs' : ' yeses need') + ' values' : '');
    groups.forEach(function (g) {
      var cs = g.querySelectorAll('article.card');
      var label = g.querySelector('[data-gcount]');
      if (!cs.length || !label) return;
      var answered = 0;
      each(cs, function (c) { if (c.getAttribute('data-answer')) answered++; });
      label.textContent = '· ' + answered + ' of ' + cs.length + ' answered';
    });
  }

  // ---------------------------------------------------------------------
  // Saving
  // ---------------------------------------------------------------------

  function waiting() { return Object.keys(timers).length + Object.keys(busy).length; }

  // The cards whose last save failed, in page order.
  function failedKeys() {
    return Object.keys(failed).filter(function (k) { return byKey[k]; })
      .sort(function (a, b) { return order[a] - order[b]; });
  }

  function nameOf(key) {
    var n = byKey[key] && byKey[key].querySelector('.chead .n');
    return n ? n.textContent : 'An answer';
  }

  // Whether "Try saving again" sends this card: a failure that may pass now, or an answer the file lost.
  function canRetry(key) {
    var c = conflict[key];
    if (c) return c.entry === null && c.rev <= revOf(byKey[key]);
    return !stuck[key];
  }

  function setStatus() {
    if (READONLY) {
      retryBtn.hidden = true;
      if (showBtn) showBtn.hidden = true;
      say('Read-only: nothing on this page can be saved. See the top of the page.');
      statusEl.setAttribute('data-state', 'bad');
      return;
    }
    var bad = failedKeys();
    buttons(!bad.some(canRetry), !bad.length);
    if (bad.length) {
      var names = bad.map(nameOf);
      var list = names.length > 6 ? names.slice(0, 5).join(', ') + ' and ' + (names.length - 5) + ' more'
        : names.join(', ');
      say((bad.length === 1 ? names[0] + ' is not saved: '
        : bad.length + ' answers are not saved (' + list + '). First, ' + names[0] + ': ') + failed[bad[0]]);
      statusEl.setAttribute('data-state', 'bad');
    } else if (waiting()) {
      say('Saving…');
      statusEl.setAttribute('data-state', 'busy');
    } else {
      say(lastSaved ? 'All saved · ' + hhmm(lastSaved) : 'Nothing answered yet');
      statusEl.setAttribute('data-state', 'ok');
    }
  }

  // The bar's status is a live region: rewrite it only when it says something new.
  function say(text) { if (statusEl.textContent !== text) statusEl.textContent = text; }

  // Hide or show the bar's two buttons. One hidden while it has focus hands focus to the other if that is shown, or
  // else to the save status, so the keyboard isn't dropped on the page body. Both are set first, so focus moves once.
  function buttons(hideRetry, hideShow) {
    var had = document.activeElement;
    retryBtn.hidden = hideRetry;
    if (showBtn) showBtn.hidden = hideShow;
    if (!(had === retryBtn && hideRetry) && !(showBtn && had === showBtn && hideShow)) return;
    var to = [retryBtn, showBtn].filter(function (b) { return b && !b.hidden; })[0];
    if (!to) { statusEl.setAttribute('tabindex', '-1'); to = statusEl; }
    to.focus({ preventScroll: true });
  }

  // A field changed: save the card, unless it now holds just what the file has or what was last sent.
  function onEdit(card, delay) {
    var key = keyOf(card);
    edited[key] = true;
    reflect(card);
    count();
    if (!failed[key] && sig(stateOf(card)) === sentSig[key]) {
      if (timers[key]) { clearTimeout(timers[key]); delete timers[key]; setStatus(); }
      return;
    }
    schedule(card, delay);
  }

  function schedule(card, delay) {
    var key = keyOf(card);
    clearTimeout(timers[key]);
    timers[key] = setTimeout(function () { delete timers[key]; send(card); }, delay);
    setStatus();
  }

  // A save sent with keepalive still arrives if the page closes, but the browser allows only 64 KiB of such saves in
  // flight at once and refuses the rest outright, as if the server were down. So many saves at once ("Try saving
  // again" after a reset) go without it once that budget is used.
  var keptBytes = 0;
  function post(state) {
    var body = JSON.stringify(state);
    var size = new Blob([body]).size;
    var keep = keptBytes + size <= 60000;
    var sent = fetch('/__review__/answers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: body,
      cache: 'no-store',
      credentials: 'same-origin',
      keepalive: keep
    });
    if (keep) {
      keptBytes += size;
      var done = false;
      var release = function () { if (!done) { done = true; keptBytes -= size; } };
      // Counted until its reply has fully arrived, as the browser counts it.
      sent.then(function (r) { return r.clone().arrayBuffer(); }).then(release, release);
    }
    return sent;
  }

  function send(card) {
    var key = keyOf(card);
    if (timers[key]) { clearTimeout(timers[key]); delete timers[key]; }
    if (busy[key]) { again[key] = true; setStatus(); return; }
    busy[key] = true;
    delete again[key];
    setStatus();
    var state = stateOf(card);
    if (fileWas[key]) state.was = fileWas[key];
    var sent = canon(state);
    inflight[key] = sent;
    sentSig[key] = sig(state);
    post(state).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok || !j.ok) {
          var err = new Error(j.error || ('the preview server answered ' + r.status + '.'));
          err.reply = j;
          err.status = r.status;
          throw err;
        }
        return j;
      });
    }).then(function (j) {
      repliedAt[key] = ++replies;
      delete failed[key];
      delete stuck[key];
      delete keptBy[key];
      delete conflict[key];
      if (typeof j.rev === 'number') card.setAttribute('data-rev', String(j.rev));
      fileWas[key] = sent;
      lastSaved = j.saved || lastSaved;
      dropHeld(card);      // a saved answer replaces what the file held back
      mark(card, 'Saved ' + hhmm(j.saved));
      if (channel) { try { channel.postMessage({ key: key, rev: j.rev }); } catch (e) { /* the other tabs read on return */ } }
    }).catch(function (err) {
      repliedAt[key] = ++replies;
      var reply = (err && err.reply) || {};
      if (reply.conflict && typeof reply.rev === 'number') {
        delete stuck[key];
        delete keptBy[key];
        if (typeof reply.updated === 'string' && reply.updated > lastSaved) lastSaved = reply.updated;
        var theirs = 'entry' in reply ? pub(reply.entry) : undefined;
        if (theirs !== undefined && sig(shownFor(card, theirs)) === sig(stateOf(card))) {
          // The file already has just what this card shows: the same change, made in another tab or window.
          adopt(card, reply.rev, theirs);
          delete conflict[key];
          delete failed[key];
          markHeld(card, !!reply.held, hasIt(theirs), !!theirs, typedOf(reply));
          return;
        }
        conflict[key] = { rev: reply.rev, entry: theirs, held: !!reply.held, typed: typedOf(reply) };
        showConflict(card);
        return;
      }
      var msg = err instanceof TypeError ? 'the preview server isn’t answering. Is it still running?'
        : (err && err.message) || 'unknown error.';
      msg = msg.replace(/^(Not saved|Nothing was saved):\s*/, '');
      delete conflict[key];
      failed[key] = msg;
      // Sending it again can't help: the page needs a reload, or the card a change (a value the site can't use).
      if (reply.reload || err.status === 400) stuck[key] = true; else delete stuck[key];
      if (reply.kept) keptBy[key] = true; else delete keptBy[key];
      mark(card, 'Not saved: ' + msg, true);
    }).then(function () {
      delete busy[key];
      delete inflight[key];
      // A change made meanwhile goes too, even after a conflict: the server then refuses it, but logs it.
      if (again[key]) send(card);
      setStatus();
    });
  }

  // The file has another answer than this page for the card: say what, and offer to use it or replace it.
  function showConflict(card) {
    var key = keyOf(card);
    var c = conflict[key];
    var none = c.entry === null;     // the file has no answer there: "use" it clears the card
    var use = { id: 'use-saved', label: none ? 'Clear this card, as the file has no answer' : 'Use the saved one',
      run: function () { useSaved(card); } };
    var replace = { id: 'replace', label: none ? 'Save this page’s answer and note' : 'Replace it with this page’s answer and note',
      run: function () { keepMine(card); } };
    if (c.entry === undefined) {
      // A server that doesn't say what it has (one started before this page's script changed).
      failed[key] = CHANGED + '.';
      mark(card, 'Not saved: ' + CHANGED + '. Reload the page to see the saved answer, or replace it with this ' +
        'page’s.', true, [replace]);
    } else if (c.rev <= revOf(card)) {
      // Not a newer revision: the file went back, or holds another answer at this one.
      failed[key] = RESET + (c.entry ? ', and has another answer for it.' : ', and no longer has this answer.');
      mark(card, 'Not saved: ' + RESET + '. It has: ' + said(c.entry) + '.', true, [use, replace]);
    } else {
      failed[key] = CHANGED + '; ' + told(c.entry) + '.';
      mark(card, 'Not saved: ' + CHANGED + '. Saved there: ' + said(c.entry) + '.', true, [use, replace]);
    }
  }

  // After a conflict: save this page's answer over the one in the file.
  function keepMine(card, quiet) {
    var key = keyOf(card);
    var c = conflict[key];
    if (!c || busy[key]) return;
    card.setAttribute('data-rev', String(c.rev));
    if (c.entry === undefined) delete fileWas[key]; else fileWas[key] = canon(c.entry);
    delete conflict[key];
    send(card);
    if (!quiet) focusAnswer(card);
  }

  // After a conflict: show the answer in the file on this card, and drop this page's.
  function useSaved(card) {
    var key = keyOf(card);
    var c = conflict[key];
    if (!c || c.entry === undefined || busy[key]) return;
    if (timers[key]) { clearTimeout(timers[key]); delete timers[key]; }
    take(card, c.rev, c.entry);
    delete conflict[key];
    delete failed[key];
    delete stuck[key];
    delete again[key];
    markHeld(card, c.held, 'Showing the saved answer', !!c.entry, c.typed);
    count();
    setStatus();
    focusAnswer(card);
  }

  // Show the file's answer and revision on the card, as what the file holds.
  function take(card, rev, entry) {
    fill(card, entry);
    reflect(card);
    adopt(card, rev, entry);
  }

  // The file holds `entry` at `rev`, and the card shows it already (or now): save on that from here on. The fields
  // are left alone, so nothing being typed is disturbed.
  function adopt(card, rev, entry) {
    var key = keyOf(card);
    card.setAttribute('data-rev', String(rev));
    fileWas[key] = canon(entry);
    sentSig[key] = sig(stateOf(card));
  }

  function flushAll(e) {
    Object.keys(timers).forEach(function (k) { if (byKey[k]) send(byKey[k]); });
    if (!e || e.type !== 'pagehide') return;
    // The page is going, so a change waiting behind a save in flight would never be sent. Send it now, as if that
    // save were taken: with the revision it would make and the answer it sends. If that save is refused, or the
    // file changed meanwhile, the server refuses this one too, and logs it.
    Object.keys(busy).forEach(function (k) {
      var card = byKey[k];
      if (!card || !again[k] || !inflight[k]) return;
      var s = stateOf(card);
      if (sig(s) === sentSig[k]) return;
      s.base = revOf(card) + 1;
      s.was = inflight[k];
      sentSig[k] = sig(s);
      delete again[k];
      post(s).catch(function () { /* the page is gone */ });
    });
  }

  // Read the file again, and bring each card without a change of its own pending into line with it. Asked while a
  // read is under way, it reads once more after it: that read may have left before the change it was asked for.
  var refreshing = false;
  var refreshAgain = false;
  function refresh() {
    if (READONLY) return;
    if (refreshing) { refreshAgain = true; return; }
    refreshing = true;
    var asked = replies;
    fetch('/__review__/answers.json', { cache: 'no-store', credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (state) {
        if (!state || !state.answers || typeof state.answers !== 'object') return;
        var revs = state.revs && typeof state.revs === 'object' ? state.revs : {};
        var changed = 0;
        cards.forEach(function (card) {
          if (bringUp(card, state.answers[keyOf(card)], Number(revs[keyOf(card)]) || 0, asked)) changed++;
        });
        if (typeof state.updated === 'string' && state.updated > lastSaved) lastSaved = state.updated;
        if (changed) { count(); applyFilter(true); }
        setStatus();
      })
      .catch(function () { /* a server that is down shows up on the next save */ })
      .then(function () {
        refreshing = false;
        if (refreshAgain) { refreshAgain = false; refresh(); }
      });
  }

  // Coming back into view: read the file now, and once more when a save the other tab or window sent as it left view,
  // or at the end of its typing pause, has had time to land. A read made at once can come before it.
  var lateRead;
  function cameBack() {
    refresh();
    clearTimeout(lateRead);
    lateRead = setTimeout(refresh, TYPE_DELAY + 1000);
  }

  // One card against the file's answer (`raw`, at revision `rev`). True if the card changed.
  function bringUp(card, raw, rev, asked) {
    var key = keyOf(card);
    // A save of the card waiting or in flight, or answered after this read was sent: the read may be older.
    if (timers[key] || busy[key] || (repliedAt[key] || 0) > asked) return false;
    var entry = pub(raw);
    var held = !!(raw && typeof raw === 'object' && raw.after_gone);
    var typed = typedOf(raw);
    var theirs = sig(shownFor(card, entry));
    var mine = sig(stateOf(card));
    var c = conflict[key];
    if (c) {
      if (theirs === mine) {
        // Settled elsewhere: the file has just what this card shows.
        adopt(card, rev, entry);
        delete conflict[key];
        delete failed[key];
        markHeld(card, held, hasIt(entry), !!entry, typed);
        return true;
      }
      if (c.entry !== undefined && rev === c.rev && theirs === sig(shownFor(card, c.entry)) && held === c.held) return false;
      conflict[key] = { rev: rev, entry: entry, held: held, typed: typed };
      showConflict(card);
      return true;
    }
    if (failed[key]) return false;    // a save of its own that didn't go: its next try finds out
    var at = revOf(card);
    if (rev === at && theirs === sig(shownFor(card, fileWas[key]))) {
      if (held !== heldShown(card)) markHeld(card, held, '', !!entry, typed);   // typed on in a tab with the question gone
      return false;
    }
    if (rev > at) {
      take(card, rev, entry);
      markHeld(card, held, 'Updated from another tab or window', !!entry, typed);
      return true;
    }
    if (theirs === mine) {
      // The file went back, but to this same answer: nothing to say, but save on its revision from now on.
      adopt(card, rev, entry);
      if (held !== heldShown(card)) markHeld(card, held, '', !!entry, typed);
      return false;
    }
    // The file went back, or holds another answer at this revision: it was reset or restored. Keep this page's
    // answer on the card, not saved, and let the founder choose.
    conflict[key] = { rev: rev, entry: entry, held: held, typed: typed };
    showConflict(card);
    return true;
  }

  // A browser that refills form fields on Back or Forward would show answers the file doesn't have:
  // put back what the server sent on every card whose fields the page has not changed.
  function restoreSent() {
    var touched = 0;
    cards.forEach(function (card) {
      if (edited[keyOf(card)]) return;
      var changed = false;
      each(card.querySelectorAll('input[type="radio"]'), function (r) {
        if (r.checked !== r.defaultChecked) { r.checked = r.defaultChecked; changed = true; }
      });
      each(card.querySelectorAll('textarea, input[data-ph]'), function (f) {
        if (f.value !== f.defaultValue) { f.value = f.defaultValue; changed = true; }
      });
      if (changed) { reflect(card); sentSig[keyOf(card)] = sig(stateOf(card)); touched++; }
    });
    if (touched) { count(); applyFilter(); }
  }

  // ---------------------------------------------------------------------
  // Filters, search, next unanswered
  // ---------------------------------------------------------------------

  function matches(card) {
    var t = card.getAttribute('data-tier');
    var a = card.getAttribute('data-answer');
    var ok = filter === 'all' || filter === t || (filter === 'open' && !a) ||
      ((filter === 'yes' || filter === 'no') && filter === a) ||
      (filter === 'note' && card.getAttribute('data-note') === '1');
    if (ok && words.length) {
      var h = haystack[keyOf(card)];
      ok = words.every(function (w) { return h.indexOf(w) >= 0; });
    }
    return ok;
  }

  // Show the cards that match. `soft` (a refresh, not the founder's own choice) never hides a card being
  // worked on: it leaves when the founder next picks a filter or searches.
  function applyFilter(soft) {
    cards.forEach(function (card) {
      var keep = soft && !card.hidden && (card === current || card.contains(document.activeElement) ||
        pending(keyOf(card)));
      card.hidden = !(matches(card) || keep);
    });
    var everything = filter === 'all' && !words.length;
    extras.forEach(function (x) { x.hidden = !everything; });
    updateShown();
  }

  function updateShown() {
    var shown = 0;
    cards.forEach(function (card) { if (!card.hidden) shown++; });
    groups.forEach(function (g) {
      var cs = g.querySelectorAll('article.card');
      if (!cs.length) return;
      g.hidden = !Array.prototype.some.call(cs, function (c) { return !c.hidden; });
    });
    emptyEl.hidden = shown > 0;
    shownEl.textContent = shown === cards.length ? cards.length + ' questions'
      : 'Showing ' + shown + ' of ' + cards.length + ' questions';
  }

  function barBottom() { return bar && getComputedStyle(bar).position === 'sticky' ? bar.getBoundingClientRect().bottom : 0; }

  function nextOpen() {
    var open = cards.filter(function (c) { return !c.hidden && !c.getAttribute('data-answer'); });
    if (!open.length) {
      shownEl.textContent = 'Every question shown here has an answer.';
      return;
    }
    var target;
    if (current && !current.hidden) {
      // In page order from the card worked on last, round to the top again after the last one.
      var from = order[keyOf(current)];
      target = open.filter(function (c) { return order[keyOf(c)] > from; })[0] || open[0];
    } else {
      var line = barBottom() + 40;
      target = open.filter(function (c) { return c.getBoundingClientRect().top > line; })[0] || open[0];
    }
    current = target;
    target.scrollIntoView({ block: 'start', behavior: 'smooth' });
    focusAnswer(target);
  }

  // The bar's "Show it": go to a card that isn't saved, even if a filter hides it. Pressed again while still on
  // that card, it goes on to the next one, round to the first after the last.
  function showFailed() {
    var bad = failedKeys();
    if (!bad.length) return;
    var from = shownLast && failed[shownLast] && current === byKey[shownLast] ? order[shownLast] : -1;
    var key = bad.filter(function (k) { return order[k] > from; })[0] || bad[0];
    var card = byKey[key];
    shownLast = key;
    if (card.hidden) { card.hidden = false; updateShown(); }
    current = card;
    card.scrollIntoView({ block: 'start', behavior: 'smooth' });
    // The line that says why, not its first button: that button may drop this page's answer, and a second Enter
    // (or a held key) would press it unread. A screen reader reads the line; Tab goes on to its buttons.
    var line = card.querySelector('.saved');
    if (line && line.querySelector('button')) {
      line.setAttribute('tabindex', '-1');
      line.focus({ preventScroll: true });
    } else focusAnswer(card);
  }

  function measureBar() {
    if (!bar) return;
    var sticky = getComputedStyle(bar).position === 'sticky';
    document.documentElement.style.setProperty('--bar-h', (sticky ? Math.round(bar.offsetHeight) : 0) + 'px');
  }

  // ---------------------------------------------------------------------
  // Wiring
  // ---------------------------------------------------------------------

  cards.forEach(function (card, i) {
    var key = keyOf(card);
    byKey[key] = card;
    order[key] = i;
    var copy = card.cloneNode(true);
    each(copy.querySelectorAll(HELP), function (e) { e.remove(); });
    each(copy.querySelectorAll('textarea'), function (t) { t.textContent = ''; });
    fixedText[key] = norm(copy.textContent);
    reflect(card);
    sentSig[key] = sig(stateOf(card));
    fileWas[key] = canon(defaultsOf(card));
    if (READONLY) return;
    card.addEventListener('change', function (e) {
      var t = e.target;
      current = card;     // a click does not focus a radio in every browser (Safari)
      if (t.type === 'radio' || t.tagName === 'TEXTAREA' || t.hasAttribute('data-ph')) onEdit(card, 0);
    });
    card.addEventListener('input', function (e) {
      var t = e.target;
      if (t.tagName === 'TEXTAREA' || t.hasAttribute('data-ph')) onEdit(card, TYPE_DELAY);
    });
    card.addEventListener('pointerdown', function () { current = card; });
    var confirmBtn = card.querySelector('button[data-confirm]');
    if (confirmBtn) confirmBtn.addEventListener('click', function () { send(card); });
  });

  document.addEventListener('focusin', function (e) {
    var c = e.target && e.target.closest ? e.target.closest('article.card') : null;
    if (c) current = c;
  });
  window.addEventListener('hashchange', function () {
    var m = /^#k-(.+)$/.exec(location.hash);
    if (m && byKey[m[1]]) current = byKey[m[1]];
  });

  filterBtns.forEach(function (b) {
    b.addEventListener('click', function () {
      filter = b.getAttribute('data-filter');
      filterBtns.forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      applyFilter();
    });
  });

  var searchTimer;
  searchEl.addEventListener('input', function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
      words = norm(searchEl.value).split(' ').filter(Boolean);
      applyFilter();
    }, 120);
  });

  nextBtn.addEventListener('click', nextOpen);
  if (showBtn) showBtn.addEventListener('click', showFailed);
  // Every card whose save may pass now, and every answer the file lost (saved back, as "Replace" would).
  retryBtn.addEventListener('click', function () {
    failedKeys().forEach(function (k) {
      if (!canRetry(k)) return;
      if (k in conflict) keepMine(byKey[k], true); else send(byKey[k]);
    });
  });

  if (!READONLY && channel) {
    var heard;
    channel.onmessage = function () { clearTimeout(heard); heard = setTimeout(refresh, 150); };
  }
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') flushAll(); else cameBack();
  });
  window.addEventListener('focus', cameBack);
  window.addEventListener('pageshow', function (e) {
    if (e.persisted) cameBack(); else restoreSent();
  });
  window.addEventListener('pagehide', flushAll);
  // A failure the server kept (typed on a question that has gone) loses nothing on a reload, which its card asks for.
  window.addEventListener('beforeunload', function (e) {
    if (waiting() || Object.keys(failed).some(function (k) { return !keptBy[k]; })) {
      flushAll();
      e.preventDefault();
      e.returnValue = '';
    }
  });
  window.addEventListener('resize', measureBar);
  if (bar && window.ResizeObserver) new ResizeObserver(measureBar).observe(bar);

  count();
  applyFilter();
  setStatus();
  measureBar();
})();
