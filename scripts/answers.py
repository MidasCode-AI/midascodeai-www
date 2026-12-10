#!/usr/bin/env python3
"""The founder's answers to the claims, captured in the browser.

The preview server (scripts/preview.py) serves /__review__/answer: one page with
every decision on the site (claims.py groups the claims by question), each with
Yes, No and Not sure yet, a note, and a field for each [placeholder] a yes needs.
Every change is saved at once, through POST /__review__/answers, to
.review/answers.json in the repository. Git ignores .review/, so answers are
never committed or published. An answers file anywhere else in the repository
is refused (location_problem); one outside the repository is allowed.
.review/answers-log.jsonl keeps every change, oldest first, and every save the
server refused, so nothing typed is lost (if even the log can't be written, the
page says so). What is typed on a question that has left the site is also kept
in answers.json, apart from the answer, and never counts as one.

Each answer has a revision. The page sends the revision it last saw and the
answer it believes the file holds there, and a save from an out-of-date page
(another tab, another preview server, a file reset or restored since) is
refused instead of overwriting the newer answer; the card then shows the saved
answer and offers to use it, or to replace it with its own.

If .review/decision-sheet.md exists (the founder's decision sheet, which also
stays out of git), the page shows its notes under each decision, matched by
key: its "Start here" list, the notes on each group of core decisions and on
each subsection, the notes on placeholder values, and its policy questions,
which are answered like decisions. A line `<!-- decisions: N SHA -->` in the
sheet records the register it was written for (`fingerprint` prints it). When
the site has changed since, or a D-number the sheet pairs with a key no longer
matches, D-numbers in the notes are not linked; keys always are.

Nothing here edits the site. Applying the answers is a separate step:

  python3 scripts/answers.py show
      Every answer, grouped: yes, no, held back (a note to read, or values
      missing or unusable), and answers to questions no longer on the site.
  python3 scripts/answers.py export [OUT.json]
      Writes the yes and no answers in the format `scripts/claims.py apply`
      reads, to .review/apply.json unless OUT.json is given. An answer with a
      note is held back, because a note can change what the answer means; so
      is a yes whose values are missing or unusable.
  python3 scripts/answers.py fingerprint
      Prints the line that dates a decision sheet to the current register.

  --answers FILE   (any command) another answers file, in .review/ or outside
                   the repository

Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import hashlib
import html
import json
import os
import re
import sys
import threading
from pathlib import Path

sys.dont_write_bytecode = True  # keep scripts/ free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sitelib  # noqa: E402
import claims  # noqa: E402

ROOT = sitelib.REPO_ROOT
STATE_DIR = ROOT / '.review'
ANSWERS_PATH = STATE_DIR / 'answers.json'
SHEET_PATH = STATE_DIR / 'decision-sheet.md'
FORMAT = 'midascode-answers/1'
ABOUT = ('The founder’s answers to the claims on midascode.ai, saved by the answer page of the local preview '
         '(/__review__/answer). It quotes unconfirmed claims and private notes, so it is kept in .review/, which '
         'git ignores, or outside the repository, and is never committed or published. '
         '`python3 scripts/answers.py export` turns the yes and no answers into input for '
         '`scripts/claims.py apply`; answers with a note are read first.')
KEY_RE = re.compile(r'^(?:[0-9a-f]{8}|policy-[0-9a-f]{8})$')
ANSWER_VALUES = ('yes', 'no')
MAX_NOTE = 4000
MAX_VALUE = 300
MAX_QUESTION = 1000
MAX_BODY = 64 * 1024

_thread_lock = threading.Lock()


class AnswerError(ValueError):
    """A save the server refuses; the message is shown on the page. 409: the page or the file is out of date."""

    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.status = status
        self.extra = extra


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


def esc(text):
    return html.escape(str(text), quote=True)


def _place(target):
    """'review' (a file in .review/ or below), 'repo' (anywhere else in the repository) or 'outside'.

    `target` is a resolved path. Folders are compared by identity, not by spelling: the Mac's disk ignores
    letter case, so ~/My-Websites/… is the repository even though the text differs from ROOT's.
    """
    for anc in (target, *target.parents):
        try:
            if not os.path.samefile(anc, ROOT):
                continue
        except OSError:              # a folder not made yet
            continue
        rest = target.relative_to(anc).parts
        # The file must sit below .review/, so its log, lock and temporary file do too. Git here ignores case
        # (core.ignorecase), as the disk does, so .Review/ is ignored as well.
        inside = len(rest) >= 2 and rest[0].casefold() == STATE_DIR.name.casefold()
        return 'review' if inside else 'repo'
    return 'outside'


def location_problem(path):
    """Why answers may not be kept at `path`, or None. Git ignores .review/ and nothing else in the repository."""
    try:
        given = Path(path).expanduser()
        target = given.resolve()
        place = _place(target)
        # The name as given, its folder resolved: a link there is itself a file in the repository, which git does not
        # ignore.
        named = _place(given.absolute().parent.resolve() / given.name) if given.name else place
        is_dir = target.is_dir()
    except (OSError, RuntimeError, ValueError) as exc:
        return f'{path} can’t be resolved: {exc}'
    if is_dir:
        return f'{path} is a folder. Name the answers file itself, such as .review/answers.json.'
    if place == 'repo':
        return (f'{_rel(target)} is in the repository but outside .review/, so git would not ignore it and the '
                'preview would serve it. Keep answers in .review/ or outside the repository.')
    if named == 'repo':
        return (f'{path} is a link in the repository outside .review/, and git does not ignore it. Name the '
                'answers file itself, in .review/ or outside the repository.')
    return None


def where_kept(path):
    """How the page describes the answers file's place, or None if it may not be used."""
    if location_problem(path):
        return None
    if _place(Path(path).expanduser().resolve()) == 'review':
        return 'which git ignores, so your answers are never committed or published'
    return 'outside the repository, so git never sees it'


def order_fingerprint(site):
    """The number of decisions and a hash of their keys in order: D-numbers hold while it does."""
    keys = [d.key for d in site.decisions]
    return len(keys), hashlib.sha1(','.join(keys).encode('ascii')).hexdigest()[:12]


def fingerprint_line(site):
    n, digest = order_fingerprint(site)
    return f'<!-- decisions: {n} {digest} -->'


# ---------------------------------------------------------------------------
# The answers file
# ---------------------------------------------------------------------------

class Store:
    """.review/answers.json: the current answer to each question, keyed by decision key, and its revision."""

    def __init__(self, path=None):
        # Resolved once, so a link is written through, and the log, lock and temporary file sit beside the real
        # file: where location_problem looked.
        self.path = (Path(path).expanduser() if path else ANSWERS_PATH).resolve()

    @property
    def log_path(self):
        return self.path.with_name(self.path.stem + '-log.jsonl')

    def empty(self):
        return {'format': FORMAT, 'about': ABOUT, 'updated': None, 'answers': {}, 'revs': {}}

    def load(self):
        """The file's content; a fresh one if there is no file. Raises ValueError if it can't be read."""
        try:
            text = self.path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return self.empty()
        except (OSError, UnicodeDecodeError) as exc:
            raise ValueError(f'{self.path.name} could not be read: {getattr(exc, "strerror", None) or exc}') from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f'{self.path.name} is not valid JSON (line {exc.lineno}): {exc.msg}') from exc
        if not isinstance(data, dict) or not isinstance(data.get('answers'), dict):
            raise ValueError(f'{self.path.name} is not an answers file: it has no "answers" object')
        if not isinstance(data.get('revs'), dict):
            data['revs'] = {}
        return data

    @contextlib.contextmanager
    def locked(self):
        """One writer at a time, across threads and across preview servers."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _thread_lock:
            with open(self.path.with_name(self.path.name + '.lock'), 'a', encoding='utf-8') as fh:
                fcntl.flock(fh, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fh, fcntl.LOCK_UN)

    def write(self, data):
        tmp = self.path.with_name(self.path.name + '.tmp')
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=1) + '\n')
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def append_log(self, entry):
        with open(self.log_path, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + '\n')


def rev_of(state, key):
    """The revision of a key's answer: how many times it has been saved. Kept when an answer is cleared."""
    value = (state.get('revs') or {}).get(key, 0)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


