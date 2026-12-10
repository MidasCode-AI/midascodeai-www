#!/usr/bin/env python3
"""Unconfirmed claims on midascode.ai: list them, register them for the founder,
build the launch-safe edition, and apply the founder's answers.

Usage (Python 3 standard library only; works from any directory):

  python3 scripts/claims.py list [--tier core|detail|none] [--json]
      Every claim: page, line, tier, question, marked text and fallback.
  python3 scripts/claims.py register --out DIR
      Writes DIR/claims.json and DIR/claims.md (the decisions, core first) and
      DIR/answers-template.json (one entry per decision, ready to fill in).
  python3 scripts/claims.py safe --out DIR
      Copies the published site into DIR (a new or empty folder outside the
      published site) with every claim replaced by its fallback: the
      launch-safe edition. Refused while any claim breaks the contract.
  python3 scripts/claims.py apply ANSWERS.json [--dry-run] [--reject-unanswered]
      Edits the working tree: each answered decision is confirmed or rejected
      everywhere it appears; every change is printed. --dry-run writes
      nothing. --reject-unanswered also rejects every decision ANSWERS leaves
      out or leaves unanswered (the launch-safe edition, made in place).

  --root DIR      (any command) work on another copy of the site
  Exit status:    0 done; 1 done, with problems to read; 2 refused, nothing written

ANSWERS.json is a list (or {"answers": [...]}) of
  {"key": "1a2b3c4d" or "question": "<the exact question>",
   "answer": "confirm" | "reject" | null (unanswered: skipped),
   "values": {"[placeholder]": "value", ...}}
"key" is the decision key from the register. Other fields are ignored, so
answers-template.json from `register` can be filled in and passed as it is.

The claim contract (CLAIM MARKUP v2)
------------------------------------
An unconfirmed claim is ONE element carrying three attributes:

  data-confirm="<question>"  one short question the founder can settle with
      yes/no or a short fact. The same fact carries the same question, word
      for word, everywhere: the question is the decision key. Runs of
      whitespace count as one space; any other difference (a letter, case, a
      punctuation mark, ’ against ') makes a different decision. The key is
      the first 8 hex digits of the SHA-1 of the question (UTF-8, whitespace
      collapsed, character references decoded).
  data-tier="core" | "detail"  core: the page's argument or credibility needs
      the founder's answer before launch; detail: the page reads fine with
      the fallback. Lower case, nothing else. One question, one tier.
  data-fallback="<plain text>"  what the page says if the founder says no or
      never answers. Character references are fine (&amp; &rsquo;); tags
      (anything like <b> or </b>) and [placeholders] are refused. An empty
      value ("") means remove the element; a bare data-fallback counts as "".

What happens to each element:

  element              not confirmed (rejected)               confirmed
  -------------------  -------------------------------------  ----------------------------
  <span>               fallback "": the span goes.            the three attributes go; a
                       Otherwise the whole span, tags and     span left with no attribute
                       all, becomes the fallback text.        is unwrapped (its tags go).
  p li dd td th        fallback "": the element goes.         the three attributes go.
  figcaption caption   Otherwise the tag stays, minus the
                       three attributes, and its whole
                       content becomes the fallback text.
  anything else        fallback "": the element goes.         the three attributes go.
  (tr, the div around  A non-empty fallback is refused.
  a dt/dd pair, ul,
  ol, dl, table, div,
  section, figure, a,
  b, img, SVG ...)

Placeholders: on confirm, every bracketed placeholder inside the claim element
([notice period], in its text or in an attribute value) is replaced by the
founder's value; a claim is never confirmed with one left unfilled. The
values belong to one decision: [number] in two decisions takes two answers.

Exactly, byte for byte:
  * "Goes" means the source from the "<" of the start tag to the ">" of the
    end tag. When that is alone on its line(s), with only spaces or tabs
    around it, the whole line(s) go with their line break, so no blank line
    is left. Nothing outside the element changes: spaces and punctuation
    around an inline claim stay, so put joining words and punctuation INSIDE
    the span: We trade FX<span ...>, spot gold and indices</span>.
  * The fallback is decoded (&amp; becomes &) and written with &, < and >
    escaped. Whitespace in it is kept as written.
  * Removing an attribute removes it with the whitespace before it; every
    other byte of the start tag stays.
  * Nothing else in the file changes. Files are read and written as raw
    UTF-8, so any byte that is not part of an edit stays identical.

Refused, with a message (check.sh --allow-confirm FAILs them; safe and apply
change nothing):
  * data-confirm with no question; no data-tier, or a tier other than core
    or detail; no data-fallback;
  * a fallback containing a tag or a [placeholder]; a [placeholder] in an
    unquoted attribute value, or in a tag outside any attribute value;
  * a non-empty fallback on anything but an HTML <span> or the text blocks
    above;
  * a claim inside another claim;
  * a claim without its own end tag (write </p>, </li>, </td> ...; void
    elements such as <img> and self-closed SVG elements are fine, and can
    only be removed);
  * a claim on <html>, <head>, <body> or <main>;
  * one of the three attributes written twice, or a start tag whose
    attributes are not plain name="value" pairs separated by whitespace;
  * data-tier or data-fallback on an element without data-confirm;
  * two different questions with the same key (reword one of them);
  * on apply: an unknown key or question, an answer other than confirm or
    reject, a missing or unused placeholder value, a value containing a tag
    or a placeholder, a decision answered twice, values on a rejection, any
    claim of an answered decision that breaks the contract, and rejections
    the launch-safe lint below FAILs (fix the claim's scope first).

Scope each claim so both outcomes read well. The launch-safe lint (run by
check.sh --allow-confirm, safe and apply) FAILs a rejection that would leave an
element empty (a list without items, a table section without rows, a row
without cells, a <p> without text), a section or figure holding only its
heading or caption, a <dt> without its <dd>, a heading with nothing under
it, or, at the claim's edges, a space before punctuation, two words run
together, doubled punctuation, empty brackets or a block that now ends in a
colon. Each is reported only when the rejection causes it. A row that loses
a cell (a removed td or th) is a WARN.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import sys
from bisect import bisect_right
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True  # keep scripts/ free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sitelib  # noqa: E402
from sitelib import Node, Text, PLACEHOLDER_RE  # noqa: E402

CONFIRM, TIER, FALLBACK = 'data-confirm', 'data-tier', 'data-fallback'
CLAIM_ATTRS = (CONFIRM, TIER, FALLBACK)
TIERS = ('core', 'detail')
INLINE_TAGS = frozenset({'span'})
TEXT_BLOCK_TAGS = frozenset({'p', 'li', 'dd', 'td', 'th', 'figcaption', 'caption'})
NEVER_CLAIM = frozenset({'html', 'head', 'body', 'main'})
TAG_RE = re.compile(r'<[A-Za-z/!?]')  # what an HTML parser reads as markup ("a < b" is text)
HEADING_TAGS = frozenset(('h1', 'h2', 'h3', 'h4', 'h5', 'h6'))
SECTIONS = frozenset('section article aside nav header footer main body'.split())
LABELLED = SECTIONS | {'figure'}
# The chrome partials that every page copies verbatim (scripts/check.py compares them).
CHROME_PARTIALS = ('_partials/header.html', '_partials/footer.html')
DEFAULT_PREVIEW = 'http://127.0.0.1:8765'


class Refused(Exception):
    """A request that breaks the contract: nothing is changed or written."""

    def __init__(self, messages):
        super().__init__('\n'.join(messages))
        self.messages = list(messages)


def collapse(text):
    return ' '.join((text or '').split())


def clip(text, limit):
    return text if len(text) <= limit else text[: limit - 1].rstrip() + '…'


def plural(n, word, many=None):
    return f'{n} {word if n == 1 else (many or word + "s")}'


def question_key(question):
    """The decision key: the first 8 hex digits of the SHA-1 of the collapsed question."""
    return hashlib.sha1(collapse(question).encode('utf-8')).hexdigest()[:8]


def esc_text(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def esc_attr(text, quote):
    text = text.replace('&', '&amp;')
    if quote == "'":
        return text.replace("'", '&#39;')
    return text.replace('"', '&quot;')


# ---------------------------------------------------------------------------
# Files, byte for byte
# ---------------------------------------------------------------------------

def read_source(path):
    """A file's text; write_source() writes every byte back unchanged, valid UTF-8 or not."""
    return Path(path).read_bytes().decode('utf-8', errors='surrogateescape')


