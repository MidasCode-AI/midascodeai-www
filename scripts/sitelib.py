"""Shared helpers for scripts/preview.py and scripts/check.py.

What GitHub Pages publishes
---------------------------
GitHub Pages builds this repository with its default Jekyll and /_config.yml.
No page has front matter, so Jekyll copies every file verbatim; the only
question is WHICH files it copies. Jekyll leaves out:

  * every file or folder whose name starts with ".", "_", "#" or "~", or ends
    with "~" or ".", so _partials/, _og/, .git/, .gitignore and
    .DS_Store are never published, unless the name matches "include"
    (.well-known, so /.well-known/security.txt is published);
  * every path matching "exclude" (README.md, deploy.sh, scripts/), compared
    the way Jekyll compares them: a glob, or a plain prefix of the path.

publishable_files() applies exactly these rules, so the preview serves what
will be published and the check checks what will be published. EXCLUDE and
INCLUDE mirror /_config.yml; scripts/check.py fails if the two drift apart.
"""

from __future__ import annotations

import fnmatch
import os
import re
import struct
from bisect import bisect_right
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
ORIGIN = 'https://midascode.ai'

# Mirrors /_config.yml (exclude / include).
EXCLUDE = ('README.md', 'deploy.sh', 'scripts/')
INCLUDE = ('.well-known',)
SPECIAL_LEADING = ('.', '_', '#', '~')

# Site order, used to list pages (claims page, check output).
SITE_ORDER = (
    'index.html',
    'method/index.html',
    'portfolio/index.html',
    'ai/index.html',
    'infrastructure/index.html',
    'work-with-us/index.html',
    'legal/index.html',
    'compounding-bench/index.html',
    'diversification-bench/index.html',
    '404.html',
)
# Short page names for the claims register and the review pages.
PAGE_NAMES = {
    'index.html': 'Home',
    'method/index.html': 'Method',
    'portfolio/index.html': 'Portfolio',
    'ai/index.html': 'AI',
    'infrastructure/index.html': 'Infrastructure',
    'work-with-us/index.html': 'Work with us',
    'legal/index.html': 'Legal',
    'compounding-bench/index.html': 'Compounding Bench',
    'diversification-bench/index.html': 'Diversification Bench',
    '404.html': '404 page',
}
# A bracketed placeholder for a value only the founder can supply, such as
# [notice period]: brackets around 1-100 characters, at least one a letter,
# with no bracket, tag or line break inside. scripts/check.py and
# scripts/claims.py both use this one pattern.
PLACEHOLDER_RE = re.compile(r'\[(?=[^\[\]]*[A-Za-z])[^\[\]<>\n]{1,100}\]')


# ---------------------------------------------------------------------------
# Which files are published
# ---------------------------------------------------------------------------

def _glob_include(patterns, path):
    """Jekyll's EntryFilter#glob_include?: a glob match or a plain prefix match."""
    return any(fnmatch.fnmatchcase(path, p) or path.startswith(p) for p in patterns)


def _keeps(name, rel):
    """Whether Jekyll keeps the entry `name` (a file or folder) at path `rel`."""
    if name.endswith('.'):
        return False
    if _glob_include(INCLUDE, name):
        return True
    if name[:1] in SPECIAL_LEADING or name.endswith('~'):
        return False
    return not _glob_include([p for p in EXCLUDE if p not in INCLUDE], rel)


def is_publishable_path(rel):
    """Whether a repo-relative path (POSIX form) passes the publish rules.

    It does not check that the file exists; publishable_files() does both.
    """
    parts = [p for p in rel.split('/') if p]
    for i, name in enumerate(parts):
        if not _keeps(name, '/'.join(parts[: i + 1])):
            return False
    return bool(parts)