# ---------------------------------------------------------------------------
# The decision sheet (optional): notes by key, groups, Start here, policy questions
# ---------------------------------------------------------------------------

BLOCK_HEADER = re.compile(r'^\*\*(D\d+)\*\* · `([0-9a-f]{8})` · (.+)$')
LABEL = re.compile(r' · \*([^*]+)\*$')
LIST_ITEM = re.compile(r'^(\s*)(-|\d+\.)\s+(.*)$')
POLICY_ITEM = re.compile(r'^\d+\.\s+\*\*(.+?)\*\*\s*(.*)$')
POLICY_NONE = re.compile(r'^none\b', re.IGNORECASE)
PAIR = re.compile(r'\bD(\d+)\b\**\s*(?:·\s*)?`([0-9a-f]{8})`')
FINGERPRINT = re.compile(r'^<!--\s*decisions:\s*(\d+)\s+([0-9a-f]{12})\s*-->$')
KEY_IN = re.compile(r'`([0-9a-f]{8})`')
DELIMITER_ROW = re.compile(r'\|?[\s:|-]+\|?')
# What each ## section is, by the start of its title (case is ignored); any other section may hold decision blocks.
SECTION_KINDS = (('core decisions', 'core'), ('start here', 'start'), ('founder notes', 'notes'),
                 ('policy questions', 'policy'), ('placeholder values', 'values'))
# A section of no kind, with no decision blocks, whose title has one of these words was probably meant as that
# kind (renamed, say); the page says it isn't shown rather than dropping it silently.
SECTION_HINTS = ((re.compile(r'\bstart'), 'Start here'), (re.compile(r'\bcore\b'), 'Core decisions'),
                 (re.compile(r'\b(?:founder|notes?)\b'), 'Founder notes'), (re.compile(r'\bpolic'), 'Policy questions'),
                 (re.compile(r'\b(?:placeholders?|values?)\b'), 'Placeholder values'))


def policy_key(question):
    return 'policy-' + hashlib.sha1(claims.collapse(question).encode('utf-8')).hexdigest()[:8]


def _section_kind(title):
    title = title.lower()
    return next((kind for prefix, kind in SECTION_KINDS if title.startswith(prefix)), None)