def write_source(path, text):
    path = Path(path)
    tmp = path.with_name('.' + path.name + '.claims-tmp')
    tmp.write_bytes(text.encode('utf-8', errors='surrogateescape'))
    try:
        shutil.copymode(path, tmp)
    except OSError:
        pass
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Start tags, attribute by attribute
# ---------------------------------------------------------------------------

_TAG_NAME_RE = re.compile(r'<([^\t\n\f\r />]+)')
_ATTR_RE = re.compile(
    r'(?P<ws>[\t\n\f\r ]+)'
    r'(?P<name>[^\t\n\f\r />"\'=][^\t\n\f\r />=]*)'
    r'(?:[\t\n\f\r ]*=[\t\n\f\r ]*'
    r'(?P<value>"[^"]*"|\'[^\']*\'|[^\t\n\f\r >"\'=`<][^\t\n\f\r >]*))?')
_TAG_END_RE = re.compile(r'[\t\n\f\r ]*/?>')


class Attr(NamedTuple):
    name: str           # lower case, as the parser reports it
    value: str | None   # decoded; None for a bare attribute
    start: int          # offset in the start tag of the whitespace before the name
    end: int            # offset just past the value (or the name)
    vstart: int | None  # offset of the value's first character, inside any quotes
    vend: int | None
    quote: str | None   # '"', "'", '' (unquoted) or None (no value)


def parse_start_tag(raw):
    """The attributes of a start tag (its text from "<" to ">"), or None if it is not
    plain name="value" pairs separated by whitespace."""
    m = _TAG_NAME_RE.match(raw or '')
    if not m:
        return None
    pos, attrs = m.end(), []
    while True:
        t = _TAG_END_RE.match(raw, pos)
        if t and t.end() == len(raw):
            return attrs
        a = _ATTR_RE.match(raw, pos)
        if not a:
            return None
        value = vstart = vend = quote = None
        v = a.group('value')
        if v is not None:
            if v[:1] in ('"', "'"):
                quote, vstart, vend = v[0], a.start('value') + 1, a.end('value') - 1
            else:
                quote, vstart, vend = '', a.start('value'), a.end('value')
            value = html.unescape(raw[vstart:vend])
        attrs.append(Attr(a.group('name').lower(), value, a.start(), a.end(), vstart, vend, quote))
        pos = a.end()


def tag_name_end(raw):
    m = _TAG_NAME_RE.match(raw or '')
    return m.end() if m else 1


def _attrs_agree(node, attrs):
    """Whether our reading of a start tag agrees with html.parser's."""
    mine = {}
    for a in attrs:
        mine.setdefault(a.name, a.value)
    return mine == node.attrs


# ---------------------------------------------------------------------------
# Claims, as found in a page's source
# ---------------------------------------------------------------------------

class Placeholder(NamedTuple):
    name: str           # decoded, brackets included: "[notice period]"
    start: int          # source offsets of the bracketed text as written
    end: int
    quote: str | None   # None in text; the attribute's quote inside an attribute value


class Claim:
    """One element that carries data-confirm."""

    def __init__(self, page, node, index, number):
        self.page = page
        self.node = node
        self.index = index          # 0-based, every claim on the page in document order
        self.number = number        # 1-based as the review overlay numbers them; None in <template>/<noscript>
        self.tag = node.tag
        self.line = node.line
        self.start = node.start
        self.end = node.end
        self.close = node.close     # "<" of the end tag, or None
        self.inner_start = node.start + len(node.raw)
        self.name_end = node.start + tag_name_end(node.raw)
        self.question = collapse(node.attrs.get(CONFIRM))
        self.key = question_key(self.question) if self.question else None
        self.has_tier = TIER in node.attrs
        self.tier = node.attrs.get(TIER) if self.has_tier else None
        self.has_fallback = FALLBACK in node.attrs
        self.fallback = (node.attrs.get(FALLBACK) or '') if self.has_fallback else None
        self.in_head = node.closest(lambda e: e.tag == 'head') is not None
        self.text = claim_text(node)
        self.claim_attrs = []       # Attr, offsets relative to the start tag
        self.other_attrs = []
        self.placeholders = []
        self.problems = []          # contract violations: the claim can't be applied
        self.lint = []              # (level, message) problems its rejection would cause
        self._where = None
        self._validate()

    # -- what it is --
    @property
    def holds_text(self):
        return not self.node.foreign and (self.tag in INLINE_TAGS or self.tag in TEXT_BLOCK_TAGS)

    @property
    def outcome(self):
        """What rejection does: 'remove', 'replace' (a span), 'fill' (a text block), or None if invalid."""
        if self.problems:
            return None
        if self.fallback == '':
            return 'remove'
        return 'replace' if self.tag in INLINE_TAGS else 'fill'

    @property
    def valid_tier(self):
        return self.tier if self.tier in TIERS else None

    @property
    def location(self):
        return f'{self.page.rel}:{self.line}'

    def where(self):
        """(section heading, anchor id, inner label) around the claim."""
        if self._where is None:
            self._where = locate(self.page, self.node)
        return self._where

    # -- the contract --
    def _validate(self):
        node, p = self.node, self.problems
        if not self.question:
            p.append('data-confirm has no question')
        outer = node.parent.closest(lambda e: CONFIRM in e.attrs) if node.parent else None
        if outer is not None:
            p.append(f'it is inside the claim on line {outer.line}; claims never nest, so mark one element')
        if self.tag in NEVER_CLAIM and not node.foreign:
            p.append(f'a claim can’t be the whole <{self.tag}>; mark a smaller element')
        attrs = parse_start_tag(node.raw)
        if attrs is None or not _attrs_agree(node, attrs):
            p.append('its start tag can’t be edited safely: write each attribute as name="value", '
                     'separated by whitespace')
        else:
            for name in CLAIM_ATTRS:
                count = sum(1 for a in attrs if a.name == name)
                if count > 1:
                    p.append(f'{name} is written {count} times; write it once')
            self.claim_attrs = [a for a in attrs if a.name in CLAIM_ATTRS]
            self.other_attrs = [a for a in attrs if a.name not in CLAIM_ATTRS]
        if not self.has_tier:
            p.append('no data-tier: add data-tier="core" (needs the founder’s answer before launch) '
                     'or data-tier="detail" (the page reads fine with the fallback)')
        elif self.tier not in TIERS:
            p.append(f'data-tier="{self.tier or ""}" must be "core" or "detail"')
        if not self.has_fallback:
            p.append('no data-fallback: add the plain text the page shows if the founder says no, '
                     'or data-fallback="" to remove the element')
        else:
            fb = self.fallback
            if TAG_RE.search(fb):
                p.append('data-fallback contains a tag; a fallback is plain text')
            m = PLACEHOLDER_RE.search(fb)
            if m:
                p.append(f'data-fallback contains the placeholder {m.group(0)}; a fallback must stand '
                         'without the founder’s answer')
            if fb != '' and not self.holds_text:
                what = f'SVG <{self.tag}>' if node.foreign else f'<{self.tag}>'
                p.append(f'a non-empty data-fallback needs a <span> or a text block (p, li, dd, td, th, '
                         f'figcaption, caption); {what} can only be removed, with data-fallback=""')
        if not node.empty and node.close is None:
            p.append(f'it has no </{self.tag}> of its own; write the end tag so the claim’s extent is exact')
        self._find_placeholders()

    def _find_placeholders(self):
        page, src = self.page, self.page.source
        own = [(self.start + a.vstart, self.start + a.vend) for a in self.claim_attrs if a.vstart is not None]
        skip = own + [r for r in page.comment_ranges if self.start <= r[0] < self.end]
        inner = [self.node] + list(self.node.iter())
        tags = [(n.start, n.start + len(n.raw), n) for n in inner]
        code = [(n.start, n.end) for n in inner if n.tag in ('script', 'style')]
        for m in PLACEHOLDER_RE.finditer(src, self.start, self.end):
            if any(a <= m.start() < b for a, b in skip + code):
                continue
            name = html.unescape(m.group(0))
            tag = next((t for t in tags if t[0] <= m.start() < t[1]), None)
            if tag is None:
                self.placeholders.append(Placeholder(name, m.start(), m.end(), None))
                continue
            attrs = parse_start_tag(tag[2].raw) or []
            rel_s, rel_e = m.start() - tag[0], m.end() - tag[0]
            hit = next((a for a in attrs if a.vstart is not None and a.vstart <= rel_s and rel_e <= a.vend), None)
            if hit is None:
                self.problems.append(f'the placeholder {name} sits in a tag but outside any attribute value')
            elif hit.quote == '':
                self.problems.append(f'the placeholder {name} is in an unquoted attribute value; put the value in quotes')
            else:
                self.placeholders.append(Placeholder(name, m.start(), m.end(), hit.quote))

    def to_json(self, decision=None):
        section, anchor, within = self.where()
        return {
            'page': self.page.url,
            'page_name': self.page.name,
            'file': self.page.rel,
            'line': self.line,
            'claim': self.number,
            'element': self.tag,
            'section': section,
            'within': within,
            'anchor': anchor,
            'link': self.page.url + (f'#{anchor}' if anchor else ''),
            'key': self.key,
            'decision': decision.id if decision else None,
            'question': self.question,
            'tier': self.tier,
            'text': self.text,
            'fallback': self.fallback,
            'outcome': self.outcome,
            'placeholders': list(dict.fromkeys(ph.name for ph in self.placeholders)),
            'problems': list(self.problems),
            'lint': [f'{lvl}: {msg}' for lvl, msg in self.lint],
        }