def publishable_files(root=REPO_ROOT):
    """Sorted repo-relative paths (POSIX, exact case) of every file GitHub Pages publishes."""
    root = Path(root)
    root_real = os.path.realpath(root)
    out = []

    def walk(abs_dir, rel_dir):
        try:
            entries = sorted(os.scandir(abs_dir), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            rel = f'{rel_dir}/{entry.name}' if rel_dir else entry.name
            if not _keeps(entry.name, rel):
                continue
            if entry.is_symlink():
                # Jekyll in safe mode (GitHub Pages) skips links that leave the source.
                target = os.path.realpath(entry.path)
                if not (target == root_real or target.startswith(root_real + os.sep)):
                    continue
            if entry.is_dir():
                walk(entry.path, rel)
            elif entry.is_file():
                out.append(rel)

    walk(root, '')
    return sorted(out)


def html_pages(files):
    """Publishable HTML files in site order (known pages first, then the rest A-Z)."""
    pages = [f for f in files if f.endswith('.html')]
    order = {p: i for i, p in enumerate(SITE_ORDER)}
    return sorted(pages, key=lambda p: (order.get(p, len(order)), p))


def url_for(rel):
    """Public URL path of a published file: index.html -> '/', method/index.html -> '/method/'."""
    if rel == 'index.html':
        return '/'
    if rel.endswith('/index.html'):
        return '/' + rel[: -len('index.html')]
    return '/' + rel


def canonical_for(rel):
    return ORIGIN + url_for(rel)


class Resolved(NamedTuple):
    kind: str   # 'file', 'redirect' or 'missing'
    target: str  # repo-relative file for 'file', URL path for 'redirect'


def resolve(url_path, files):
    """Resolve a decoded URL path the way GitHub Pages does.

    /dir/ serves dir/index.html, /dir redirects (301) to /dir/, /name serves
    name.html when that exists, and everything else is missing (the 404 page).
    `files` is the set from publishable_files(), so case matters as it does
    on GitHub Pages even though the Mac's disk ignores it.
    """
    if not url_path.startswith('/'):
        url_path = '/' + url_path
    if '\\' in url_path or '\x00' in url_path or any(p in ('.', '..') for p in url_path.split('/')):
        return Resolved('missing', '')
    rel = url_path[1:]
    if url_path.endswith('/'):
        index = rel + 'index.html'
        return Resolved('file', index) if index in files else Resolved('missing', '')
    if rel in files:
        return Resolved('file', rel)
    if rel + '/index.html' in files:
        return Resolved('redirect', url_path + '/')
    if rel + '.html' in files:
        return Resolved('file', rel + '.html')
    return Resolved('missing', '')


# ---------------------------------------------------------------------------
# A small HTML tree built on html.parser, with line numbers
# ---------------------------------------------------------------------------

VOID_TAGS = frozenset('area base br col embed hr img input link meta param source track wbr'.split())
FOREIGN_ROOTS = frozenset(('svg', 'math'))
# Elements whose text is not page text.
NON_TEXT_TAGS = frozenset(('script', 'style', 'template'))
# Boundaries that separate words when text is joined (everything else is inline).
BLOCK_TAGS = frozenset('''
    address article aside blockquote body br button caption dd desc details dialog div dl dt
    fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 head header hgroup hr html input
    legend li main nav ol option p pre section select summary svg table tbody td text textarea
    tfoot th thead title tr ul
'''.split())
_CLOSES_P = frozenset('''
    address article aside blockquote details dialog div dl fieldset figcaption figure footer form
    h1 h2 h3 h4 h5 h6 header hgroup hr main menu nav ol p pre section table ul
'''.split())
_SCOPE_STOP = frozenset('applet caption html table td th marquee object template button'.split())
# start tag -> (open element it implicitly closes, elements that stop the search).
# Closing an element also closes everything still open inside it.
_TABLE_STOP = frozenset(('table', 'template', 'html'))
_IMPLIED_END = {
    'li': ({'li'}, {'ul', 'ol', 'menu'} | _SCOPE_STOP),
    'dt': ({'dt', 'dd'}, {'dl'} | _SCOPE_STOP),
    'dd': ({'dt', 'dd'}, {'dl'} | _SCOPE_STOP),
    'tr': ({'tr'}, {'tbody', 'thead', 'tfoot'} | _TABLE_STOP),
    'td': ({'td', 'th'}, {'tr'} | _TABLE_STOP),
    'th': ({'td', 'th'}, {'tr'} | _TABLE_STOP),
    'tbody': ({'thead', 'tbody', 'tfoot'}, _TABLE_STOP),
    'thead': ({'thead', 'tbody', 'tfoot'}, _TABLE_STOP),
    'tfoot': ({'thead', 'tbody', 'tfoot'}, _TABLE_STOP),
    'option': ({'option'}, {'select', 'datalist', 'optgroup', 'html'}),
    'optgroup': ({'optgroup'}, {'select', 'html'}),
}


class Node:
    """An element. attrs maps lower-case names to values (None for a bare attribute).

    Offsets index the source string: start is the "<" of the start tag, raw
    is the start tag's text, end is just past the element (its end tag, or
    where something else closed it). close is the "<" of the element's own
    end tag, or None when it has none: a void or self-closed element (empty
    is True), or one closed implicitly (an omitted </p> or </li>).
    """

    __slots__ = ('tag', 'attrs', 'line', 'start', 'end', 'raw', 'parent', 'children', 'foreign',
                 'close', 'empty')

    def __init__(self, tag, attrs, line, start, raw, parent, foreign):
        self.tag = tag
        self.attrs = {}
        for k, v in attrs:
            self.attrs.setdefault(k, v)  # the first occurrence wins, as in browsers
        self.line = line
        self.start = start
        self.end = None
        self.raw = raw
        self.parent = parent
        self.children = []
        self.foreign = foreign
        self.close = None
        self.empty = False

    def get(self, name, default=None):
        """Attribute value; `default` when missing or bare (<x hidden>)."""
        value = self.attrs.get(name)
        return default if value is None else value

    def has(self, name):
        return name in self.attrs

    @property
    def classes(self):
        return set((self.attrs.get('class') or '').split())

    def iter(self):
        """Descendant elements in document order."""
        stack = list(reversed([c for c in self.children if isinstance(c, Node)]))
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed([c for c in node.children if isinstance(c, Node)]))

    def ancestors(self):
        node = self.parent
        while node is not None and node.tag != '#document':
            yield node
            node = node.parent

    def closest(self, pred):
        """This element or the nearest ancestor that satisfies pred."""
        node = self
        while node is not None and node.tag != '#document':
            if pred(node):
                return node
            node = node.parent
        return None

    def attr_line(self, name):
        """Line of an attribute inside this element's start tag."""
        m = re.search(r'[\s/]' + re.escape(name) + r'\s*(=|[\s/>])', self.raw or '', re.I)
        return self.line + (self.raw[: m.start()].count('\n') if m else 0)

    def text(self, limit=None):
        """Text content with word breaks at block boundaries and whitespace collapsed."""
        parts = []
        _collect_text(self, parts)
        text = ' '.join(''.join(parts).split())
        if limit and len(text) > limit:
            text = text[: limit - 1].rstrip() + '…'
        return text

    def __repr__(self):
        return f'<{self.tag} line {self.line}>'