def _cells(row):
    """A markdown table row's cells. A pipe written as \\| stays in its cell."""
    return [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', row.strip().strip('|'))]


class Sheet:
    """What the answer page uses from the founder's decision sheet (markdown)."""

    def __init__(self, text, path=None):
        self.path = path
        self.title = ''
        self.fingerprint = None   # (n, digest) from <!-- decisions: N DIGEST -->
        self.blocks = {}          # key -> {'id', 'lines', 'label', 'subs'}
        self.groups = []          # core groups: {'title', 'items': [('note', lines) | ('key', key)]}
        self.start_here = []
        self.founder_notes = []
        self.policy = []          # {'key', 'n', 'question', 'lines'}
        self.policy_items = []    # [('note', lines) | ('q', policy)], in sheet order
        self.values_lines = []    # the section on placeholder values
        self.value_notes = {}     # key -> [notes on its values], from that section's table
        self.unread = []          # (title, the section it was probably meant as) for sections the page can't show
        self.kinds = set()        # the kinds of section the sheet has
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        self.pairs = {(f'D{n}', key) for n, key in PAIR.findall(text)}   # every ('D12', key) the sheet writes
        self._parse(text.split('\n'))
        self._parse_values()
        # A policy section with no questions that starts a line with "None" has dropped them on purpose.
        self.policy_none = ('policy' in self.kinds and not self.policy and
                            any(POLICY_NONE.match(ln.strip()) for kind, note in self.policy_items if kind == 'note'
                                for ln in note))

    @classmethod
    def read(cls, path):
        """(sheet, None); (None, None) if there is no sheet; (None, why) if it can't be read."""
        path = Path(path)
        try:
            text = path.read_text(encoding='utf-8')
        except (FileNotFoundError, NotADirectoryError):
            return None, None
        except IsADirectoryError:
            return None, f'{path.name} is a folder'
        except UnicodeDecodeError as exc:
            return None, f'{path.name} is not UTF-8 text ({exc.reason} at byte {exc.start})'
        except OSError as exc:
            return None, f'{path.name} can’t be read: {exc.strerror or exc}'
        return cls(text, path), None

    @classmethod
    def load(cls, path):
        return cls.read(path)[0]

    def _parse(self, lines):
        kind = None                # the kind of the current ## section
        group = None               # the current core group (### in the core section)
        sub = None                 # the current ### subsection elsewhere: its notes go on each of its decisions
        block = note = None        # the decision block being read; a note between blocks
        policy_q = policy_note = None
        prev_blank = True
        in_comment = False
        other = None               # a section of no kind: [title, how many decision blocks it holds]

        def end_section():
            if other and not other[1]:
                low = other[0].lower()
                meant = next((name for word, name in SECTION_HINTS if word.search(low)), None)
                if meant:
                    self.unread.append((other[0], meant))

        for raw in lines:
            line = raw.rstrip()
            stripped = line.strip()
            blank = not stripped
            if in_comment or stripped.startswith('<!--'):
                fp = FINGERPRINT.match(stripped)
                if fp:
                    self.fingerprint = (int(fp.group(1)), fp.group(2))
                in_comment = '-->' not in stripped
                continue
            if line.startswith('# ') and not self.title:
                self.title = line[2:].strip()
                prev_blank = True
                continue
            if line.startswith('## '):
                end_section()
                kind = _section_kind(line[3:].strip())
                if kind:
                    self.kinds.add(kind)
                other = None if kind else [line[3:].strip(), 0]
                group = sub = block = note = policy_q = policy_note = None
                prev_blank = True
                continue
            if line.startswith('### ') or stripped == '---':
                block = note = None
                if line.startswith('### '):
                    title = line[4:].strip()
                    group = sub = None
                    if kind == 'core':
                        group = {'title': title, 'items': []}
                        self.groups.append(group)
                    elif kind == 'start':
                        self.start_here.append('#### ' + title)
                    elif kind == 'notes':
                        self.founder_notes.append('#### ' + title)
                    elif kind == 'policy':
                        policy_q, policy_note = None, ['#### ' + title]
                        self.policy_items.append(('note', policy_note))
                    elif kind == 'values':
                        self.values_lines.append('#### ' + title)
                    else:
                        sub = {'title': title, 'lines': []}
                elif kind == 'policy':
                    policy_q = policy_note = None
                prev_blank = True
                continue
            m = BLOCK_HEADER.match(line)
            if m:
                did, key, rest = m.groups()
                if other:
                    other[1] += 1
                label = LABEL.search(rest)
                block = self.blocks.get(key)
                if block is None:      # a decision the sheet lists twice gets both blocks' notes
                    block = {'id': did, 'lines': [], 'label': label.group(1) if label else '', 'subs': []}
                    self.blocks[key] = block
                else:
                    block['lines'].append('')
                if sub is not None and not any(s is sub for s in block['subs']):
                    block['subs'].append(sub)
                note = None
                if group is not None and ('key', key) not in group['items']:
                    group['items'].append(('key', key))
                prev_blank = False
                continue
            if block is not None:
                # A block is its bullets and their indented lines; a paragraph at the margin after a
                # blank line is a note for the group or subsection, not for the decision above it.
                if not blank and prev_blank and not raw[:1].isspace() and not LIST_ITEM.match(line):
                    block = None
                else:
                    block['lines'].append(line)
                    prev_blank = blank
                    continue
            if kind == 'core':
                if group is not None:
                    if note is None:
                        if blank:
                            prev_blank = True
                            continue
                        note = []
                        group['items'].append(('note', note))
                    note.append(line)
            elif kind == 'start':
                self.start_here.append(line)
            elif kind == 'notes':
                self.founder_notes.append(line)
            elif kind == 'policy':
                pm = POLICY_ITEM.match(line)
                if pm:
                    question = pm.group(1).strip()
                    policy_q = {'key': policy_key(question), 'n': len(self.policy) + 1,
                                'question': question, 'lines': [pm.group(2)] if pm.group(2) else []}
                    self.policy.append(policy_q)
                    self.policy_items.append(('q', policy_q))
                    policy_note = None
                elif policy_q is not None and (blank or raw[:1].isspace() or not prev_blank):
                    policy_q['lines'].append(line)
                else:                  # margin text after a blank line: a note before the next question
                    policy_q = None
                    if policy_note is None:
                        if blank:
                            prev_blank = True
                            continue
                        policy_note = []
                        self.policy_items.append(('note', policy_note))
                    policy_note.append(line)
            elif kind == 'values':
                self.values_lines.append(line)
            elif sub is not None and (sub['lines'] or not blank):
                sub['lines'].append(line)
            prev_blank = blank
        end_section()

    def _parse_values(self):
        """Each row of the placeholder table that names a decision by key: its note goes on that card."""
        rows = [ln for ln in self.values_lines if ln.lstrip().startswith('|')]
        if len(rows) < 2:
            return
        head = [c.lower() for c in _cells(rows[0])]
        dcol = next((i for i, c in enumerate(head) if c.startswith('decision')), None)
        ncol = next((i for i, c in enumerate(head) if c.startswith('note')), None)
        body = rows[2:] if DELIMITER_ROW.fullmatch(rows[1].strip()) else rows[1:]
        for row in body:
            cells = _cells(row)
            src = cells[dcol] if dcol is not None and dcol < len(cells) else row
            text = cells[ncol] if ncol is not None and ncol < len(cells) else ''
            if text:
                for key in KEY_IN.findall(src):
                    self.value_notes.setdefault(key, []).append(text)

    def stale(self, site):
        """True if the sheet's D-numbers can't be trusted on the site as it is now."""
        if self.fingerprint and self.fingerprint != order_fingerprint(site):
            return True
        return any(key in site.by_key and site.by_key[key].id != did for did, key in self.pairs)


# ---------------------------------------------------------------------------
# A small markdown renderer for the sheet's notes (everything escaped first)
# ---------------------------------------------------------------------------

class Linker:
    """Inline markdown: `code`, **bold**, *em*; decision keys and, when the sheet is current, D-numbers link to cards."""

    def __init__(self, keys, ids):
        self.keys = keys    # set of keys with a card on the page
        self.ids = ids      # 'D4' -> key, or {} when the sheet's numbers can't be trusted

    def __call__(self, text):
        out = []
        for part in re.split(r'(`[^`]+`)', text):
            if len(part) > 1 and part.startswith('`') and part.endswith('`'):
                code = part[1:-1]
                if code in self.keys:
                    out.append(f'<a href="#k-{esc(code)}"><code>{esc(code)}</code></a>')
                else:
                    out.append(f'<code>{esc(code)}</code>')
                continue
            s = esc(part)
            if self.ids:
                s = re.sub(r'\bD(\d+)\b', lambda m: (f'<a href="#k-{self.ids[m.group(0)]}">{m.group(0)}</a>'
                                                     if m.group(0) in self.ids else m.group(0)), s)
            s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
            s = re.sub(r'(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])', r'<em>\1</em>', s)
            out.append(s)
        return ''.join(out)


def _table(rows, inline):
    if len(rows) > 1 and DELIMITER_ROW.fullmatch(rows[1].strip()):
        head, rest = _cells(rows[0]), rows[2:]
    else:
        head, rest = _cells(rows[0]), rows[1:]
    out = ['<div class="tablewrap"><table><thead><tr>', ''.join(f'<th scope="col">{inline(c)}</th>' for c in head),
           '</tr></thead><tbody>']
    for r in rest:
        out.append('<tr>' + ''.join(f'<td>{inline(c)}</td>' for c in _cells(r)) + '</tr>')
    out.append('</tbody></table></div>')
    return ''.join(out)


def markdown(lines, inline):
    """Paragraphs, #### headings, nested - and 1. lists (nesting by indentation), tables; inline via `inline`."""
    out, stack, para = [], [], []   # stack: [indent, 'ul' | 'ol']
    in_item = False                 # the last line was a list item's text, so a plain line continues it

    def flush():
        if para:
            out.append('<p>' + inline(' '.join(para)) + '</p>')
            para.clear()

    def close_deeper(indent):       # close every list indented more than `indent`
        while stack and stack[-1][0] > indent:
            out.append('</li></' + stack.pop()[1] + '>')

    i, n = 0, len(lines)
    while i < n:
        line = lines[i].rstrip()
        if not line.strip():
            flush()
            in_item = False
            i += 1
            continue
        if line.lstrip().startswith('|'):
            flush()
            close_deeper(-1)
            in_item = False
            rows = []
            while i < n and lines[i].lstrip().startswith('|'):
                rows.append(lines[i])
                i += 1
            out.append(_table(rows, inline))
            continue
        if line.startswith('#### '):
            flush()
            close_deeper(-1)
            in_item = False
            out.append(f'<h4>{inline(line[5:].strip())}</h4>')
            i += 1
            continue
        m = LIST_ITEM.match(line)
        if m:
            flush()
            indent, tag = len(m.group(1)), ('ul' if m.group(2) == '-' else 'ol')
            start = int(m.group(2)[:-1]) if tag == 'ol' else 1
            opener = f'<ol start="{start}">' if tag == 'ol' and start != 1 else f'<{tag}>'
            close_deeper(indent)
            if stack and stack[-1][0] == indent:
                if stack[-1][1] == tag:
                    out.append('</li>')
                else:
                    out.append('</li></' + stack.pop()[1] + '>')
                    out.append(opener)
                    stack.append([indent, tag])
            else:
                out.append(opener)
                stack.append([indent, tag])
            out.append('<li>' + inline(m.group(3)))
            in_item = True
            i += 1
            continue
        if in_item:                  # a wrapped line of the item above
            out.append(' ' + inline(line.strip()))
            i += 1
            continue
        indent = len(line) - len(line.lstrip())
        if not para:                 # a paragraph belongs to the innermost list indented less than it
            close_deeper(indent - 1)
        para.append(line.strip())
        i += 1
    flush()
    close_deeper(-1)
    return ''.join(out)


# ---------------------------------------------------------------------------
# What is answerable: the decisions on the site, and the sheet's policy questions
# ---------------------------------------------------------------------------

def tier_of(d):
    return 'core' if d.tier in ('core', 'conflict') else ('detail' if d.tier == 'detail' else 'none')


def find_item(key, site, sheet):
    """The question a key stands for now, or None."""
    if key.startswith('policy-'):
        for p in (sheet.policy if sheet else ()):
            if p['key'] == key:
                return {'id': f'Policy {p["n"]}', 'question': p['question'], 'tier': 'policy', 'placeholders': []}
        return None
    d = site.by_key.get(key)
    if d is None:
        return None
    return {'id': d.id, 'question': d.question, 'tier': tier_of(d), 'placeholders': d.placeholders}


def value_problem(name, value):
    """Why claims.py apply would refuse a value, or None."""
    if claims.TAG_RE.search(value):
        return f'the value for {name} looks like HTML; values are plain text'
    if sitelib.PLACEHOLDER_RE.search(value):
        return f'the value for {name} has text in square brackets, which the site reads as a placeholder'
    return None


def _values_of(entry):
    """The entry's values that are text: anything else (null, a number) is no value, as the page and _content read it."""
    values = (entry or {}).get('values')
    return {str(k): v for k, v in values.items() if isinstance(v, str)} if isinstance(values, dict) else {}


def _public(entry):
    """The parts of a stored answer a page may show: the answer, the note and the values. None if there is none."""
    if not isinstance(entry, dict) or not (_answer_of(entry) or _note_of(entry) or _values_of(entry)):
        return None
    return {'answer': _answer_of(entry) or None, 'note': _note_of(entry), 'values': _values_of(entry)}


def _content(entry, names=None):
    """An answer, its note and its values in one comparable form: what a save of them would store.

    `names`: compare only these values, the ones the card has fields for. A stored answer can keep a value its
    question no longer asks for (the page's wording changed), which no page shows or sends.
    """
    e = entry if isinstance(entry, dict) else {}
    answer = e.get('answer') if e.get('answer') in ANSWER_VALUES else None
    note = e.get('note') if isinstance(e.get('note'), str) else ''
    note = note.replace('\r\n', '\n').replace('\r', '\n').strip()   # a text box gives its line breaks as \n
    values = e.get('values') if isinstance(e.get('values'), dict) else {}
    return answer, note, tuple(sorted((str(k), v.strip()) for k, v in values.items()
                                      if isinstance(v, str) and v.strip() and (names is None or k in names)))


def _typed_after(entry):
    """What was typed on a card after its question had gone: refused saves, kept apart from the answer."""
    kept = (entry or {}).get('after_gone')
    return [t for t in kept if isinstance(t, dict)] if isinstance(kept, list) else []


def _describe(entry):
    if _public(entry) is None:
        return 'there it has no answer now'
    said = {'yes': 'Yes', 'no': 'No'}.get(_answer_of(entry), 'Not sure yet')
    extras = [w for w, has in (('a note', _note_of(entry)), ('values', _values_of(entry))) if has]
    return f'there it is now {said}' + (', with ' + ' and '.join(extras) if extras else '')


def save_answer(store, data, site, sheet):
    """Validate one card's state and store it. Returns what the page needs to say it is saved.

    A save the page should not make is refused with AnswerError; if the card holds anything, the refused
    save is still written to the log, so nothing typed is lost; if that fails too, the reply says so, never that
    it is kept.
    """
    problem = location_problem(store.path)
    if problem:
        raise AnswerError(f'Nothing was saved: {problem}', 409)
    if not isinstance(data, dict):
        raise AnswerError('The page sent something other than an answer.')
    key = data.get('key')
    if not isinstance(key, str) or not KEY_RE.match(key):
        raise AnswerError('The page sent an answer without a valid question key.')
    base = data.get('base')     # None: a page served before revisions existed; refused below, once it is logged
    if base is not None and (not isinstance(base, int) or isinstance(base, bool) or base < 0):
        raise AnswerError('The page sent an answer without a valid revision.')
    # What the page believes the file holds at `base`. A revision number alone can repeat (the file was reset or
    # restored, or a save sent as the page closed guessed its revision); the answer itself can't be mistaken.
    was = data.get('was')
    if was is not None and not isinstance(was, dict):
        raise AnswerError('The page sent a bad copy of the saved answer.')
    answer = data.get('answer')
    if answer in ('', None):
        answer = None
    elif answer not in ANSWER_VALUES:
        raise AnswerError('An answer is yes, no or empty.')
    note = data.get('note')
    if note is None:
        note = ''
    if not isinstance(note, str):
        raise AnswerError('A note must be text.')
    note = note.strip()
    if len(note) > MAX_NOTE:
        raise AnswerError(f'The note is longer than {MAX_NOTE} characters; shorten it.')
    values = data.get('values') or {}
    if not isinstance(values, dict):
        raise AnswerError('Values must be a list of names and values.')
    given = {}
    for name, value in values.items():
        if not isinstance(value, str):
            raise AnswerError('A value must be text.')
        value = value.strip()
        if len(value) > MAX_VALUE:
            raise AnswerError(f'The value for {name} is longer than {MAX_VALUE} characters.')
        if value:
            given[name] = value
    # Every value field the card has: a page sends the empty ones too. A page loaded before its question asked for a
    # value has no field for it, so it can neither show nor send what a newer page saved there.
    fields = {str(name) for name in values}
    question = data.get('question')
    question = claims.clip(claims.collapse(question), MAX_QUESTION) if isinstance(question, str) else ''
    stamp = now()
    record = {'time': stamp, 'key': key, 'answer': answer, 'note': note, 'values': given}
    typed = bool(answer or note or given)

    def refuse(reason, message, keep=None, status=409, always=False, **extra):
        """Log what the card held, keep it in the file if `keep` says how, and refuse the save.

        `always`: an empty card too (it may withdraw an answer); `keep` returns False when there is nothing to keep.
        The reply says `kept` once `keep` has run, so the page knows a reload loses nothing. If what was typed can't
        be written, the message says so: it must never claim the text is kept.
        """
        if typed or always:
            logged = kept = False
            try:
                with store.locked():
                    store.append_log(dict(record, refused=reason))
                    logged = True
                    if keep:
                        state = store.load()
                        if keep(state) is not False:
                            state.update(format=FORMAT, about=ABOUT, updated=stamp)
                            store.write(state)
                        kept = True
            except (OSError, ValueError) as exc:
                kept = False
                if typed:
                    why = getattr(exc, 'strerror', None) or str(exc)
                    head = message.split(' What you typed', 1)[0]
                    message = head + (f' What you typed is in the change log, but the answers file could not be '
                                      f'updated ({why}).' if logged else
                                      f' What you typed could not be written to the change log either ({why}): copy '
                                      'it from this card before you reload the page.')
            if kept:
                extra['kept'] = True
        raise AnswerError(message, status, **extra)

    if base is None:
        # Shown by the old page, which puts “Not saved: ” in front of it.
        refuse('page older than the preview server (no revision)',
               'this page is older than the preview server. What you typed is kept in the change log; '
               'copy it from this card too, then reload the page.', reload=True)
    item = find_item(key, site, sheet)
    if item is None and key.startswith('policy-') and (sheet is None or not sheet.policy):
        # The sheet can't be read just now, or has no policy questions this page can read (render_page keeps their
        # answers then, rather than calling them gone). The page asked the question: keep the answer under its key.
        item = {'id': '', 'question': question, 'tier': 'policy', 'placeholders': [], 'from_page': True}
    if item is None:
        def keep_gone(state):
            # Kept apart from the answer, which stays as it was: this save was refused, so it must never count as
            # an answer, even if the question comes back. Nor is it a revision: the answer did not change.
            prior = state['answers'].get(key)
            if not typed and _public(prior) is None and not (isinstance(prior, dict) and prior.get('after_gone')):
                return False          # an empty card, and no answer here for it to withdraw
            entry = dict(prior) if isinstance(prior, dict) else {'id': '', 'question': question}
            entry['question'] = entry.get('question') or question
            kept = _typed_after(entry)
            if entry.get('after_gone') is True:
                # The older form, where the entry's own answer was the one typed after: move it into the list.
                kept = [{'time': entry.pop('updated', '') or '', 'answer': entry.pop('answer', None),
                         'note': entry.pop('note', ''), 'values': entry.pop('values', {})}]
            if kept and _content(kept[-1]) == _content(record):
                return False          # sent again (“Try saving again”): it is kept already
            entry['after_gone'] = (kept + [{'time': stamp, 'answer': answer, 'note': note, 'values': given}])[-20:]
            state['answers'][key] = entry
        # An emptied card is kept too: it withdraws the answer stored here, which must not be applied if the
        # question comes back.
        refuse('no longer on the site',
               'Not saved: this question is no longer on the site; it was answered or reworded after this page '
               'loaded. What you typed is kept: reload the page to find it under “Answers to questions no longer '
               'asked”.' if typed else 'Not saved: this question is no longer on the site. Reload the page.',
               keep=keep_gone, always=True, reload=True)
    unknown = [n for n in given if n not in item['placeholders']]
    if unknown:
        refuse('values the question no longer needs',
               f'Not saved: this question no longer needs {", ".join(unknown)}. What you typed is in the change log; '
               'copy your note, then reload the page.', reload=True)
    # Only a yes uses its values. Other answers keep them, unchecked, for when the card goes back to Yes: their
    # fields are hidden then, so a problem in one must not stop a No or a note from saving.
    for name, value in (given.items() if answer == 'yes' else ()):
        why = value_problem(name, value)
        if why:
            refuse(why, f'Not saved: {why}. Change it, and the card saves again.', status=400)

    with store.locked():
        try:
            state = store.load()
        except ValueError as exc:
            with contextlib.suppress(OSError):
                if typed:
                    store.append_log(dict(record, refused=f'answers file unreadable: {exc}'))
            raise AnswerError(f'Nothing was saved: {exc}. Fix or move the file, then press “Try saving again”.',
                              409) from exc
        cur = rev_of(state, key)
        stored = state['answers'].get(key)
        seen = set(item['placeholders']) & fields       # the values this card shows: only those can differ
        if base != cur or (was is not None and _content(was, seen) != _content(stored, seen)):
            if typed:
                why = (f'changed elsewhere (this page had revision {base}, the file has {cur})' if base != cur else
                       f'changed elsewhere (revision {cur} in the file holds another answer than this page had)')
                store.append_log(dict(record, refused=why))
            raise AnswerError(f'Not saved: this answer was changed in another tab or window after this page loaded; '
                              f'{_describe(stored)}.', 409, conflict=True, rev=cur, entry=_public(stored),
                              # Whether export holds the saved answer back, as classify() decides it, and what was
                              # typed while the question was off the site, so the card can say it.
                              held=isinstance(stored, dict) and bool(stored.get('after_gone')),
                              after_gone=[_public(t) or {'answer': None, 'note': '', 'values': {}}
                                          for t in _typed_after(stored)],
                              updated=state.get('updated') if isinstance(state.get('updated'), str) else None)
        if item.get('from_page'):
            prior = state['answers'].get(key)
            prior = prior if isinstance(prior, dict) else {}
            item = dict(item, id=prior.get('id') or 'Policy', question=prior.get('question') or question)
        # A value the question asks for that this card has no field for stays as stored: this page never saw it.
        unseen = {n: v.strip() for n, v in _values_of(stored).items()
                  if n in item['placeholders'] and n not in fields and v.strip()}
        values_out = {**unseen, **given}
        if answer is None and not note and not values_out:
            state['answers'].pop(key, None)
        else:
            state['answers'][key] = {'id': item['id'], 'tier': item['tier'], 'question': item['question'],
                                     'answer': answer, 'note': note, 'values': values_out, 'updated': stamp}
        state['revs'][key] = cur + 1
        state.update(format=FORMAT, about=ABOUT, updated=stamp)
        # The log first: if it can't be written, nothing is saved, and the page says so truthfully.
        store.append_log(dict(record, id=item['id'], rev=cur + 1, values=values_out))
        try:
            store.write(state)
        except OSError as exc:
            with contextlib.suppress(OSError):
                store.append_log({'time': stamp, 'key': key, 'failed': f'answers file not written: {exc.strerror or exc}'})
            raise
    return {'ok': True, 'key': key, 'saved': stamp, 'rev': cur + 1}


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

NO_HINT = ('No: each place below shows its fallback, or is removed. If it should say something else, say so in the '
           'note and I’ll reword it instead.')
POLICY_NO_HINT = 'No: say in the note what you do instead, so the site can be worded to match.'


def _plural(n, word, many=None):
    return claims.plural(n, word, many)


def _short_time(stamp):
    return stamp[11:16] if isinstance(stamp, str) and len(stamp) >= 16 else ''


def _answer_of(entry):
    answer = (entry or {}).get('answer')
    return answer if answer in ANSWER_VALUES else ''


def _note_of(entry):
    note = (entry or {}).get('note')
    return note if isinstance(note, str) else ''


def _choice(key, label_id, current, readonly):
    opts = (('yes', 'Yes'), ('no', 'No'), ('', 'Not sure yet'))
    out = [f'<fieldset class="choice"{" disabled" if readonly else ""}>'
           f'<legend class="sr-only">Your answer to {esc(label_id)}</legend>']
    for value, text in opts:
        checked = ' checked' if current == value else ''
        cls = value or 'open'
        # autocomplete="off": a browser must not put back, on Back or Forward, a choice the file no longer has.
        # The HTML spec does not list the attribute for radios (html-validate's valid-autocomplete flags it),
        # but Chrome and Firefox honour it there, and it is what stops them restoring a stale choice.
        out.append(f'<label class="opt opt-{cls}"><input type="radio" name="a-{esc(key)}" value="{value}" '
                   f'autocomplete="off"{checked}><span>{text}</span></label>')
    out.append('</fieldset>')
    return ''.join(out)


def _context(d, name):
    """The words around a placeholder on the page, so its value fits the sentence."""
    for c in d.claims:
        text = c.text or ''
        i = text.find(name)
        if i < 0:
            continue
        a, b = max(0, i - 80), min(len(text), i + len(name) + 80)
        if a:
            space = text.find(' ', a, i)
            a = space + 1 if space >= 0 else a
        if b < len(text):
            space = text.rfind(' ', i + len(name), b)
            b = space if space > 0 else b
        return (('…' if a else '') + esc(text[a:i]) + f'<span class="ph">{esc(name)}</span>'
                + esc(text[i + len(name):b]) + ('…' if b < len(text) else ''))
    return ''


def _answer_fields(key, label_id, entry, readonly, placeholders=(), contexts=None, value_notes='', no_hint=NO_HINT):
    off = ' disabled' if readonly else ''
    out = [_choice(key, label_id, _answer_of(entry), readonly)]
    if placeholders:
        values = _values_of(entry)
        out.append('<div class="vals" data-show="yes"><p class="vals-lead">A yes needs '
                   + ('this value' if len(placeholders) == 1 else 'these values') + ':</p>')
        for j, name in enumerate(placeholders, 1):
            ctx = (contexts or {}).get(name)
            out.append(f'<p class="val"><label for="v-{esc(key)}-{j}"><code>{esc(name)}</code></label>'
                       f'<input id="v-{esc(key)}-{j}" type="text" data-ph="{esc(name)}" value="{esc(values.get(name, ""))}" '
                       f'autocomplete="off" spellcheck="false" maxlength="{MAX_VALUE}"{off}></p>'
                       + (f'<p class="ctx">On the page: “{ctx}”</p>' if ctx else ''))
        if value_notes:
            out.append(value_notes)
        out.append('<p class="needs" data-needs>Fill in every value, or the yes can’t be applied.</p></div>')
    out.append(f'<p class="hint" data-show="no">{esc(no_hint)}</p>')
    out.append(f'<div class="note"><label for="n-{esc(key)}">Note <span class="optional">(optional)</span></label>'
               f'<textarea id="n-{esc(key)}" rows="2" maxlength="{MAX_NOTE}" autocomplete="off"{off} '
               f'placeholder="What is true instead, or what should change?">{esc(_note_of(entry))}</textarea></div>'
               '<p class="saved" aria-live="polite"></p>')
    return ''.join(out)


def _places(d):
    out = [f'<details class="places"><summary>What the site says ({_plural(len(d.claims), "place")})</summary><ol>']
    for c in d.claims:
        section, anchor, within = c.where()
        label = c.page.name + (f' › {section}' if section else '') + (f' › {within}' if within else '')
        link = c.page.url + (f'#{anchor}' if anchor else '')
        out.append(f'<li><p class="where"><a href="{esc(link)}" target="_blank" rel="noopener">{esc(label)}</a>')
        if c.in_head:
            out.append(' <span class="src">in the page head</span>')
        elif c.number:
            out.append(f' <a class="show" href="{esc(c.page.url)}?review=on&amp;confirm={c.number}" target="_blank" '
                       f'rel="noopener">Show on page</a>')
        out.append('</p>')
        out.append(f'<p class="if"><span class="k k-yes">If yes</span>“{esc(c.text)}”</p>' if c.text
                   else '<p class="if"><span class="k k-yes">If yes</span>(no text)</p>')
        if not c.has_fallback:
            fb = '<span class="bad">no fallback yet</span>'
        elif c.fallback == '':
            fb = '<span class="gone">removed</span>'
        else:
            fb = f'“{esc(c.fallback)}”'
        out.append(f'<p class="if"><span class="k k-no">If no</span>{fb}</p></li>')
    out.append('</ol></details>')
    return ''.join(out)


def _typed_after_html(entry, readonly):
    """On a card whose question went and came back: what was typed on it meanwhile, which was refused."""
    typed = _typed_after(entry)
    if not typed and (entry or {}).get('after_gone') is not True:
        return ''
    items = ''.join(f'<li>{esc(str(t.get("time") or "")[:16].replace("T", " "))} · {esc(_typed_text(t))}</li>'
                    for t in typed)
    lead = ('While this question was off the site, this was typed on its card and not saved:' if typed else
            'The answer shown here was typed while this question was off the site, and was not saved.')
    if _public(entry) is None:      # nothing shown to confirm: confirming would only clear the record
        tail = '<p>Nothing is applied until you answer this card again.</p>'
    else:
        tail = ('<p>It is not applied until you answer this card again, or confirm the answer shown.</p>'
                f'<p><button type="button" class="keep" data-confirm{" disabled" if readonly else ""}>'
                'Confirm the answer shown</button></p>')
    return f'<div class="typed-after"><p>{lead}</p>' + (f'<ul>{items}</ul>' if items else '') + tail + '</div>'


def _card_open(key, tier, entry, rev):
    has_note = '1' if _note_of(entry).strip() else '0'
    return (f'<article class="card" id="k-{esc(key)}" data-key="{esc(key)}" data-tier="{tier}" '
            f'data-answer="{_answer_of(entry)}" data-note="{has_note}" data-rev="{int(rev)}" '
            f'aria-labelledby="q-{esc(key)}">')


def _card(d, entry, rev, readonly, sheet_html='', sub_html='', value_notes=''):
    tier = tier_of(d)
    tier_label = {'core': 'Core', 'detail': 'Optional', 'none': 'No tier'}[tier]
    if d.tier == 'conflict':
        tier_label = 'Core and optional'
    out = [_card_open(d.key, tier, entry, rev),
           f'<p class="chead"><span class="n">{esc(d.id)}</span><span class="tier tier-{tier}">{tier_label}</span>'
           f'<span class="pl">{_plural(len(d.claims), "place")}</span><code class="key">{esc(d.key)}</code></p>'
           f'<h3 class="q" id="q-{esc(d.key)}">{esc(d.question)}</h3>']
    if sub_html:
        out.append(sub_html)
    contexts = {name: _context(d, name) for name in d.placeholders}
    out.append(_answer_fields(d.key, d.id, entry, readonly, d.placeholders, contexts, value_notes))
    out.append(_typed_after_html(entry, readonly))
    if sheet_html:
        out.append(f'<details class="sheet"{" open" if tier == "core" else ""}><summary>From the decision sheet</summary>'
                   f'<div class="md">{sheet_html}</div></details>')
    out.append(_places(d))
    out.append('</article>')
    return ''.join(out)


def _policy_card(p, entry, rev, body_html, readonly):
    key = p['key']
    out = [_card_open(key, 'policy', entry, rev),
           f'<p class="chead"><span class="n">Policy {p["n"]}</span><span class="tier tier-policy">Policy</span></p>'
           f'<h3 class="q" id="q-{esc(key)}">{esc(p["question"])}</h3>']
    out.append(_answer_fields(key, f'policy question {p["n"]}', entry, readonly, no_hint=POLICY_NO_HINT))
    out.append(_typed_after_html(entry, readonly))
    if body_html:
        out.append(f'<details class="sheet" open><summary>From the decision sheet</summary><div class="md">{body_html}</div></details>')
    out.append('</article>')
    return ''.join(out)


def _group(gid, title, lead_html, items, n_cards):
    head = (f'<section class="group" data-group="{esc(gid)}" aria-labelledby="{esc(gid)}-h">'
            f'<h2 id="{esc(gid)}-h">{esc(title)} <span class="gcount" data-gcount>· {_plural(n_cards, "question")}</span></h2>')
    return head + (f'<div class="md gnote">{lead_html}</div>' if lead_html else '') + ''.join(items) + '</section>'


REVIEW_ANSWER = '/__review__/answer'


def _optional_note(n, answered):
    """Where the optional questions would be: how many, that they can be skipped, and the link that lists them."""
    kept = (f' You have answered {answered} of them already; those answers are kept and count.' if answered else '')
    return ('<section class="group optional-note" aria-labelledby="optional-h"><h2 id="optional-h">Optional questions</h2>'
            f'<p class="lead2">{_plural(n, "more question")}, on smaller points. You can skip them all: left '
            f'unanswered, each one launches in its safe wording, and every page reads correctly that way.{kept}</p>'
            f'<p class="lead2"><a href="{REVIEW_ANSWER}?all=1">Show the optional questions</a></p></section>')


def _typed_text(entry):
    """An answer, its note and its values, in a line of plain text."""
    bits = [{'yes': 'yes', 'no': 'no'}.get(_answer_of(entry), 'not sure')]
    if _note_of(entry):
        bits.append('note: “' + _note_of(entry) + '”')
    if _values_of(entry):
        bits.append('values: ' + '; '.join(f'{n} = {x}' for n, x in _values_of(entry).items()))
    return ' · '.join(bits)


def _entry_list(items):
    out = ['<ul class="gone-list">']
    for k, v in items:
        v = v if isinstance(v, dict) else {}
        bits = []
        if _public(v):
            bits.append(esc(_typed_text(v)))
        if v.get('after_gone') is True:          # the older form: the entry itself was typed after
            bits.append('typed after the question had gone')
        for t in _typed_after(v):
            bits.append('typed after the question had gone (not saved): ' + esc(_typed_text(t)))
        out.append(f'<li><span class="n">{esc(v.get("id") or "")}</span> <code>{esc(k)}</code> '
                   f'{esc(v.get("question") or "")} <span class="gone-a">· {" · ".join(bits) or "no answer"}</span></li>')
    out.append('</ul>')
    return ''.join(out)


PAGE_HEAD = '''<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Answer the claims · MidasCode.AI preview</title>
<link rel="stylesheet" href="/__review__/answer.css">
<script src="/__review__/answer.js" defer></script>
</head>
'''


def render_page(store=None, sheet_path=None, root=ROOT, show_all=False):
    """The answer page: the core questions (and the sheet's policy questions); every question when show_all."""
    store = store or Store()
    site = claims.Site(root)
    sheet_path = Path(sheet_path or SHEET_PATH)
    sheet, sheet_error = Sheet.read(sheet_path)
    error = None
    kept = where_kept(store.path)
    try:
        state = store.load()
    except ValueError as exc:
        state, error = store.empty(), f'Your answers file can’t be read, so this page is read-only and nothing will be saved: {exc}'
    if kept is None:
        error = f'This page is read-only and nothing will be saved: {location_problem(store.path)}'
    answers = {k: v for k, v in state['answers'].items() if isinstance(v, dict)}
    stale = sheet.stale(site) if sheet else False
    policy_keys = {p['key'] for p in sheet.policy} if sheet else set()
    keys = {d.key for d in site.decisions} | policy_keys
    inline = Linker(keys, {} if stale else {d.id: d.key for d in site.decisions})
    readonly = error is not None

    def block_html(key):
        b = sheet.blocks.get(key) if sheet else None
        return markdown(b['lines'], inline) if b else ''

    def sub_html(key):
        b = sheet.blocks.get(key) if sheet else None
        parts = []
        for sub in (b['subs'] if b else ()):
            body = markdown(sub['lines'], inline)
            if body:
                parts.append(f'<div class="md subnote"><p class="sub-h">Sheet note on “{esc(sub["title"])}”</p>{body}</div>')
        return ''.join(parts)

    def value_notes(key):
        notes = sheet.value_notes.get(key, []) if sheet else []
        return ''.join(f'<p class="vnote">From the sheet: {inline(n)}</p>' for n in notes)

    def card(d):
        return _card(d, answers.get(d.key), rev_of(state, d.key), readonly, block_html(d.key), sub_html(d.key),
                     value_notes(d.key))

    sections, placed = [], set()
    core = [d for d in site.decisions if tier_of(d) == 'core']
    if sheet:
        for gi, g in enumerate(sheet.groups, 1):
            items, n_cards, lead = [], 0, ''
            for kind, value in g['items']:
                if kind == 'note':
                    html_note = markdown(value, inline)
                    if not html_note:
                        continue
                    if n_cards == 0 and not items and not lead:
                        lead = html_note
                    else:
                        items.append(f'<div class="md gnote">{html_note}</div>')
                elif value in site.by_key and value not in placed:  # a detail decision the sheet files here too
                    placed.add(value)
                    items.append(card(site.by_key[value]))
                    n_cards += 1
            if n_cards:
                sections.append(_group(f'core-{gi}', g['title'], lead, items, n_cards))
    rest = [d for d in core if d.key not in placed]
    if rest:
        title = 'Other core questions' if placed else 'The questions'
        sections.append(_group('core-rest', title, '', [card(d) for d in rest], len(rest)))
    # Detail decisions are optional: unanswered, each launches with its fallback. The page lists them only when
    # asked (?all=1), so the founder sees just the questions that matter.
    optional = [d for d in site.decisions if tier_of(d) in ('none', 'detail') and d.key not in placed]
    if show_all:
        for tier, prefix in (('none', 'No tier yet'), ('detail', 'Optional')):
            by_page = {}
            for d in optional:
                if tier_of(d) == tier:
                    by_page.setdefault(d.claims[0].page, []).append(d)
            for page in site.pages:
                ds = by_page.get(page)
                if ds:
                    title = f'{prefix} · {page.name}'
                    lead = ('<p>You can skip these: each page reads correctly without them. Left unanswered, a '
                            'page launches without those sentences, or with the shorter wording shown under each '
                            'question.</p>'
                            if tier == 'detail' and not any(s for s in sections if 'data-group="detail-' in s) else '')
                    gid = f'{tier}-' + re.sub(r'[^a-z0-9]+', '-', page.rel.lower()).strip('-')
                    sections.append(_group(gid, title, lead, [card(d) for d in ds], len(ds)))
    elif optional:
        answered = sum(1 for d in optional if _answer_of(answers.get(d.key)))
        sections.append(_optional_note(len(optional), answered))
    if sheet and sheet.policy:
        items, n_cards, lead = [], 0, ''
        for kind, value in sheet.policy_items:
            if kind == 'note':
                html_note = markdown(value, inline)
                if not html_note:
                    continue
                if n_cards == 0 and not items and not lead:
                    lead = html_note
                else:
                    items.append(f'<div class="md gnote">{html_note}</div>')
            else:
                items.append(_policy_card(value, answers.get(value['key']), rev_of(state, value['key']),
                                          markdown(value['lines'], inline), readonly))
                n_cards += 1
        sections.append(_group('policy', 'Policy questions not on the site yet', lead, items, n_cards))

    # Policy answers whose questions can't be shown (no sheet, or none in it this page can read) are kept, not
    # called gone: the questions may well still stand.
    # A sheet that says it has none (sheet.policy_none) has dropped its policy questions: their answers are no longer
    # asked, like any other.
    no_policy = sheet is None or (not sheet.policy and not sheet.policy_none)
    held_policy = [(k, v) for k, v in state['answers'].items() if k.startswith('policy-')] if no_policy else []
    orphans = [(k, v) for k, v in state['answers'].items()
               if k not in keys and not (no_policy and k.startswith('policy-'))]

    # Count the cards this page shows.
    counts = {'core': 0, 'detail': 0, 'policy': 0, 'none': 0}
    done = {'core': 0, 'detail': 0, 'policy': 0, 'none': 0}
    for d in site.decisions:
        if not (show_all or tier_of(d) == 'core' or d.key in placed):
            continue
        t = tier_of(d)
        counts[t] += 1
        done[t] += 1 if _answer_of(answers.get(d.key)) else 0
    for p in (sheet.policy if sheet else ()):
        counts['policy'] += 1
        done['policy'] += 1 if _answer_of(answers.get(p['key'])) else 0

    n_core = len(core)
    if show_all:
        scope = (f'<p class="lead">This is every question: the {_plural(n_core, "core question")} first, then the '
                 f'{len(optional)} optional ones. <a href="{REVIEW_ANSWER}">Show only the core '
                 f'{"question" if n_core == 1 else "questions"}</a></p>\n') if optional else ''
    else:
        scope = (f'<p class="lead">{"This question is" if n_core == 1 else f"These {n_core} questions are"} all the '
                 'site needs from you. Everything else is optional: left unanswered, it launches in its safe '
                 'wording.</p>\n') if n_core else ''
    out = [PAGE_HEAD, f'<body data-saved="{esc(state.get("updated") or "")}"{" data-readonly" if readonly else ""}>\n',
           '<a class="skip" href="#questions">Skip to the questions</a>\n<header class="top">\n'
           '<p class="kicker">MidasCode.AI · local preview · only on this Mac</p>\n<h1>Answer the claims</h1>\n',
           scope,
           '<p class="lead">Answer each question with Yes or No. Every change saves as you go to '
           f'<code>{esc(_rel(store.path))}</code>' + (f', {kept}. ' if kept else '. ') +
           'When you’re done, or want to see some applied, tell me in the chat: I’ll read your notes, apply the answers '
           'and show you the pages before anything is published.</p>\n'
           '<ul class="rules">'
           '<li><b>Yes</b>: the sentence stays as written. Fill in any value it needs.</li>'
           '<li><b>No</b>: each place shows its fallback, or is removed, as listed under the question.</li>'
           '<li><b>No, with a note</b>: I reword it from your note instead, and show you before applying it.</li>'
           '<li><b>Not sure yet</b>: nothing changes for now. At launch, a question still open takes its safe wording, '
           'as a no would.</li>'
           '</ul>\n']
    if sheet:
        out.append(f'<p class="files">Notes under each question come from your decision sheet, '
                   f'<code>{esc(_rel(sheet.path))}</code>.</p>\n')
        if not sheet.blocks:
            out.append('<p class="warn">The decision sheet has no decision notes in the form this page reads '
                       '(<code>**D12** · `key` · question</code>), so there are none under the questions.</p>\n')
        if stale:
            out.append('<p class="warn">The decision sheet is older than the site: some D-numbers in its notes are '
                       'out of date, so they are not linked. Keys are still right. Ask me to update the sheet.</p>\n')
        for title, meant in sheet.unread:
            out.append(f'<p class="warn">The decision sheet’s section “{esc(title)}” isn’t shown here. If it is meant as '
                       f'“{esc(meant)}”, its title must start with those words.</p>\n')
        if held_policy:
            how = ('each must be a numbered line with the question in bold' if 'policy' in sheet.kinds
                   else 'their section’s title must start with “Policy questions”')
            out.append(f'<p class="warn">The decision sheet has no policy questions this page can read ({how}), so '
                       'they aren’t asked here. The answers already given to them are kept, at the end of the page.</p>\n')
    elif sheet_error:
        out.append(f'<p class="warn">The decision sheet can’t be read, so there are no notes under the questions and '
                   f'no policy questions: {esc(sheet_error)}. Answers already given to policy questions are kept.</p>\n')
    else:
        out.append(f'<p class="files">No decision sheet at <code>{esc(_rel(sheet_path))}</code>, '
                   'so there are no notes under the questions.</p>\n')
    if error:
        out.append(f'<p class="error" role="alert">{esc(error)}</p>\n')
    out.append('</header>\n')

    total = sum(counts.values())
    progress = ' · '.join(f'{label} {done[t]} of {counts[t]}' for t, label in
                          (('core', 'Questions'), ('detail', 'Optional'), ('policy', 'Policy'), ('none', 'No tier'))
                          if counts[t])
    if readonly:
        status = 'Read-only: nothing on this page can be saved. See the top of the page.'
    elif state.get('updated'):
        status = f'Last saved {_short_time(state.get("updated"))}'
    else:
        status = 'Nothing answered yet'
    out.append('<section class="bar" aria-label="Progress, saving and filters"><div class="bar-in">'
               f'<p class="progress" id="progress">{esc(progress)} answered</p>'
               f'<p class="save" id="save-status" role="status" aria-live="polite">{esc(status)}</p>'
               '<button type="button" class="retry" id="show-failed" hidden>Show it</button>'
               '<button type="button" class="retry" id="retry" hidden>Try saving again</button>'
               '<div class="filters" role="group" aria-label="Show">'
               + ''.join(f'<button type="button" data-filter="{f}" aria-pressed="{"true" if f == "all" else "false"}">{t}</button>'
                         for f, t in (('all', 'All'), ('core', 'Core'), ('detail', 'Optional'), ('policy', 'Policy'),
                                      ('open', 'Not answered'), ('yes', 'Yes'), ('no', 'No'), ('note', 'With a note'))
                         # A tier's button only when the page shows that tier beside another one.
                         if f not in counts or (counts[f] and sum(1 for n in counts.values() if n) > 1))
               + '</div><p class="find"><label for="search" class="sr-only">Search the questions</label>'
               '<input type="search" id="search" placeholder="Search" autocomplete="off">'
               '<button type="button" id="next-open">Next unanswered</button></p>'
               f'<p class="shown" id="shown" aria-live="polite">{_plural(total, "question")}</p>'
               '</div></section>\n<main id="questions">\n')
    if sheet and sheet.start_here:
        out.append(f'<details class="intro" open><summary>Start here: the decisions that change the site most</summary>'
                   f'<div class="md">{markdown(sheet.start_here, inline)}</div></details>\n')
    if sheet and sheet.founder_notes:
        out.append(f'<details class="intro"><summary>Notes that cover several decisions</summary>'
                   f'<div class="md">{markdown(sheet.founder_notes, inline)}</div></details>\n')
    if sheet and sheet.value_notes:
        out.append(f'<details class="intro"><summary>Notes on the values a yes needs</summary>'
                   f'<div class="md">{markdown(sheet.values_lines, inline)}</div></details>\n')
    out.extend(s + '\n' for s in sections)
    if held_policy:
        why = ('the decision sheet isn’t loaded' if sheet is None
               else 'the decision sheet has no policy questions this page can read')
        out.append('<section class="group gone-group" aria-labelledby="held-h"><h2 id="held-h">Answers to policy '
                   f'questions</h2><p class="lead2">Kept: {why}, so their questions can’t be shown here.</p>'
                   + _entry_list(held_policy) + '</section>\n')
    if orphans:
        out.append('<section class="group gone-group" aria-labelledby="gone-h"><h2 id="gone-h">Answers to questions no '
                   'longer asked</h2><p class="lead2">Kept for the record: these questions were applied, reworded, or '
                   'taken out of the decision sheet. A reworded question asks again above.</p>'
                   + _entry_list(orphans) + '</section>\n')
    out.append('<p class="empty" id="empty" hidden>No question matches.</p>\n</main>\n'
               '<footer class="foot"><p>Read from the working tree when the page loaded. Reload after I change the site '
               'to see the current questions. <a href="/__review__/claims">All decisions, as a list</a> · '
               '<a href="/">The site, with review mode</a></p></footer>\n</body>\n</html>\n')
    return ''.join(out).encode('utf-8')


def _rel(path):
    try:
        return str(Path(path).resolve().relative_to(ROOT.resolve()))
    except (ValueError, OSError):
        return str(path)


# ---------------------------------------------------------------------------
# Command line: show, export, fingerprint
# ---------------------------------------------------------------------------

def _sorted_entries(state, site):
    order = {d.key: i for i, d in enumerate(site.decisions)}
    return sorted(state['answers'].items(), key=lambda kv: (order.get(kv[0], 10 ** 6), kv[0]))


def classify(state, site):
    """yes, no (ready to apply), held (a note, or values missing or unusable), policy, gone (no longer on the site), open."""
    out = {k: [] for k in ('yes', 'no', 'held', 'policy', 'gone', 'open')}
    for key, e in _sorted_entries(state, site):
        e = e if isinstance(e, dict) else {}
        if key.startswith('policy-'):
            out['policy'].append((key, e))
            continue
        d = site.by_key.get(key)
        if d is None:
            out['gone'].append((key, e))
            continue
        answer, note = e.get('answer'), _note_of(e).strip()
        values = _values_of(e)
        missing = [p for p in d.placeholders if not values.get(p, '').strip()]
        unusable = [why for p in d.placeholders if p not in missing
                    for why in [value_problem(p, values[p].strip())] if why]
        if e.get('after_gone'):
            # The question went and came back, and something was typed on it meanwhile: ask before applying.
            out['held'].append((key, dict(e, why='typed on after the question had gone; save the card again to '
                                                 'confirm its answer')))
        elif answer not in ANSWER_VALUES:
            out['open'].append((key, e))
        elif note:
            out['held'].append((key, dict(e, why='has a note to read')))
        elif answer == 'yes' and missing:
            out['held'].append((key, dict(e, why='needs ' + ', '.join(missing))))
        elif answer == 'yes' and unusable:
            out['held'].append((key, dict(e, why='; '.join(unusable))))
        else:
            out[answer].append((key, e))
    return out


def cmd_show(store):
    site = claims.Site(ROOT)
    state = store.load()
    groups = classify(state, site)
    titles = {'yes': 'Yes, ready to apply', 'no': 'No, ready to apply (the fallback)', 'held': 'Held back',
              'policy': 'Policy questions', 'gone': 'No longer on the site', 'open': 'Notes on questions not answered yet'}
    print(f'{store.path}: {len(state["answers"])} entries, last saved {state.get("updated") or "never"}')
    for name in ('yes', 'no', 'held', 'policy', 'open', 'gone'):
        items = groups[name]
        if not items:
            continue
        print(f'\n{titles[name]} ({len(items)})')
        for key, e in items:
            d = site.by_key.get(key)
            did = d.id if d else str(e.get('id') or '')
            extra = f' [{e["why"]}]' if e.get('why') else ''
            if e.get('after_gone') is True:      # the older form: the entry itself was typed after
                extra += ' [typed after the question had gone]'
            ans = (_answer_of(e) or 'not sure') if _public(e) or e.get('after_gone') is True else 'no answer'
            print(f'  {did:>9} {key}  {ans}{extra}: {claims.clip(str(e.get("question") or (d.question if d else "")), 90)}')
            if _values_of(e):
                print('            values: ' + '; '.join(f'{k} = {v}' for k, v in _values_of(e).items()))
            if _note_of(e):
                print(f'            note: {_note_of(e)}')
            for t in _typed_after(e):
                print(f'            typed after the question had gone, {str(t.get("time") or "")[:16]} (not saved): '
                      f'{_typed_text(t)}')
    return 0


def cmd_export(store, out_path=None):
    site = claims.Site(ROOT)
    state = store.load()
    groups = classify(state, site)
    target = Path(out_path).expanduser().resolve() if out_path else STATE_DIR / 'apply.json'
    for own in (store.path, store.log_path, store.path.with_name(store.path.name + '.lock')):
        with contextlib.suppress(OSError):
            if target.exists() and own.exists() and os.path.samefile(target, own):
                raise ValueError(f'{target} is the answers file, its log or its lock: exporting there would overwrite '
                                 'it. Name another file, such as .review/apply.json.')
    rows = []
    for name, verdict in (('yes', 'confirm'), ('no', 'reject')):
        for key, e in groups[name]:
            d = site.by_key[key]
            row = {'key': key, 'question': d.question, 'answer': verdict}
            if verdict == 'confirm' and d.placeholders:
                row['values'] = {p: _values_of(e)[p].strip() for p in d.placeholders}
            rows.append(row)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({'answers': rows}, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    shown = _rel(target) if Path.cwd().resolve() == ROOT.resolve() else str(target)
    print(f'Wrote {shown}: {len(groups["yes"])} to confirm, {len(groups["no"])} to reject.')
    for name, label in (('held', 'held back'), ('policy', 'policy answers (not claims)'),
                        ('gone', 'no longer on the site'), ('open', 'not answered, with a note')):
        if groups[name]:
            print(f'  {len(groups[name])} {label}: ' + ', '.join(
                (site.by_key[k].id if k in site.by_key else str(e.get('id') or k)) + (f' ({e["why"]})' if e.get('why') else '')
                for k, e in groups[name]))
    if groups['held']:
        print('  Held-back answers are not in the file. Settle them before using --reject-unanswered, '
              'which would reject them.')
    if location_problem(target):
        print(f'  Warning: {shown} is in the repository, outside .review/, so git does not ignore it. '
              'It quotes unconfirmed claims: delete it once applied, and never commit it.')
    print(f'Next: python3 scripts/claims.py apply {shown} --dry-run')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='The founder’s answers from the local answer page.')
    parser.add_argument('--answers', default=None, help=f'answers file (default {_rel(ANSWERS_PATH)})')
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('show', help='list every answer, grouped')
    ex = sub.add_parser('export', help='write the yes and no answers for scripts/claims.py apply')
    ex.add_argument('out', nargs='?', default=None, help='the file to write (default .review/apply.json)')
    sub.add_parser('fingerprint', help='print the line that dates a decision sheet to the current register')
    args = parser.parse_args(argv)
    if args.cmd == 'fingerprint':
        print(fingerprint_line(claims.Site(ROOT)))
        return 0
    store = Store(args.answers)
    problem = location_problem(args.answers or store.path)   # as given: a link's own place counts too
    if problem:
        sys.stderr.write(f'--answers: {problem}\n')
        return 2
    try:
        if args.cmd == 'show':
            return cmd_show(store)
        return cmd_export(store, args.out)
    except (ValueError, OSError) as exc:
        sys.stderr.write(f'{getattr(exc, "strerror", None) or exc}\n')
        return 2


if __name__ == '__main__':
    sys.exit(main())