def claim_text(node):
    if node.tag == 'meta':
        return collapse(node.attrs.get('content'))
    if node.tag in ('img', 'area', 'input'):
        return collapse(node.attrs.get('alt'))
    cells = [c for c in node.children if isinstance(c, Node) and c.tag in ('td', 'th', 'dt', 'dd')]
    if node.tag in ('tr', 'div') and cells:
        return ' | '.join(t for t in (c.text() for c in cells) if t)
    return node.text()


def _label(node):
    """An element's text with a space at every tag boundary (labels such as "Fig. 2.1" + caption)."""
    parts = []

    def walk(n):
        for ch in n.children:
            if isinstance(ch, Text):
                parts.append(ch.data)
            elif ch.tag not in sitelib.NON_TEXT_TAGS and ch.attrs.get('aria-hidden') != 'true':
                parts.append(' ')
                walk(ch)
                parts.append(' ')
    walk(node)
    return clip(collapse(''.join(parts)), 120)


def _nearest_id(node):
    while node is not None and node.tag != '#document':
        if node.attrs.get('id'):
            return node.attrs['id']
        node = node.parent
    return None


def _owner(node):
    """The nearest sectioning element around a node."""
    for anc in node.ancestors():
        if anc.tag in SECTIONS:
            return anc
    return None


def locate(page, node):
    """(nearest section heading's text, its anchor, the label of a figure, table or note in between)."""
    within = None
    for anc in node.ancestors():
        if anc.tag not in LABELLED:
            continue
        label_el = None
        for ref in (anc.attrs.get('aria-labelledby') or '').split():
            if ref in page.ids:
                label_el = page.ids[ref]
                break
        heading = None
        if label_el is not None and label_el.tag in HEADING_TAGS:
            heading = label_el
        elif anc.tag in SECTIONS:
            for e in anc.iter():
                if e.start >= node.start:
                    break
                if e.tag in HEADING_TAGS and not e.foreign and _owner(e) is anc:
                    heading = e
        if heading is not None:
            anchor = anc.attrs.get('id') or heading.attrs.get('id') or _nearest_id(heading)
            return _label(heading), anchor, within
        if within is None:
            label = _label(label_el) if label_el is not None else clip(collapse(anc.attrs.get('aria-label')), 120)
            if label:
                within = label
    return None, _nearest_id(node), within


class Page:
    """A page's source, parsed, with its claims."""

    def __init__(self, rel, source):
        self.rel = rel
        self.url = sitelib.url_for(rel)
        self.source = source
        self.doc = sitelib.parse_html(source)
        self.title = self.doc.title
        self.name = sitelib.PAGE_NAMES.get(rel) or self.title or self.url
        self.ids = {}
        for e in self.doc.elements:
            i = e.attrs.get('id')
            if i and i not in self.ids:
                self.ids[i] = e
        self.comment_ranges = [(c.start, c.start + len(c.data) + 7) for c in self.doc.comments]
        self.claims = []
        self.stray = []  # (line, message): claim attributes without data-confirm
        number = 0
        for node in self.doc.elements:
            if CONFIRM in node.attrs:
                hidden = node.closest(lambda e: e.tag in ('template', 'noscript')) is not None
                if not hidden:
                    number += 1
                self.claims.append(Claim(self, node, len(self.claims), None if hidden else number))
            elif TIER in node.attrs or FALLBACK in node.attrs:
                names = [a for a in (TIER, FALLBACK) if a in node.attrs]
                self.stray.append((node.line, f'{" and ".join(names)} on <{node.tag}> without data-confirm: '
                                              f'remove {"them" if len(names) > 1 else "it"}, or add the question'))
        lint_page(self)

    @property
    def valid(self):
        return [c for c in self.claims if c.outcome]

    @property
    def invalid(self):
        return [c for c in self.claims if not c.outcome]


class Decision:
    """Every claim that asks one question."""

    def __init__(self, key, question):
        self.key, self.question, self.claims, self.number = key, question, [], 0

    @property
    def id(self):
        return f'D{self.number}'

    @property
    def tiers(self):
        return sorted({c.tier for c in self.claims if c.tier in TIERS})

    @property
    def tier(self):
        """'core', 'detail', 'conflict' (both, in different places) or None (no valid tier yet)."""
        tiers = self.tiers
        return 'conflict' if len(tiers) > 1 else (tiers[0] if tiers else None)

    @property
    def placeholders(self):
        return list(dict.fromkeys(ph.name for c in self.claims for ph in c.placeholders))


GROUP_ORDER = {'core': 0, 'conflict': 0, None: 1, 'detail': 2}
GROUP_TITLES = {
    'core': 'Answer before launch (core)',
    None: 'No tier yet',
    'detail': 'Detail (the page reads fine with the fallback)',
}


def make_decisions(pages):
    """Claims grouped by question: core (and conflicting) first, then no tier, then detail;
    within each group, in order of first appearance on the site."""
    by_key, order = {}, []
    for page in pages:
        for c in page.claims:
            if not c.question:
                continue
            d = by_key.get(c.key)
            if d is None:
                d = by_key[c.key] = Decision(c.key, c.question)
                order.append(d)
            elif d.question != c.question:  # two questions, one key: never seen, but never silent
                c.problems.append(f'its question has the same key ({c.key}) as “{clip(d.question, 60)}”; '
                                  'reword one of them')
                continue
            d.claims.append(c)
    order.sort(key=lambda d: GROUP_ORDER[d.tier])
    for number, d in enumerate(order, 1):
        d.number = number
    return order