class Text:
    __slots__ = ('data', 'line', 'start', 'raw_end', 'parent')

    def __init__(self, data, line, start, parent):
        self.data = data
        self.line = line
        self.start = start
        self.raw_end = None
        self.parent = parent


class Comment(NamedTuple):
    data: str
    line: int
    start: int


def _collect_text(node, parts):
    for child in node.children:
        if isinstance(child, Text):
            parts.append(child.data)
        elif child.tag not in NON_TEXT_TAGS:
            block = child.tag in BLOCK_TAGS
            if block:
                parts.append(' ')
            _collect_text(child, parts)
            if block:
                parts.append(' ')


class Doc:
    """A parsed page: root, elements and text nodes in document order, comments."""

    def __init__(self, source):
        self.source = source
        self.line_starts = [0] + [m.end() for m in re.finditer('\n', source)]
        self.root = Node('#document', [], 1, 0, '', None, False)
        self.elements = []
        self.texts = []
        self.comments = []

    def line_of(self, offset):
        return bisect_right(self.line_starts, offset)

    def find_all(self, tag=None, pred=None):
        return [e for e in self.elements
                if (tag is None or e.tag == tag) and (pred is None or pred(e))]

    def find(self, tag=None, pred=None):
        for e in self.elements:
            if (tag is None or e.tag == tag) and (pred is None or pred(e)):
                return e
        return None

    def ids(self):
        """Every fragment target on the page: id attributes and <a name>."""
        out = set()
        for e in self.elements:
            if e.attrs.get('id'):
                out.add(e.attrs['id'])
            if e.tag == 'a' and e.attrs.get('name'):
                out.add(e.attrs['name'])
        return out

    @property
    def title(self):
        node = self.find('title', lambda e: not e.foreign)
        return node.text() if node else ''

    def text_stream(self):
        """All page text as one TextStream (see there)."""
        return TextStream(self.root)