class Site:
    """Every published page, parsed, and the decisions its claims make."""

    def __init__(self, root=None):
        self.root = Path(root) if root else sitelib.REPO_ROOT
        self.files = sitelib.publishable_files(self.root)
        self.pages = [Page(rel, read_source(self.root / rel)) for rel in sitelib.html_pages(self.files)]
        self.decisions = make_decisions(self.pages)
        self.by_key = {d.key: d for d in self.decisions}
        self.by_question = {d.question: d for d in self.decisions}

    def claims(self):
        for page in self.pages:
            yield from page.claims

    def partials(self):
        """The header and footer partials, parsed: a claim there must change with the pages."""
        out = []
        for rel in CHROME_PARTIALS:
            path = self.root / rel
            if path.is_file():
                out.append(Page(rel, read_source(path)))
        return out

    def decision_of(self, claim):
        return self.by_key.get(claim.key) if claim.key else None


# ---------------------------------------------------------------------------
# Edits by source offset
# ---------------------------------------------------------------------------

class Edit(NamedTuple):
    start: int
    end: int
    text: str


def _ordered(edits):
    return sorted(edits, key=lambda e: (e.start, e.end))


def apply_edits(source, edits):
    """The source with each edit's range replaced by its text; every other character is kept."""
    out, cursor = [], 0
    for e in _ordered(edits):
        if e.start < cursor:
            raise ValueError(f'overlapping edits at offset {e.start}')
        out.append(source[cursor:e.start])
        out.append(e.text)
        cursor = e.end
    out.append(source[cursor:])
    return ''.join(out)


class OffsetMap:
    """Maps an offset in an edited text back to the source offset it came from."""

    def __init__(self, edits):
        self.starts, self.rows, delta = [], [], 0
        for e in _ordered(edits):
            ns = e.start + delta
            self.starts.append(ns)
            self.rows.append((ns, ns + len(e.text), e.start, e.end))
            delta += len(e.text) - (e.end - e.start)

    def source_offset(self, offset):
        i = bisect_right(self.starts, offset) - 1
        if i < 0:
            return offset
        ns, ne, os_, oe = self.rows[i]
        return os_ if offset < ne else oe + (offset - ne)


class Edited:
    """A page after edits, able to map its lines back to the source's."""

    def __init__(self, page, edits):
        self.page = page
        self.edits = _ordered(edits)
        self.text = apply_edits(page.source, self.edits)
        self.map = OffsetMap(self.edits)
        self._starts = None

    def source_position(self, line, col=None):
        """(line, column) in the source for a 1-based (line, column) in the edited text.
        A position inside inserted text maps to the start of the range it replaced."""
        if not self.edits:
            return line, col
        if self._starts is None:
            self._starts = [0] + [m.end() for m in re.finditer('\n', self.text)]
        if not 1 <= line <= len(self._starts):
            return line, col
        offset = self.map.source_offset(self._starts[line - 1] + max(0, (col or 1) - 1))
        src_line = self.page.doc.line_of(offset)
        src_col = offset - self.page.doc.line_starts[src_line - 1] + 1
        return src_line, (src_col if col is not None else None)

    def source_line(self, line, col=None):
        return self.source_position(line, col)[0]


def _whole_lines(src, start, end):
    """Widen a range to whole lines (line break included) when only spaces or tabs share them."""
    line_start = src.rfind('\n', 0, start) + 1
    nl = src.find('\n', end)
    line_end = len(src) if nl < 0 else nl
    if src[line_start:start].strip(' \t') == '' and src[end:line_end].strip(' \t\r') == '':
        return line_start, (len(src) if nl < 0 else nl + 1)
    return start, end


def _attr_removals(claim):
    return [Edit(claim.start + a.start, claim.start + a.end, '') for a in claim.claim_attrs]


def reject_edits(claim, annotate=False):
    """The edits that reject a claim: it becomes its fallback (see the contract)."""
    outcome = claim.outcome
    if outcome is None:
        raise Refused([f'{claim.location}: {msg}' for msg in claim.problems])
    if outcome == 'remove':
        if annotate:
            return [Edit(claim.start, claim.end, f'<!--mcr-safe:{claim.index}-->')]
        start, end = _whole_lines(claim.page.source, claim.start, claim.end)
        return [Edit(start, end, '')]
    text = esc_text(claim.fallback)
    if outcome == 'replace':
        if annotate:
            text = f'<span data-mcr-safe="{claim.index}">{text}</span>'
        return [Edit(claim.start, claim.end, text)]
    edits = _attr_removals(claim)
    if annotate:
        edits.append(Edit(claim.name_end, claim.name_end, f' data-mcr-safe="{claim.index}"'))
    edits.append(Edit(claim.inner_start, claim.close, text))
    return edits


def confirm_edits(claim, values):
    """The edits that confirm a claim with the founder's placeholder values."""
    if claim.problems:
        raise Refused([f'{claim.location}: {msg}' for msg in claim.problems])
    edits = _attr_removals(claim)
    for ph in claim.placeholders:
        value = values[ph.name]
        edits.append(Edit(ph.start, ph.end, esc_text(value) if ph.quote is None else esc_attr(value, ph.quote)))
    if claim.tag == 'span' and not claim.node.foreign and not claim.other_attrs:
        edits = [e for e in edits if not claim.start <= e.start < claim.inner_start]
        edits += [Edit(claim.start, claim.inner_start, ''), Edit(claim.close, claim.end, '')]
    return edits


def keep_edits(claim, annotate=False):
    """A claim left as written (it breaks the contract); in review mode it is tagged for the overlay."""
    return [Edit(claim.name_end, claim.name_end, f' data-mcr-safe="{claim.index}"')] if annotate else []


def safe_edit(page, annotate=False):
    """The launch-safe edition of a page: every valid claim rejected, every invalid one kept."""
    edits = []
    for c in page.claims:
        edits += reject_edits(c, annotate) if c.outcome else keep_edits(c, annotate)
    return Edited(page, edits)


# ---------------------------------------------------------------------------
# The launch-safe lint: what a rejection would break
# ---------------------------------------------------------------------------

BLOCKISH = frozenset('p li dd dt td th figcaption caption h1 h2 h3 h4 h5 h6 blockquote label legend summary'.split())
LIST_TAGS = frozenset(('ul', 'ol', 'menu'))
ROW_GROUPS = frozenset(('thead', 'tbody', 'tfoot'))
LABEL_ONLY = HEADING_TAGS | {'hgroup', 'figcaption', 'caption', 'legend', 'summary'}
BOXES = frozenset('section article aside figure nav header footer blockquote details fieldset'.split())
SENTINEL_RE = re.compile('[-]')
_RUN_WORD = re.compile(r'\w')


def _meaningful(child):
    if isinstance(child, Text):
        return bool(child.data.strip())
    return child.tag not in ('br', 'wbr', 'script', 'template')


def _rank(item):
    return int(item.tag[1]) if isinstance(item, Node) and item.tag in HEADING_TAGS else None


def _orphan_headings(seq):
    out = set()
    for i, item in enumerate(seq):
        r = _rank(item)
        if r is None:
            continue
        nxt = seq[i + 1] if i + 1 < len(seq) else None
        if nxt is None or (_rank(nxt) is not None and _rank(nxt) <= r):
            out.add(id(item))
    return out


def _pairing(els):
    """A problem with dt/dd order among a description list's (or row wrapper's) children, or None."""
    seq = [e for e in els if e.tag in ('dt', 'dd')]
    i = 0
    while i < len(seq):
        if seq[i].tag != 'dt':
            return 'a <dd> without a <dt> before it'
        first = seq[i]
        while i < len(seq) and seq[i].tag == 'dt':
            i += 1
        if i >= len(seq) or seq[i].tag != 'dd':
            return f'the label <dt> “{clip(first.text(), 40)}” without its <dd>'
        while i < len(seq) and seq[i].tag == 'dd':
            i += 1
    return None


def _cells(row, gone=frozenset()):
    total = 0
    for c in row.children:
        if isinstance(c, Node) and c.tag in ('td', 'th') and id(c) not in gone:
            try:
                total += max(1, int(c.attrs.get('colspan') or 1))
            except ValueError:
                total += 1
    return total


def _is_label(child):
    return isinstance(child, Node) and (child.tag in LABEL_ONLY or child.attrs.get('aria-hidden') == 'true')