class TextStream:
    """Page text joined into one string, with a map back to the text nodes.

    Script, style and template content is left out. Block boundaries become
    spaces so words never run together, and inline markup is transparent, so
    a phrase split by <b> or <a> still matches one regular expression.
    """

    def __init__(self, root):
        parts, self.offsets, self.nodes = [], [], []
        pos = 0

        def walk(node):
            nonlocal pos
            for child in node.children:
                if isinstance(child, Text):
                    self.offsets.append(pos)
                    self.nodes.append(child)
                    parts.append(child.data)
                    pos += len(child.data)
                elif child.tag not in NON_TEXT_TAGS:
                    block = child.tag in BLOCK_TAGS
                    if block:
                        parts.append(' ')
                        pos += 1
                    walk(child)
                    if block:
                        parts.append(' ')
                        pos += 1

        walk(root)
        self.text = ''.join(parts)

    def locate(self, offset):
        """(Text node, line number) for an offset into self.text."""
        i = bisect_right(self.offsets, offset) - 1
        if i < 0:
            return None, 1
        node = self.nodes[i]
        return node, node.line + node.data[: max(0, offset - self.offsets[i])].count('\n')


class _TreeBuilder(HTMLParser):
    def __init__(self, doc):
        super().__init__(convert_charrefs=True)
        self.doc = doc
        self.stack = [doc.root]
        self.pending_text = None

    # -- helpers --
    def _offset(self):
        line, col = self.getpos()
        return self.doc.line_starts[line - 1] + col, line

    def _flush_text(self, offset):
        if self.pending_text is not None:
            self.pending_text.raw_end = offset
            self.pending_text = None

    def _in_foreign(self):
        return any(n.tag in FOREIGN_ROOTS for n in self.stack[1:])

    def _pop_to(self, index, end):
        for node in self.stack[index:]:
            if node.end is None:
                node.end = end
        del self.stack[index:]

    def _close_open(self, names, stops, end):
        for i in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[i].tag
            if tag in names:
                self._pop_to(i, end)
                return
            if tag in stops:
                return

    # -- events --
    def _element(self, tag, attrs, push):
        offset, line = self._offset()
        self._flush_text(offset)
        foreign = self._in_foreign() or tag in FOREIGN_ROOTS
        if not foreign:
            if tag in _CLOSES_P:
                self._close_open({'p'}, _SCOPE_STOP, offset)
            if tag in _IMPLIED_END:
                names, stops = _IMPLIED_END[tag]
                self._close_open(names, stops, offset)
        node = Node(tag, attrs, line, offset, self.get_starttag_text() or '', self.stack[-1], foreign)
        self.stack[-1].children.append(node)
        self.doc.elements.append(node)
        if push:
            self.stack.append(node)
        else:
            node.end = offset + len(node.raw)
            node.empty = True
        return node

    def handle_starttag(self, tag, attrs):
        self._element(tag, attrs, push=tag not in VOID_TAGS)

    def handle_startendtag(self, tag, attrs):
        # "<x/>" closes x only for void elements and inside SVG or MathML; in
        # HTML the slash is ignored and the element stays open, as in browsers.
        closes = tag in VOID_TAGS or tag in FOREIGN_ROOTS or self._in_foreign()
        self._element(tag, attrs, push=not closes)

    def handle_endtag(self, tag):
        offset, _ = self._offset()
        self._flush_text(offset)
        close = self.doc.source.find('>', offset)
        end = close + 1 if close >= 0 else len(self.doc.source)
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                for node in self.stack[i + 1:]:
                    node.end = offset
                self.stack[i].end = end
                self.stack[i].close = offset
                del self.stack[i:]
                return

    def handle_data(self, data):
        offset, line = self._offset()
        if self.pending_text is not None and self.pending_text.parent is self.stack[-1]:
            self.pending_text.data += data  # html.parser may split one text run
            return
        self._flush_text(offset)
        node = Text(data, line, offset, self.stack[-1])
        self.stack[-1].children.append(node)
        self.doc.texts.append(node)
        self.pending_text = node

    def handle_comment(self, data):
        offset, line = self._offset()
        self._flush_text(offset)
        self.doc.comments.append(Comment(data, line, offset))

    def handle_decl(self, decl):
        offset, _ = self._offset()
        self._flush_text(offset)

    def handle_pi(self, data):
        offset, _ = self._offset()
        self._flush_text(offset)

    def unknown_decl(self, data):
        offset, _ = self._offset()
        self._flush_text(offset)