def _structure(page, removed, sink):
    """FAIL/WARN problems from removed elements, filed under the claims that cause them."""
    gone = {id(c.node) for c in removed}
    parents = {}
    for c in removed:
        parents.setdefault(id(c.node.parent), (c.node.parent, []))[1].append(c)
    for parent, cs in parents.values():
        add = sink.setdefault(cs[0].index, []).append
        tag = parent.tag
        before = [ch for ch in parent.children if _meaningful(ch)]
        after = [ch for ch in before if not (isinstance(ch, Node) and id(ch) in gone)]
        els_before = [ch for ch in before if isinstance(ch, Node)]
        els_after = [ch for ch in after if isinstance(ch, Node)]
        where = f'<{tag}> (line {parent.line})'
        lines = sorted({c.line for c in cs})
        if len(cs) == 1:
            verb = 'removing it'
        elif len(lines) == 1:
            verb = f'removing the {len(cs)} claims on line {lines[0]}'
        else:
            verb = f'removing the claims on lines {", ".join(map(str, lines[:-1]))} and {lines[-1]}'
        if not after:
            add(('FAIL', f'{verb} leaves {where} empty; make the <{tag}> itself, or a larger element, the claim'))
            continue
        if tag in LIST_TAGS and not any(e.tag == 'li' for e in els_after):
            add(('FAIL', f'{verb} leaves the list {where} with no items'))
        if tag in ROW_GROUPS and not any(e.tag == 'tr' for e in els_after):
            add(('FAIL', f'{verb} leaves {where} with no rows'))
        if tag == 'tr':
            if not any(e.tag in ('td', 'th') for e in els_after):
                add(('FAIL', f'{verb} leaves the row {where} with no cells'))
            else:
                table = parent.closest(lambda e: e.tag == 'table')
                widths = [_cells(r) for r in (table.iter() if table else []) if r.tag == 'tr' and r is not parent]
                want = max(set(widths), key=widths.count) if widths else _cells(parent)
                have = _cells(parent, gone)
                if have != want:
                    add(('WARN', f'{verb} leaves the row {where} with {plural(have, "cell")} where the table’s '
                                 f'other rows have {want}'))
        if tag == 'dl' or (tag == 'div' and parent.parent is not None and parent.parent.tag == 'dl'):
            problem = _pairing(els_after)
            if problem and not _pairing(els_before):
                add(('FAIL', f'{verb} leaves {problem} in {where}'))
        if tag in BOXES and all(_is_label(ch) for ch in after) and not all(_is_label(ch) for ch in before):
            add(('FAIL', f'{verb} leaves only a heading or caption in {where}'))
        orphans = _orphan_headings(after) - _orphan_headings(before)
        for item in after:
            if id(item) in orphans:
                add(('FAIL', f'{verb} leaves the heading <{item.tag}> “{clip(item.text(), 50)}” (line {item.line}) '
                             'with nothing under it'))


def _junction(left, right):
    """Problems where two pieces of text meet: (kind, description)."""
    l, r = left.rstrip(), right.lstrip()
    if not l or not r:
        return []
    gap = len(l) != len(left) or len(r) != len(right)
    out = []
    if gap and r[0] in ',.;:!?)]':
        out.append(('space', f'a space before “{r[0]}”'))
    if not gap and _RUN_WORD.match(l[-1]) and _RUN_WORD.match(r[0]):
        out.append(('run', 'two words run together'))
    if (l[-1] in ',;:' and r[0] in ',.;:') or (l[-1] == '.' and r[0] == '.' and not l.endswith('..')):
        out.append(('double', f'doubled punctuation “{l[-1]}{r[0]}”'))
    if l[-1] in '([' and r[0] in ')]':
        out.append(('brackets', 'empty brackets'))
    return out


def _window(text, start, end):
    return SENTINEL_RE.sub('', text[max(0, start):max(0, end)])


def _edges(page, claims_, sink):
    """Problems at the edges of each rejected claim, found by comparing the page text before
    and after with markers (private-use characters) at the claim's edges."""
    src = page.source
    if SENTINEL_RE.search(src) or 3 * len(page.claims) > 0x18FF:
        return
    mark = lambda i, k: chr(0xE000 + 3 * i + k)  # noqa: E731
    before, after = [], []
    for c in claims_:
        i = c.index
        if c.outcome == 'fill':
            before += [Edit(c.inner_start, c.inner_start, mark(i, 0)), Edit(c.close, c.close, mark(i, 1))]
            after.append(Edit(c.inner_start, c.close, mark(i, 0) + esc_text(c.fallback) + mark(i, 1)))
        else:
            before += [Edit(c.start, c.start, mark(i, 0)), Edit(c.end, c.end, mark(i, 1))]
            text = mark(i, 2) if c.outcome == 'remove' else mark(i, 0) + esc_text(c.fallback) + mark(i, 1)
            after.append(Edit(c.start, c.end, text))
    emptied = set()  # blocks already reported as left with no text
    doc0 = sitelib.parse_html(apply_edits(src, before))
    doc1 = sitelib.parse_html(apply_edits(src, after))
    s0, s1 = doc0.text_stream(), doc1.text_stream()
    t0, t1 = s0.text, s1.text
    for c in claims_:
        if c.in_head:
            continue
        i = c.index
        found = sink.setdefault(i, [])
        o0, e0 = t0.find(mark(i, 0)), t0.find(mark(i, 1))
        if o0 < 0 or e0 < 0:
            continue
        inner0 = _window(t0, o0 + 1, e0)
        old = {k for a, b in ((_window(t0, o0 - 80, o0), inner0), (inner0, _window(t0, e0 + 1, e0 + 81)))
               for k, _ in _junction(a, b)}
        if c.outcome == 'remove':
            p = t1.find(mark(i, 2))
            if p < 0:
                continue
            pairs, verb, anchor = [(_window(t1, p - 80, p), _window(t1, p + 1, p + 81))], 'removing it', p
        else:
            o1, e1 = t1.find(mark(i, 0)), t1.find(mark(i, 1))
            if o1 < 0 or e1 < 0:
                continue
            inner = _window(t1, o1 + 1, e1)
            pairs = [(_window(t1, o1 - 80, o1), inner), (inner, _window(t1, e1 + 1, e1 + 81))]
            verb, anchor = 'its fallback', o1
        for a, b in pairs:
            whats = [what for kind, what in _junction(a, b) if kind not in old]
            if whats:  # one line per junction, naming everything wrong there
                ctx = ' '.join((a[-32:] + '‸' + b[:32]).split())
                found.append(('FAIL', f'{verb} leaves {" and ".join(whats)}: “{ctx}”'))
        if c.outcome == 'fill':
            continue
        # the block the claim sits in: does it now end in a colon, or hold no text?
        node, _ = s1.locate(anchor)
        block1 = node.parent.closest(lambda e: e.tag in BLOCKISH) if node is not None and node.parent else None
        block0 = c.node.parent.closest(lambda e: e.tag in BLOCKISH) if c.node.parent else None
        if block1 is None or block0 is None:
            continue
        text1 = SENTINEL_RE.sub('', block1.text()).strip()
        text0 = block0.text().strip()
        if text0 and not text1:
            # once per block, and not when the structure check already said it is empty
            here = f'<{block0.tag}> (line {block0.line})'
            said = any(f'{here} empty' in msg for v in sink.values() for _, msg in v)
            if id(block0) not in emptied and not said and not any('empty' in msg for _, msg in found):
                found.append(('FAIL', f'{verb} leaves {here} with no text'))
            emptied.add(id(block0))
        elif text1.endswith(':') and not text0.endswith(':'):
            found.append(('FAIL', f'{verb} leaves <{block0.tag}> (line {block0.line}) ending in a colon: '
                                  f'“…{text1[-40:]}”'))