def parse_html(source):
    """Parse an HTML string into a Doc (lenient, like a browser, never raises on bad markup)."""
    doc = Doc(source)
    builder = _TreeBuilder(doc)
    builder.feed(source)
    builder.close()
    builder._flush_text(len(source))
    for node in builder.stack[1:]:
        if node.end is None:
            node.end = len(source)
    return doc


def read_text(path):
    return Path(path).read_text(encoding='utf-8', errors='replace')


def parse_file(path):
    return parse_html(read_text(path))


# ---------------------------------------------------------------------------
# Claims (data-confirm)
# ---------------------------------------------------------------------------

class Claim(NamedTuple):
    number: int      # 1-based, in document order: the review overlay numbers them the same way
    question: str
    text: str        # what the claim says, tags stripped, whitespace collapsed
    line: int
    tag: str
    in_head: bool


def _claim_text(node, limit):
    if node.tag == 'meta':
        text = ' '.join((node.attrs.get('content') or '').split())
    elif node.tag in ('img', 'area', 'input'):
        text = ' '.join((node.attrs.get('alt') or '').split())
    else:
        text = node.text()
    if limit and len(text) > limit:
        text = text[: limit - 1].rstrip() + '…'
    return text


def find_claims(doc, limit=300):
    """Every element that carries data-confirm, numbered as the review overlay numbers them.

    Claims inside <template> or <noscript> are not in the live page (with
    JavaScript on), so they are not numbered here; scripts/check.py still
    reports them.
    """
    claims = []
    for node in doc.elements:
        if 'data-confirm' not in node.attrs:
            continue
        if node.closest(lambda e: e.tag in ('template', 'noscript')):
            continue
        claims.append(Claim(
            number=len(claims) + 1,
            question=' '.join((node.attrs.get('data-confirm') or '').split()),
            text=_claim_text(node, limit),
            line=node.line,
            tag=node.tag,
            in_head=bool(node.closest(lambda e: e.tag == 'head')),
        ))
    return claims


class PageClaims(NamedTuple):
    rel: str
    url: str
    title: str
    claims: list


def site_claims(root=REPO_ROOT, files=None):
    """Claims on every publishable HTML page, in site order."""
    root = Path(root)
    files = publishable_files(root) if files is None else files
    out = []
    for rel in html_pages(files):
        doc = parse_file(root / rel)
        out.append(PageClaims(rel, url_for(rel), doc.title, find_claims(doc)))
    return out


# ---------------------------------------------------------------------------
# Small file helpers
# ---------------------------------------------------------------------------

def png_size(path):
    """(width, height) from a PNG's IHDR chunk, or None if it is not a PNG."""
    try:
        with open(path, 'rb') as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b'\x89PNG\r\n\x1a\n' or head[12:16] != b'IHDR':
        return None
    return struct.unpack('>II', head[16:24])