def lint(page, rejected):
    """{claim index: [(level, message)]}: what rejecting these (valid) claims together would break."""
    sink = {}
    rejected = [c for c in rejected if c.outcome]
    if rejected:
        _structure(page, [c for c in rejected if c.outcome == 'remove'], sink)
        try:
            _edges(page, rejected, sink)
        except ValueError:
            pass
    return {i: v for i, v in sink.items() if v}


def lint_page(page):
    """Fill claim.lint for every valid claim, as if all of them were rejected at once
    (the launch-safe edition)."""
    for i, found in lint(page, page.valid).items():
        page.claims[i].lint = found


# ---------------------------------------------------------------------------
# The register
# ---------------------------------------------------------------------------

def summary(site):
    """Counts for the register, the claims page and the overlay."""
    claims_ = list(site.claims())
    groups = {}
    for d in site.decisions:
        key = 'core' if d.tier in ('core', 'conflict') else d.tier
        g = groups.setdefault(key, {'decisions': 0, 'claims': 0})
        g['decisions'] += 1
        g['claims'] += len(d.claims)
    names = {}
    for d in site.decisions:
        for c in d.claims:
            for ph in c.placeholders:
                names.setdefault(ph.name, set()).add(d.key)
    places = sum(len(c.placeholders) for c in claims_)
    return {
        'claims': len(claims_),
        'decisions': len(site.decisions),
        'core': groups.get('core', {'decisions': 0, 'claims': 0}),
        'detail': groups.get('detail', {'decisions': 0, 'claims': 0}),
        'no_tier': groups.get(None, {'decisions': 0, 'claims': 0}),
        'conflicting_tiers': sum(1 for d in site.decisions if d.tier == 'conflict'),
        'placeholders': {'names': len(names), 'places': places,
                         'decisions': len({k for v in names.values() for k in v})},
        'outcomes': {
            'replace_text': sum(1 for c in claims_ if c.outcome in ('replace', 'fill')),
            'remove': sum(1 for c in claims_ if c.outcome == 'remove'),
            'invalid': sum(1 for c in claims_ if c.outcome is None),
            'missing_fallback': sum(1 for c in claims_ if not c.has_fallback),
            'missing_tier': sum(1 for c in claims_ if not c.has_tier),
        },
        'lint': {'FAIL': sum(1 for c in claims_ for lvl, _ in c.lint if lvl == 'FAIL'),
                 'WARN': sum(1 for c in claims_ for lvl, _ in c.lint if lvl == 'WARN')},
        'pages': {p.url: len(p.claims) for p in site.pages if p.claims},
    }


def register_data(site):
    now = dt.datetime.now().astimezone()
    stray = [{'file': p.rel, 'line': line, 'problem': msg} for p in site.pages for line, msg in p.stray]
    no_question = [{'file': c.page.rel, 'line': c.line, 'problem': 'data-confirm has no question'}
                   for c in site.claims() if not c.question]
    return {
        'generated': now.isoformat(timespec='seconds'),
        'root': str(site.root),
        'contract': 'CLAIM MARKUP v2 (see scripts/claims.py)',
        'summary': summary(site),
        'decisions': [{
            'id': d.id,
            'number': d.number,
            'key': d.key,
            'question': d.question,
            'tier': d.tier,
            'placeholders': d.placeholders,
            'places': [c.to_json(d) for c in d.claims],
        } for d in site.decisions],
        'problems': stray + no_question,
    }


def answers_template(site):
    return [{'key': d.key, 'id': d.id, 'tier': d.tier, 'question': d.question, 'answer': None,
             'values': {name: '' for name in d.placeholders}} for d in site.decisions]


def _md_inline(text):
    return text.replace('\\', '\\\\').replace('*', '\\*').replace('_', '\\_').replace('`', '\\`') \
               .replace('[', '\\[').replace(']', '\\]').replace('<', '&lt;').replace('>', '&gt;')


def _fallback_words(c):
    if not c.has_fallback:
        return '**no fallback yet** (the page owner must add data-fallback)'
    if c.outcome is None and c.fallback is not None and c.fallback != '' and not c.holds_text:
        return f'“{_md_inline(c.fallback)}” (**refused**: this element can only be removed)'
    if c.fallback == '':
        return 'removed'
    return f'“{_md_inline(c.fallback)}”'


def register_markdown(site, data, base=DEFAULT_PREVIEW):
    s = data['summary']
    when = dt.datetime.fromisoformat(data['generated'])
    out = ['# Claims register', '',
           f'MidasCode.AI · read from `{data["root"]}` on {when.day} {when:%B %Y at %H:%M}. '
           'Made by `python3 scripts/claims.py register`; make it again after any page edit, '
           'because decision numbers (D1, D2 ...) follow the pages. The key beside each '
           'decision (8 characters) stays the same while its question does.', '']
    out.append(f'**{s["claims"]} claims in {s["decisions"]} decisions.** '
               f'{s["core"]["decisions"]} core ({s["core"]["claims"]} claims): answer these before launch. '
               f'{s["detail"]["decisions"]} detail ({s["detail"]["claims"]} claims): the page reads fine '
               'with the fallback, so they can wait.'
               + (f' {s["no_tier"]["decisions"]} decisions ({s["no_tier"]["claims"]} claims) have no tier yet.'
                  if s['no_tier']['decisions'] else '')
               + (f' {s["conflicting_tiers"]} questions carry both tiers.' if s['conflicting_tiers'] else ''))
    out.append('')
    o = s['outcomes']
    out.append(f'If nothing is answered, {o["replace_text"]} claims show their fallback text and {o["remove"]} '
               f'are removed (the launch-safe edition). '
               + (f'{o["invalid"]} claims can’t be handled yet ({o["missing_fallback"]} without a fallback, '
                  f'{o["missing_tier"]} without a tier, or another problem below). ' if o['invalid'] else '')
               + f'{s["placeholders"]["names"]} placeholders appear in {s["placeholders"]["places"]} places '
               f'across {s["placeholders"]["decisions"]} decisions; each needs a value only if you confirm it.')
    out.append('')
    out.append('How to answer: copy `answers-template.json`, set `"answer"` to `"confirm"` or `"reject"` for '
               'each decision you settle (leave `null` for the rest), fill the `"values"` of any you confirm, '
               'then run `python3 scripts/claims.py apply answers.json --dry-run` to see every change, and again '
               'without `--dry-run` to make them. A confirmed claim keeps its text; a rejected one becomes its '
               f'fallback everywhere it appears. Links open the local preview at {base}: '
               'add `?claims=safe` to any page to read it launch-safe.')
    out.append('')
    groups = [(GROUP_TITLES['core'], [d for d in site.decisions if d.tier in ('core', 'conflict')]),
              (GROUP_TITLES[None], [d for d in site.decisions if d.tier is None]),
              (GROUP_TITLES['detail'], [d for d in site.decisions if d.tier == 'detail'])]
    for title, ds in groups:
        if not ds:
            continue
        n = sum(len(d.claims) for d in ds)
        out.append(f'## {title}: {len(ds)} decisions, {n} places')
        out.append('')
        for d in ds:
            tier = {'conflict': 'core and detail (pick one)', None: 'no tier yet'}.get(d.tier, d.tier)
            places = len(d.claims)
            out.append(f'### {d.id} · {_md_inline(d.question)}')
            out.append('')
            out.append(f'Key `{d.key}` · {tier} · {places} {"place" if places == 1 else "places"}'
                       + (f' · values needed if confirmed: {", ".join("`" + p + "`" for p in d.placeholders)}'
                          if d.placeholders else ''))
            out.append('')
            for c in d.claims:
                section, anchor, within = c.where()
                label = c.page.name + (f' › {section}' if section else '') + (f' › {within}' if within else '')
                link = f'{base}{c.page.url}' + (f'#{anchor}' if anchor else '')
                out.append(f'- [{_md_inline(label)}]({link}) · `{c.page.rel}:{c.line}` · `<{c.tag}>`'
                           + (f' · {c.tier}' if c.tier and d.tier == 'conflict' else ''))
                out.append(f'  - Says: “{_md_inline(clip(c.text, 400))}”' if c.text else '  - Says: (no text)')
                out.append(f'  - If not confirmed: {_fallback_words(c)}')
                for msg in c.problems:
                    out.append(f'  - Problem: {_md_inline(msg)}')
                for lvl, msg in c.lint:
                    out.append(f'  - {"Problem" if lvl == "FAIL" else "Note"} if not confirmed: {_md_inline(msg)}')
            out.append('')
    if data['problems']:
        out.append('## Problems outside the decisions')
        out.append('')
        for p in data['problems']:
            out.append(f'- `{p["file"]}:{p["line"]}`: {_md_inline(p["problem"])}')
        out.append('')
    return '\n'.join(out)


# ---------------------------------------------------------------------------
# Answers
# ---------------------------------------------------------------------------

class Answer(NamedTuple):
    decision: Decision
    action: str          # 'confirm' or 'reject'
    values: dict
    source: str          # where in ANSWERS.json, for messages


def load_answers(path, site):
    """Parse and check ANSWERS.json against the site; raise Refused on any problem."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise Refused([f'{path}: cannot read it as JSON: {exc}'])
    if isinstance(data, dict):
        data = data.get('answers', data.get('decisions'))
    if not isinstance(data, list):
        raise Refused([f'{path}: expected a list of {{"key" or "question", "answer", "values"}} entries'])
    problems, answers, seen, skipped = [], [], {}, 0
    for i, entry in enumerate(data, 1):
        where = f'entry {i}'
        if not isinstance(entry, dict):
            problems.append(f'{where}: not an object')
            continue
        key, question = entry.get('key'), entry.get('question')
        if key is not None and not isinstance(key, str) or question is not None and not isinstance(question, str):
            problems.append(f'{where}: "key" and "question" must be strings')
            continue
        d = None
        if key:
            key = key.strip().lower()
            d = site.by_key.get(key)
            if d is None:
                problems.append(f'{where}: no decision on the site has key {key} (was its question edited? '
                                'make the register again)')
                continue
            where = f'{where} ({d.id}, key {key})'
            if question and collapse(question) != d.question:
                problems.append(f'{where}: "question" is not this key’s question: “{clip(d.question, 80)}”')
                continue
        elif question:
            d = site.by_question.get(collapse(question))
            if d is None:
                problems.append(f'{where}: no claim on the site asks “{clip(collapse(question), 80)}”')
                continue
            where = f'{where} ({d.id}, key {d.key})'
        else:
            problems.append(f'{where}: give "key" or "question"')
            continue
        answer = entry.get('answer')
        if answer is None or (isinstance(answer, str) and not answer.strip()):
            skipped += 1
            continue
        action = answer.strip().lower() if isinstance(answer, str) else None
        if action not in ('confirm', 'reject'):
            problems.append(f'{where}: "answer" is {json.dumps(answer)}; use "confirm", "reject" or null')
            continue
        if d.key in seen:
            problems.append(f'{where}: {d.id} is already answered in {seen[d.key]}')
            continue
        seen[d.key] = where
        raw_values = entry.get('values') or {}
        if not isinstance(raw_values, dict):
            problems.append(f'{where}: "values" must be an object of "[placeholder]": "value"')
            continue
        values = {}
        for name, value in raw_values.items():
            name = name.strip()
            if not name.startswith('['):
                name = f'[{name}]'
            if not isinstance(value, str):
                problems.append(f'{where}: the value of {name} must be a string')
                continue
            values[name] = value.strip()
        needed = d.placeholders
        if action == 'reject':
            given = [n for n, v in values.items() if v]
            if given:
                problems.append(f'{where}: "reject" with values for {", ".join(given)}; a rejected claim '
                                'shows its fallback, so give values only with "confirm"')
                continue
        else:
            for name in needed:
                if not values.get(name):
                    problems.append(f'{where}: confirm needs a value for {name}')
            for name, value in values.items():
                if name not in needed:
                    problems.append(f'{where}: {name} is not a placeholder of this decision'
                                    + (f' (it has {", ".join(needed)})' if needed else ' (it has none)'))
                elif TAG_RE.search(value):
                    problems.append(f'{where}: the value of {name} contains a tag; values are plain text')
                elif PLACEHOLDER_RE.search(value):
                    problems.append(f'{where}: the value of {name} is itself a placeholder')
        for c in d.claims:
            for msg in c.problems:
                problems.append(f'{where}: {c.location}: {msg}')
        answers.append(Answer(d, action, values, where))
    if problems:
        raise Refused(problems)
    return answers, skipped


def plan_apply(site, answers, reject_unanswered=False):
    """Edits per file for a set of answers; Refused if anything breaks the contract."""
    actions = {a.decision.key: a for a in answers}
    if reject_unanswered:
        problems = []
        for d in site.decisions:
            if d.key in actions:
                continue
            for c in d.claims:
                problems += [f'{d.id} (key {d.key}, unanswered): {c.location}: {m}' for m in c.problems]
            actions[d.key] = Answer(d, 'reject', {}, 'unanswered')
        if problems:
            raise Refused(problems)
    pages = list(site.pages) + site.partials()
    plan, problems = [], []
    for page in pages:
        edits, changes, rejected = [], [], []
        for c in page.claims:
            a = actions.get(c.key) if c.key else None
            if a is None:
                continue
            if c.problems:
                problems += [f'{a.source}: {c.location}: {m}' for m in c.problems]
                continue
            if a.action == 'confirm':
                missing = [ph.name for ph in c.placeholders if not a.values.get(ph.name)]
                if missing:
                    problems.append(f'{a.source}: {c.location}: no value for {", ".join(missing)}')
                    continue
                edits += confirm_edits(c, a.values)
            else:
                edits += reject_edits(c)
                rejected.append(c)
            changes.append((c, a))
        if not changes:
            continue
        for index, found in lint(page, rejected).items():  # what these rejections would break
            c = page.claims[index]
            for lvl, msg in found:
                if lvl == 'FAIL':
                    problems.append(f'{actions[c.key].source}: {c.location}: {msg}; fix the claim’s scope first')
        plan.append((page, Edited(page, edits), changes))
    if problems:
        raise Refused(problems)
    return plan


def describe(c, a):
    """One line saying what applying an answer does to one claim."""
    if a.action == 'confirm':
        bits = ['confirmed: the three attributes go']
        if c.placeholders:
            bits.append('placeholders filled: ' + ', '.join(f'{ph.name} = “{a.values[ph.name]}”' for ph in c.placeholders))
        if c.tag == 'span' and not c.other_attrs:
            bits.append('the <span> is unwrapped')
        return '; '.join(bits)
    if c.outcome == 'remove':
        return f'rejected: <{c.tag}> removed (“{clip(c.text, 70)}”)'
    if c.outcome == 'replace':
        return f'rejected: <span> replaced by “{clip(c.fallback, 90)}”'
    return f'rejected: <{c.tag}> now reads “{clip(c.fallback, 90)}”'


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _out_dir(site, out, purpose):
    out = Path(out).expanduser().resolve()
    root = site.root.resolve()
    if out == root or root in out.parents and sitelib.is_publishable_path(out.relative_to(root).as_posix()):
        raise Refused([f'{out} is inside the published site; GitHub Pages would publish the {purpose}. '
                       'Choose a folder outside the repository, or one whose name starts with "_"'])
    if out in root.parents:
        raise Refused([f'{out} contains the repository; choose another folder'])
    return out


def cmd_list(site, args):
    rows = [c for c in site.claims()
            if args.tier is None or (c.valid_tier or 'none') == args.tier]
    if args.json:
        print(json.dumps([c.to_json(site.decision_of(c)) for c in rows], ensure_ascii=False, indent=2))
        return 0
    for c in rows:
        d = site.decision_of(c)
        head = f'{c.page.rel}:{c.line}  <{c.tag}>  {c.tier or "no tier"}' + (f'  {d.id} {d.key}' if d else '')
        print(head)
        print(f'  question: {c.question or "(none)"}')
        print(f'  text:     {c.text or "(no text)"}')
        if not c.has_fallback:
            print('  fallback: (none yet)')
        else:
            print('  fallback: ' + ('(removed)' if c.fallback == '' else c.fallback))
        for msg in c.problems:
            print(f'  problem:  {msg}')
        for lvl, msg in c.lint:
            print(f'  {"problem" if lvl == "FAIL" else "note"}:  if rejected, {msg}')
    n_core = sum(1 for c in rows if c.valid_tier == 'core')
    n_detail = sum(1 for c in rows if c.valid_tier == 'detail')
    if args.tier is None:
        print(f'{plural(len(rows), "claim")}: {n_core} core, {n_detail} detail, '
              f'{len(rows) - n_core - n_detail} with no valid tier.', file=sys.stderr)
    else:
        total = sum(1 for _ in site.claims())
        verb = ('has' if len(rows) == 1 else 'have') if args.tier == 'none' else ('is' if len(rows) == 1 else 'are')
        what = 'no valid tier' if args.tier == 'none' else args.tier
        print(f'{len(rows)} of {plural(total, "claim")} {verb} {what}.', file=sys.stderr)
    return 1 if any(c.problems or any(l == 'FAIL' for l, _ in c.lint) for c in rows) else 0


def cmd_register(site, args):
    out = _out_dir(site, args.out, 'register')
    out.mkdir(parents=True, exist_ok=True)
    data = register_data(site)
    (out / 'claims.json').write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (out / 'claims.md').write_text(register_markdown(site, data, args.base) + '\n', encoding='utf-8')
    (out / 'answers-template.json').write_text(
        json.dumps(answers_template(site), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    s = data['summary']
    print(f'{plural(s["claims"], "claim")} in {plural(s["decisions"], "decision")}: {s["core"]["decisions"]} core, '
          f'{s["detail"]["decisions"]} detail, {s["no_tier"]["decisions"]} with no tier yet; '
          f'{plural(s["placeholders"]["names"], "placeholder")} in {plural(s["placeholders"]["places"], "place")}.')
    print(f'Wrote {out / "claims.md"}, {out / "claims.json"} and {out / "answers-template.json"}.')
    bad = s['outcomes']['invalid'] + len(data['problems'])
    if bad:
        print(f'{plural(bad, "claim or element", "claims or elements")} break the contract; see "Problem" lines in claims.md.')
    return 1 if bad else 0


def cmd_safe(site, args):
    out = _out_dir(site, args.out, 'launch-safe edition')
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Refused([f'{out} exists and is not an empty folder; choose a new or empty one'])
    problems = [f'{c.location}: {m}' for c in site.claims() for m in c.problems]
    problems += [f'{p.rel}:{line}: {m}' for p in site.pages for line, m in p.stray]
    if problems:
        raise Refused(problems + [f'{plural(len(problems), "problem")}: the launch-safe edition needs every claim '
                                  'to follow the contract (scripts/claims.py, top of the file)'])
    edited = {p.rel: safe_edit(p) for p in site.pages}
    out.mkdir(parents=True, exist_ok=True)
    for rel in site.files:
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if rel in edited:
            dest.write_bytes(edited[rel].text.encode('utf-8', errors='surrogateescape'))
        else:
            shutil.copy2(site.root / rel, dest)
    claims_ = list(site.claims())
    replaced = sum(1 for c in claims_ if c.outcome in ('replace', 'fill'))
    removed = sum(1 for c in claims_ if c.outcome == 'remove')
    lint = [(lvl, c, msg) for c in claims_ for lvl, msg in c.lint]
    for lvl, c, msg in lint:
        print(f'{lvl}  {c.location}  {msg}')
    print(f'Launch-safe edition: {plural(replaced, "claim")} replaced by fallback text and {removed} removed, on '
          f'{plural(sum(1 for p in site.pages if p.claims), "page")}; {plural(len(site.files), "file")} written to {out}.')
    fails = sum(1 for lvl, _, _ in lint if lvl == 'FAIL')
    if fails:
        print(f'{plural(fails, "place")} read badly in this edition (FAIL above): fix the claims’ scope.')
    return 1 if fails else 0


def cmd_apply(site, args):
    answers, skipped = load_answers(args.answers, site)
    plan = plan_apply(site, answers, args.reject_unanswered)
    confirmed = sum(1 for a in answers if a.action == 'confirm')
    by_decision = {}
    for page, edited, changes in plan:
        for c, a in changes:
            by_decision.setdefault(a.decision.key, (a, []))[1].append((c, page))
    for key, (a, places) in sorted(by_decision.items(), key=lambda kv: kv[1][0].decision.number):
        d = a.decision
        print(f'{d.id} {d.key} {a.action}{" (unanswered)" if a.source == "unanswered" else ""}: {clip(d.question, 110)}')
        for c, page in places:
            print(f'  {c.location}  {describe(c, a)}')
    files = [page.rel for page, _, _ in plan]
    places = sum(len(changes) for _, _, changes in plan)
    rejected = len(by_decision) - sum(1 for a, _ in by_decision.values() if a.action == 'confirm')
    print(f'{plural(len(by_decision), "decision")} ({sum(1 for a, _ in by_decision.values() if a.action == "confirm")} '
          f'confirmed, {rejected} rejected), {plural(places, "place")} in {plural(len(files), "file")}'
          + (f'; {plural(skipped, "entry", "entries")} unanswered and skipped' if skipped else '') + '.')
    if not by_decision:
        print('Nothing to change.' + (f' ({confirmed} confirmed decisions have no claim left to change.)'
                                      if confirmed else ''))
        return 0
    if args.dry_run:
        print('Dry run: no file was written.')
        return 0
    for page, edited, _ in plan:
        write_source(site.root / page.rel, edited.text)
    if files:
        print('Wrote ' + ', '.join(files) + '. Run scripts/check.sh --allow-confirm, then preview the pages.')
    return 0


def main(argv=None):
    root_help = 'the site to work on (default: the repository this script is in)'
    common = argparse.ArgumentParser(add_help=False)  # --root after the command too, without overriding
    common.add_argument('--root', default=argparse.SUPPRESS, help=root_help)
    parser = argparse.ArgumentParser(
        prog='claims.py',
        description='Unconfirmed claims on midascode.ai: list, register, launch-safe edition, apply answers.',
        epilog='The claim contract is at the top of scripts/claims.py.')
    parser.add_argument('--root', default=None, help=root_help)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('list', parents=[common], help='every claim, with its tier, question, text and fallback')
    p.add_argument('--tier', choices=('core', 'detail', 'none'), help='only claims of this tier (none: no valid tier)')
    p.add_argument('--json', action='store_true', help='JSON instead of text')
    p = sub.add_parser('register', parents=[common], help='write claims.json, claims.md and answers-template.json')
    p.add_argument('--out', required=True, help='folder to write to (created if needed)')
    p.add_argument('--base', default=DEFAULT_PREVIEW, help=f'preview address for links (default {DEFAULT_PREVIEW})')
    p = sub.add_parser('safe', parents=[common], help='write the launch-safe edition of the published site')
    p.add_argument('--out', required=True, help='a new or empty folder outside the published site')
    p = sub.add_parser('apply', parents=[common], help='apply the founder’s answers to the working tree')
    p.add_argument('answers', help='ANSWERS.json')
    p.add_argument('--dry-run', action='store_true', help='print the changes, write nothing')
    p.add_argument('--reject-unanswered', action='store_true',
                   help='also reject every decision the answers leave out or leave unanswered')
    args = parser.parse_args(argv)
    try:
        site = Site(args.root)
        return {'list': cmd_list, 'register': cmd_register, 'safe': cmd_safe, 'apply': cmd_apply}[args.command](site, args)
    except Refused as exc:
        for msg in exc.messages:
            print(f'refused: {msg}', file=sys.stderr)
        print('Nothing was changed or written.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except BrokenPipeError:  # output piped to head, say: stop quietly
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)
