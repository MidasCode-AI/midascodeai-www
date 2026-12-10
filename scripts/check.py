#!/usr/bin/env python3
"""Pre-publish check for midascode.ai.

    scripts/check.sh [--allow-confirm] [--quiet]

It checks the files GitHub Pages will publish (the rules are in
scripts/sitelib.py and /_config.yml) and prints PASS, WARN or FAIL lines,
grouped by check, then a summary. It exits 1 if anything FAILs, so nothing
ships while a check fails, and 0 otherwise (warnings are for a human to read).

  --allow-confirm  report unconfirmed claims (data-confirm) as WARN, not FAIL,
                   for use while pages are being written. Each claim must
                   still follow the claim contract (CLAIM MARKUP v2, at the top
                   of scripts/claims.py): a claim with no data-tier or
                   data-fallback, an invalid one, or a question that carries
                   different tiers in different places, FAILs. The check then
                   builds the launch-safe edition (every valid claim replaced
                   by its fallback; claims that break the contract stay as
                   written) and runs the brand, glyph, word, link, metadata,
                   header/footer and HTML checks on it too, plus the
                   launch-safe lint (scripts/claims.py). What it finds there,
                   and not in the working tree, is reported under
                   "n) Launch-safe edition" as "launch-safe: ...", at the
                   working tree's line numbers.
  --quiet          print only FAIL lines and the summary

Without --allow-confirm every claim is a FAIL, so nothing ships while one
remains. data-tier or data-fallback on an element without data-confirm FAILs
in both modes.

HTML validation runs when html-validate is available: set HTML_VALIDATE to
its binary, or put html-validate on PATH. Otherwise that check is skipped
with a warning.

Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True  # keep scripts/ free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sitelib  # noqa: E402
import claims  # noqa: E402
from sitelib import ORIGIN, Node, Text  # noqa: E402

ROOT = sitelib.REPO_ROOT
HTML_VALIDATE_CONFIG = Path(__file__).resolve().parent / 'htmlvalidate.json'
HOST = 'midascode.ai'

# ---------------------------------------------------------------------------
# Word lists (case-insensitive, whole words; a space matches any whitespace and
# a hyphen also matches a space, so "risk free" is caught as "risk-free")
# ---------------------------------------------------------------------------

BANNED_TERMS = (
    'guarantee', 'guaranteed', 'guarantees', 'risk-free', 'passive income', 'proven', 'profit', 'profits',
    'profitable', 'returns', 'hedge fund', 'investor', 'investors', 'investing', 'AUM',
    'assets under management', 'managed account', 'managed accounts', 'win rate', 'Sharpe', 'CAGR',
    'world-class', 'cutting-edge', 'state-of-the-art', 'institutional-grade', 'revolutionary',
    'best-in-class', 'sub-millisecond', '100%', 'dedicated server', 'dedicated servers',
    'P&L', 'consistent results', 'minimal risk', 'leading', 'unique', 'seamless', 'powerful',
)
# More names the site must never use, kept out of the repository: one per line in
# scripts/private-terms.txt, which git ignores (scripts/.gitignore). Blank and # lines are skipped.
PRIVATE_TERMS_FILE = Path(__file__).resolve().parent / 'private-terms.txt'
try:
    PRIVATE_TERMS = tuple(t.strip() for t in PRIVATE_TERMS_FILE.read_text(encoding='utf-8').splitlines()
                          if t.strip() and not t.strip().startswith('#'))
except OSError:
    PRIVATE_TERMS = ()
BANNED_TERMS += PRIVATE_TERMS
# Banned words allowed inside these exact phrases only. 'share of any profit' says how a licence
# can be paid (Work with us §1); it is a fee basis, not a performance claim.
BANNED_EXCEPTIONS = ('share of any profit',)
# A round-the-clock claim: FAIL, but only WARN inside an element that carries data-confirm.
ALWAYS_ON_TERMS = ('24/7', '24x7')
# invest and fund are banned except inside these phrases. Keep this the one place to change.
ALLOWED_PHRASES = (
    'investment advice',
    'offer to manage funds',
    'manage client funds',
    'hold client funds',
    'client funds',
)
RESTRICTED_TERMS = ('invest', 'invests', 'invested', 'investment', 'investments', 'fund', 'funds')
# Worth a second look (WARN): usually selling words, sometimes fine.
REVIEW_TERMS = ('best', 'VPS', 'uptime', 'latency')
REVIEW_ALLOWED = ('best when',)

PLACEHOLDER_MARKERS = ('TODO', 'TBD', 'TBC', 'FIXME', 'lorem', 'coming soon', 'in preparation')
SOURCE_MARKERS = ('TODO', 'TBD', 'FIXME', 'lorem ipsum')

TEXT_ATTRS = ('alt', 'title', 'aria-label', 'aria-description', 'aria-roledescription',
              'aria-valuetext', 'placeholder')
URL_META = {'og:url', 'og:image', 'og:image:url', 'og:image:secure_url', 'og:video', 'og:audio',
            'twitter:image', 'twitter:url', 'og:type', 'twitter:card', 'og:locale',
            'og:image:width', 'og:image:height', 'og:image:type'}

RESOURCE_RELS = {'stylesheet', 'preload', 'prefetch', 'modulepreload', 'preconnect', 'dns-prefetch',
                 'icon', 'shortcut', 'apple-touch-icon', 'apple-touch-icon-precomposed', 'manifest',
                 'mask-icon', 'prerender'}
SRC_TAGS = {'script', 'img', 'iframe', 'audio', 'video', 'source', 'track', 'embed', 'input', 'frame'}
SVG_REF_TAGS = {'image', 'use', 'feimage', 'script'}
XML_NAMESPACES = ('http://www.w3.org/2000/svg', 'http://www.w3.org/1999/xlink', 'http://www.w3.org/1999/xhtml',
                  'http://www.w3.org/XML/1998/namespace', 'http://www.w3.org/2000/xmlns/',
                  'http://www.w3.org/1998/Math/MathML')
KNOWN_EXTENSIONS = {'.html', '.css', '.js', '.svg', '.png', '.ico', '.woff2', '.woff', '.txt', '.xml',
                    '.json', '.jpg', '.jpeg', '.webp', '.avif', '.gif', '.webmanifest', '.pdf', ''}
# Tool pages: they show the visitor's own inputs and carry their own page layer (inline style and script).
BENCHES = {'compounding-bench/index.html', 'diversification-bench/index.html'}
# Words a cited work's title or journal may contain, inside <cite> in a list with id="references".
# Never private terms and never claims such as 'guarantee' or '100%': only words of published titles.
CITE_OK_TERMS = {'sharpe', 'returns', 'profit', 'profits', 'profitable', 'investing', 'investor', 'investors',
                 'hedge fund', 'invest', 'invests', 'invested', 'investment', 'investments', 'fund', 'funds',
                 'best', 'leading'}
# Published files nothing links to by design: what crawlers, browsers and GitHub Pages fetch on their own.
UNREFERENCED_OK = {'CNAME', 'robots.txt', 'sitemap.xml', '404.html', 'favicon.ico', '.well-known/security.txt'}
UNREFERENCED_OK_RE = re.compile(r'^assets/fonts/OFL-[^/]+\.txt$')  # font licences sit beside the fonts
OG_LIMIT = 300_000  # bytes
FIRST_FOCUSABLE_SKIP = 'a skip link to #main'


def _term_pattern(term):
    p = re.escape(term).replace('\\ ', ' ').replace(' ', r'\s+')
    return p.replace('\\-', r'[-‐‑\s]?')


def term_regex(terms):
    alts = '|'.join(_term_pattern(t) for t in sorted(terms, key=len, reverse=True))
    return re.compile(r'(?<![A-Za-z0-9])(?:' + alts + r')(?![A-Za-z0-9])', re.I)


BANNED_RE = term_regex(BANNED_TERMS)
BANNED_EXCEPTIONS_RE = term_regex(BANNED_EXCEPTIONS)
ALWAYS_ON_RE = term_regex(ALWAYS_ON_TERMS)
RESTRICTED_RE = term_regex(RESTRICTED_TERMS)
ALLOWED_RE = term_regex(ALLOWED_PHRASES)
REVIEW_RE = term_regex(REVIEW_TERMS)
REVIEW_ALLOWED_RE = term_regex(REVIEW_ALLOWED)
MARKER_RE = term_regex(PLACEHOLDER_MARKERS)
SOURCE_MARKER_RE = re.compile(r'(?<![A-Za-z0-9])(?:TODO|TBD|FIXME|lorem\s+ipsum)(?![A-Za-z0-9])', re.I)
BRACKET_RE = sitelib.PLACEHOLDER_RE  # [notice period]: one pattern, shared with scripts/claims.py
TEMPLATE_RE = re.compile(r'\{\{[^{}\n]{0,80}\}\}')
BRAND_RE = re.compile(r'(?<![A-Za-z0-9])midas[\s_-]*code(?:\.([A-Za-z]{2,24})(?![A-Za-z0-9]))?', re.I)
# Both domains are ours and the site names both; midascode.io forwards to midascode.ai.
BRAND_OK = {'MidasCode.AI', 'midascode.ai', 'midascode.io'}
# "−100%" is a bound in a calculation, not a claim; "100%" anywhere else is.
MINUS_SIGNS = ('−', '-', '–')
ARROWS_FAIL = {'→': '→ (U+2192)', '↗': '↗ (U+2197)'}
OTHER_ARROW_RE = re.compile('[←-↑↓-↖↘-⇿⟰-⟿➔-➿⤀-⥿⬀-⬑]')
ESCAPED_ARROW_RE = re.compile(r'\\(?:0{0,2}2192|0{0,2}2197)(?![0-9a-f])|\\u(?:2192|2197)|\\u\{(?:2192|2197)\}', re.I)
# A year shortly after the sign, so "© MidasCode.AI 2026" is caught as well as "© 2026".
COPYRIGHT_RE = re.compile(r'(?:©|\(c\)|copyright)[^\n]{0,40}?((?:19|20)\d\d)', re.I)
# The site never publishes performance, latency or uptime figures, years in business or client counts.
PERFORMANCE_RE = re.compile(
    r'(?i)\b(?:return|returned|gain|growth|drawdown|CAGR|yield)\b[^.<]{0,40}?[-−]?\d[\d.,]*\s?%'
    r'|[-−+]?\d[\d.,]*\s?%[^.<]{0,30}?\b(?:returns?|gains?|drawdown|CAGR|a year|per annum|p\.a\.|annuali[sz]ed)\b'
    r'|\b\d[\d.,]*\s?(?:ms|µs|milliseconds|microseconds)\b'
    r'|\b\d{2}(?:\.\d+)?\s?%\s*(?:uptime|availability)\b'
    r'|\b(?:since|founded in|established in)\s+(?:19|20)\d\d\b'
    r'|\b\d[\d,]*\+?\s+(?:clients|customers|traders|investors|accounts)\b'
    r'|\b(?:over|more than)\s+\d+\s+years\b')
XXX_RE = re.compile(r'(?<![A-Za-z0-9])XXX(?![A-Za-z0-9])')  # a placeholder; capitals only
JS_STRING_RE = re.compile(r'(["\'])((?:\\.|(?!\1)[^\\\n])*)\1')
CSS_CONTENT_RE = re.compile(r'content\s*:\s*(["\'])(.*?)\1', re.S)


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

class Group:
    def __init__(self, key, title, passed):
        self.key, self.title, self.passed = key, title, passed
        self.items = []  # (level, location, message)

    def fail(self, loc, msg):
        self.items.append(('FAIL', loc, msg))

    def warn(self, loc, msg):
        self.items.append(('WARN', loc, msg))

    @property
    def status(self):
        levels = {lvl for lvl, _, _ in self.items}
        return 'FAIL' if 'FAIL' in levels else 'WARN' if 'WARN' in levels else 'PASS'


def loc(rel, line=None):
    return f'{rel}:{line}' if line else rel


def short(text, limit=90):
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + '…'


_SNIPPETS = set()  # every context() result, so n) can compare messages without them


def context(text, start, end, width=36):
    left = max(0, start - width)
    right = min(len(text), end + width)
    snippet = ' '.join(text[left:right].split())
    out = ('…' if left else '') + snippet + ('…' if right < len(text) else '')
    _SNIPPETS.add(out)
    return out


def bare(msg):
    """A message without the page text quoted around the match (see context())."""
    for snippet in sorted((x for x in _SNIPPETS if x and x in msg), key=len, reverse=True):
        msg = msg.replace(snippet, '…')
    return msg


# ---------------------------------------------------------------------------
# The site, parsed once
# ---------------------------------------------------------------------------

class Site:
    def __init__(self, root):
        self.root = Path(root)
        self.files = sitelib.publishable_files(self.root)
        self.file_set = set(self.files)
        self.pages = sitelib.html_pages(self.files)
        self._docs = {}

        self._regions = {}
        self.lower = {f.lower(): f for f in self.files}

    def doc(self, rel):
        if rel not in self._docs:
            self._docs[rel] = sitelib.parse_file(self.root / rel)
        return self._docs[rel]

    def regions(self, rel):
        if rel not in self._regions:
            self._regions[rel] = regions(self.doc(rel))
        return self._regions[rel]

    def text(self, rel):
        return sitelib.read_text(self.root / rel)

    def missing_reason(self, url_path):
        """Why a URL path does not resolve: wrong case, not published, or not there."""
        rel = url_path.lstrip('/')
        if url_path.endswith('/'):
            rel += 'index.html'
        for candidate in (rel, rel + '/index.html', rel + '.html'):
            if candidate.lower() in self.lower:
                return f'differs in case from /{self.lower[candidate.lower()]} (GitHub Pages is case-sensitive)'
        if rel and '..' not in rel.split('/') and (self.root / rel).exists():
            return 'exists but is not published'
        return 'does not exist'


def in_confirm(node):
    return bool(node and node.closest(lambda e: 'data-confirm' in e.attrs))


def in_cited_title(node, word):
    """A word of a cited work's title: inside <cite>, inside the list with id="references"."""
    if not node or ' '.join(word.lower().split()) not in CITE_OK_TERMS:
        return False
    return bool(node.closest(lambda e: e.tag == 'cite')
                and node.closest(lambda e: e.attrs.get('id') == 'references'))


def meta_key(node):
    return (node.attrs.get('property') or node.attrs.get('name') or '').strip().lower()


class Region:
    """A piece of page text to scan: the page text, one attribute value, or a JSON-LD string."""

    def __init__(self, text, kind, locate):
        self.text, self.kind, self._locate = text, kind, locate

    def locate(self, offset):
        return self._locate(offset)  # (line, element)


def regions(doc):
    """Everything a visitor or a search engine reads: page text, text attributes, meta text, JSON-LD."""
    stream = doc.text_stream()

    def stream_locate(offset):
        node, line = stream.locate(offset)
        return line, (node.parent if node else None)

    out = [Region(stream.text, 'text', stream_locate)]
    for node in doc.elements:
        for name in TEXT_ATTRS:
            value = node.attrs.get(name)
            if value:
                out.append(Region(value, f'{name}=', lambda _o, n=node, a=name: (n.attr_line(a), n)))
        if node.tag == 'meta':
            key = meta_key(node)
            value = node.attrs.get('content') or ''
            if value and (key == 'description' or key.startswith(('og:', 'twitter:'))) and key not in URL_META \
                    and not value.startswith(('http://', 'https://', '/')):
                out.append(Region(value, f'meta {key}', lambda _o, n=node: (n.attr_line('content'), n)))
        if node.tag == 'script' and (node.attrs.get('type') or '').lower() == 'application/ld+json':
            raw = ''.join(c.data for c in node.children if isinstance(c, Text))
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            for value in _json_strings(data):
                if value.startswith(('http://', 'https://', 'mailto:')):
                    continue
                pos = raw.find(value)
                line = node.line + (raw[:pos].count('\n') if pos >= 0 else 0)
                out.append(Region(value, 'JSON-LD', lambda _o, ln=line, n=node: (ln, n)))
    return out


def _json_strings(data):
    if isinstance(data, str):
        yield data
    elif isinstance(data, dict):
        for v in data.values():
            yield from _json_strings(v)
    elif isinstance(data, list):
        for v in data:
            yield from _json_strings(v)


# ---------------------------------------------------------------------------
# Publish settings
# ---------------------------------------------------------------------------

def read_config_lists(text):
    """exclude/include lists and top-level keys from a simple _config.yml."""
    lists, keys, current = {}, set(), None
    for raw in text.splitlines():
        line = raw.split('#', 1)[0].rstrip()
        if not line.strip():
            continue
        m = re.match(r'^([A-Za-z_][\w-]*)\s*:\s*(.*)$', line)
        if m:
            key, rest = m.group(1), m.group(2).strip()
            keys.add(key)
            current = key
            if rest.startswith('[') and rest.endswith(']'):
                lists[key] = [v.strip().strip('\'"') for v in rest[1:-1].split(',') if v.strip()]
            elif rest:
                current = None
            else:
                lists.setdefault(key, [])
            continue
        m = re.match(r'^\s+-\s*(.+)$', line)
        if m and current is not None:
            lists.setdefault(current, []).append(m.group(1).strip().strip('\'"'))
    return lists, keys


def check_publish(site, g):
    config = site.root / '_config.yml'
    if not config.exists():
        g.fail('_config.yml', 'missing: GitHub Pages would publish README.md, deploy.sh, scripts/ and skip .well-known/')
    else:
        text = sitelib.read_text(config)
        lists, keys = read_config_lists(text)
        for key, expected in (('exclude', sitelib.EXCLUDE), ('include', sitelib.INCLUDE)):
            found = lists.get(key, [])
            if sorted(found) != sorted(expected):
                g.fail('_config.yml', f'{key} is {found or "missing"}, but scripts/sitelib.py assumes '
                       f'{list(expected)}; change both together')
        if not re.search(r'^theme:[ \t]*null[ \t]*(?:#.*)?$', text, re.M):
            g.fail('_config.yml', 'needs "theme: null": without it GitHub Pages applies its default theme '
                   '(jekyll-theme-primer) and publishes the theme\'s /assets/css/style.css')
        for key in sorted(keys & {'remote_theme', 'plugins', 'gems', 'defaults'}):
            g.fail('_config.yml', f'"{key}" changes how pages are built; the site needs none')

    cname = site.root / 'CNAME'
    if 'CNAME' not in site.file_set:
        g.fail('CNAME', 'missing: the custom domain midascode.ai depends on it')
    elif sitelib.read_text(cname).strip() != HOST:
        g.fail('CNAME', f'says "{short(sitelib.read_text(cname).strip(), 40)}", not "{HOST}"')

    for rel in site.files:
        ext = Path(rel).suffix.lower()
        if ext == '.md':
            g.fail(rel, 'Markdown is published and GitHub Pages renders it as a page; move or exclude it')
        elif ext not in KNOWN_EXTENSIONS:
            g.fail(rel, f'published file of an unexpected type ({ext}); move it out of the site or exclude it')
        if ext in ('.html', '.css', '.js', '.xml', '.txt', '.svg', '.json', '.md'):
            text = site.text(rel)
            if re.match(r'---[ \t]*\r?\n', text):
                g.fail(rel, 'starts with front matter ("---"), so Jekyll would process it instead of copying it')
            if '__review__' in text:
                g.fail(rel, 'refers to /__review__/, the local review mode; published files must not')

    # Every published file must be something a page, stylesheet or social tag uses, so a track record or
    # any other stray file saved into the site folders cannot go live unnoticed. The site has no forms.
    urls = [(r.url, r.base) for r in all_refs(site)]
    for rel in site.pages:
        for node in site.doc(rel).elements:
            if node.tag == 'meta' and meta_key(node) in ('og:image', 'og:image:url', 'og:image:secure_url',
                                                          'twitter:image'):
                urls.append((node.attrs.get('content') or '', sitelib.url_for(rel)))
            elif node.tag == 'form':
                g.fail(loc(rel, node.line), '<form>: the site has no forms; contact is by email only')
    used = set()
    for url, base in urls:
        kind, parts = classify(url, base)
        if kind != 'internal':
            continue
        found = sitelib.resolve(urllib.parse.unquote(parts.path or '/'), site.file_set)
        if found.kind == 'redirect':
            found = sitelib.resolve(found.target, site.file_set)
        if found.kind == 'file':
            used.add(found.target)
    for rel in site.files:
        if rel not in used and rel not in UNREFERENCED_OK and not UNREFERENCED_OK_RE.match(rel):
            g.fail(rel, 'published, but nothing on the site refers to it; remove it, or link it if it is meant to be public')


# ---------------------------------------------------------------------------
# a) Claims and placeholders
# ---------------------------------------------------------------------------

# Problems scripts/claims.py also finds that the loop in check_claims already reports.
_REPORTED = ('data-confirm has no question', 'it is inside the claim on line')


def check_claims(site, g, allow_confirm, contract=None):
    """Claims and placeholders. `contract` is a claims.Site, given with --allow-confirm."""
    report = g.warn if allow_confirm else g.fail
    total = 0
    by_rel = {p.rel: p for p in contract.pages} if contract else {}
    for rel in site.pages:
        doc = site.doc(rel)
        number = 0  # numbered as sitelib.find_claims and the review overlay number them
        for node in doc.elements:
            if 'data-confirm' not in node.attrs:
                stray = [a for a in ('data-tier', 'data-fallback') if a in node.attrs]
                if stray:
                    g.fail(loc(rel, node.line), f'{" and ".join(stray)} on <{node.tag}> without data-confirm; '
                           'remove it, or add the question')
                continue
            total += 1
            question = ' '.join((node.attrs.get('data-confirm') or '').split())
            outer = node.parent.closest(lambda e: 'data-confirm' in e.attrs) if node.parent else None
            if outer:
                g.fail(loc(rel, node.line), f'data-confirm nested inside the claim on line {outer.line}; '
                       'mark the smallest element once')
            if not question:
                g.fail(loc(rel, node.line), 'data-confirm with no question')
            if node.closest(lambda e: e.tag in ('template', 'noscript')):
                label = 'claim (in <template> or <noscript>)'
            else:
                number += 1
                label = f'claim {number}'
            report(loc(rel, node.line), f'{label} unconfirmed: {short(question, 110)}')

        page = by_rel.get(rel)
        for c in (page.claims if page else ()):
            label = f'claim {c.number}' if c.number else 'claim (in <template> or <noscript>)'
            for msg in c.problems:
                if not msg.startswith(_REPORTED):
                    g.fail(loc(rel, c.line), f'{label}: {msg}')

        for region in site.regions(rel):
            for m in BRACKET_RE.finditer(region.text):
                line, node = region.locate(m.start())
                if in_confirm(node):
                    continue
                g.fail(loc(rel, line), f'placeholder {m.group(0)} outside a data-confirm claim')
            for m in MARKER_RE.finditer(region.text):
                line, node = region.locate(m.start())
                g.fail(loc(rel, line), f'placeholder text "{m.group(0)}": {context(region.text, m.start(), m.end())}')
            for m in XXX_RE.finditer(region.text):
                line, node = region.locate(m.start())
                g.fail(loc(rel, line), f'placeholder text "XXX": {context(region.text, m.start(), m.end())}')
        source = site.text(rel)
        for m in TEMPLATE_RE.finditer(source):
            g.fail(loc(rel, doc.line_of(m.start())), f'template placeholder {m.group(0)} was not replaced')
        for comment in doc.comments:
            for m in SOURCE_MARKER_RE.finditer(comment.data):
                g.warn(loc(rel, comment.line + comment.data[: m.start()].count('\n')),
                       f'"{m.group(0)}" in an HTML comment (published with the page)')
    for rel in site.files:
        if rel.endswith(('.css', '.js')):
            text = site.text(rel)
            for m in SOURCE_MARKER_RE.finditer(text):
                g.warn(loc(rel, text.count('\n', 0, m.start()) + 1), f'"{m.group(0)}" in published source')
    for d in (contract.decisions if contract else ()):
        if d.tier != 'conflict':
            continue
        for c in d.claims:
            if c.tier not in claims.TIERS:
                continue
            other = next(o for o in d.claims if o.tier in claims.TIERS and o.tier != c.tier)
            label = f'claim {c.number}' if c.number else 'claim'
            g.fail(loc(c.page.rel, c.line), f'{label}: data-tier="{c.tier}", but the same question is '
                   f'"{other.tier}" at {other.location}; one question has one tier ({short(d.question, 70)})')
    return total


# ---------------------------------------------------------------------------
# n) The launch-safe edition (with --allow-confirm)
# ---------------------------------------------------------------------------

_WHERE_RE = re.compile(r'^(?P<rel>.+?)(?::(?P<line>\d+))?(?::(?P<col>\d+))?$')


def _map_where(where, edited):
    """A location in the launch-safe edition, as the same place in the working tree."""
    m = _WHERE_RE.match(where or '')
    if not m or not m.group('line') or m.group('rel') not in edited:
        return where
    col = int(m.group('col')) if m.group('col') else None
    line, col = edited[m.group('rel')].source_position(int(m.group('line')), col)
    return f'{m.group("rel")}:{line}' + (f':{col}' if col is not None else '')


def check_launch_safe(site, g, contract, done):
    """Build the launch-safe edition in a temporary folder and check it; report what is new there."""
    # A problem is new in the edition unless the working tree has it at the same place. The same
    # problem may quote different text around it (a claim beside it changed), so a second pass
    # matches messages without their quoted text; counts keep a second instance on a line new.
    exact = {gr.key: Counter(gr.items) for gr in done}
    loose = {gr.key: Counter((lvl, where, bare(msg)) for lvl, where, msg in gr.items) for gr in done}
    edited = {p.rel: claims.safe_edit(p) for p in contract.pages}
    every = list(contract.claims())
    replaced = sum(1 for c in every if c.outcome in ('replace', 'fill'))
    removed = sum(1 for c in every if c.outcome == 'remove')
    kept = len(every) - replaced - removed
    checks = (('b', check_brand), ('c', check_glyphs), ('d', check_words), ('f', check_links),
              ('g', check_metadata), ('h', check_chrome), ('l', check_html))
    with tempfile.TemporaryDirectory(prefix='midascode-launch-safe-') as tmp:
        tmp = Path(os.path.realpath(tmp))
        for rel in site.files:
            dest = tmp / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if rel in edited:
                dest.write_bytes(edited[rel].text.encode('utf-8', errors='surrogateescape'))
            else:
                shutil.copyfile(site.root / rel, dest)
        for part in contract.partials():  # the header and footer every page must match
            dest = tmp / part.rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(claims.safe_edit(part).text.encode('utf-8', errors='surrogateescape'))
        safe = Site(tmp)
        refs = all_refs(safe)
        for key, fn in checks:
            found = Group(key, '', '')
            try:
                fn(safe, found, *((refs,) if fn is check_links else ()))
            except Exception as exc:  # one broken check must not hide the others
                g.fail('', f'launch-safe: the {key}) check crashed: {type(exc).__name__}: {exc}')
                continue
            same, similar, new = exact.get(key, Counter()), loose.get(key, Counter()), []
            for lvl, where, msg in found.items:
                item = (lvl, _map_where(where, edited), msg)
                if same[item] > 0:
                    same[item] -= 1
                    similar[(item[0], item[1], bare(msg))] -= 1
                else:
                    new.append(item)
            for lvl, where, msg in new:
                if similar[(lvl, where, bare(msg))] > 0:
                    similar[(lvl, where, bare(msg))] -= 1
                    continue
                (g.fail if lvl == 'FAIL' else g.warn)(where, f'launch-safe: {key}) {msg}')
    for c in every:
        label = f'claim {c.number}' if c.number else 'claim'
        for lvl, msg in c.lint:
            (g.fail if lvl == 'FAIL' else g.warn)(loc(c.page.rel, c.line), f'launch-safe: {label}: {msg}')
    if kept:
        g.warn('', f'launch-safe: {kept} of {claims.plural(len(every), "claim")} '
               f'{"breaks" if kept == 1 else "break"} the claim contract (FAIL under a), '
               f'so this edition keeps {"it" if kept == 1 else "them"} as written')
    return replaced, removed


# ---------------------------------------------------------------------------
# b) Brand
# ---------------------------------------------------------------------------

def check_brand(site, g):
    for rel in site.pages:
        doc = site.doc(rel)
        found = list(site.regions(rel))
        for node in doc.elements:
            for name, value in node.attrs.items():
                if value and name not in TEXT_ATTRS and name not in ('data-confirm', 'content'):
                    found.append(Region(value, f'{name}=', lambda _o, n=node, a=name: (n.attr_line(a), n)))
        for region in found:
            for m in BRAND_RE.finditer(region.text):
                word, tld = m.group(0), m.group(1)
                if word in BRAND_OK:
                    continue
                line, _ = region.locate(m.start())
                where = '' if region.kind == 'text' else f' (in {region.kind.rstrip("=")})'
                if tld and tld.lower() != 'ai' and word == word.lower():
                    # A look-alike domain: never named, not even in a warning, because naming it advertises it.
                    g.fail(loc(rel, line), f'"{word}" is a domain that is not ours{where}; never name a look-alike '
                           f'domain, even to warn about it: {context(region.text, m.start(), m.end())}')
                    continue
                g.fail(loc(rel, line), f'"{word}" must be written "MidasCode.AI"{where}: '
                       f'{context(region.text, m.start(), m.end())}')


# ---------------------------------------------------------------------------
# c) Glyphs
# ---------------------------------------------------------------------------

def strip_js_comments(js):
    """Blank out /* */ and // comments, keeping line numbers (a // inside a string or URL is kept)."""
    js = re.sub(r'/\*.*?\*/', lambda m: re.sub(r'[^\n]', ' ', m.group(0)), js, flags=re.S)
    return re.sub(r'(^|[\s;{}(),])//[^\n]*', lambda m: m.group(1), js, flags=re.M)


def check_glyphs(site, g):
    import html as html_lib
    for rel in site.files:
        ext = Path(rel).suffix.lower()
        if ext not in ('.html', '.css', '.js', '.svg'):
            continue
        text = site.text(rel)
        # Every character in an HTML file counts, as in the release checklist's grep. In CSS and JS
        # files only what can reach the page counts, so comments are left out.
        if ext == '.css':
            text = strip_css_comments(text)
        elif ext == '.js':
            text = strip_js_comments(text)
        for number, line in enumerate(text.splitlines(), 1):
            decoded = html_lib.unescape(line) if ext in ('.html', '.svg') else line
            for char, name in ARROWS_FAIL.items():
                if char in decoded:
                    how = '' if char in line else ' (written as a character reference)'
                    g.fail(loc(rel, number), f'{name}{how}; use the inline SVG arrow icon instead')
            for m in ESCAPED_ARROW_RE.finditer(line):
                g.fail(loc(rel, number), f'escaped arrow {m.group(0)}; use the inline SVG arrow icon instead')
            for m in OTHER_ARROW_RE.finditer(decoded):
                g.warn(loc(rel, number), f'arrow character {m.group(0)} (U+{ord(m.group(0)):04X}); '
                       'the site fonts do not contain it')


# ---------------------------------------------------------------------------
# d) Words
# ---------------------------------------------------------------------------

def _mask(text, regex):
    return regex.sub(lambda m: ' ' * len(m.group(0)), text)


def check_words(site, g):
    for rel in site.pages:
        for region in site.regions(rel):
            text = region.text
            where = '' if region.kind == 'text' else f' (in {region.kind.rstrip("=")})'
            for m in BANNED_RE.finditer(_mask(text, BANNED_EXCEPTIONS_RE)):
                if m.group(0) == '100%' and m.start() and text[m.start() - 1] in MINUS_SIGNS:
                    continue
                line, node = region.locate(m.start())
                if region.kind == 'text' and in_cited_title(node, m.group(0)):
                    continue
                g.fail(loc(rel, line), f'"{m.group(0)}"{where}: {context(text, m.start(), m.end())}')
            for m in ALWAYS_ON_RE.finditer(text):
                line, node = region.locate(m.start())
                if in_confirm(node):
                    g.warn(loc(rel, line), f'"{m.group(0)}" inside a data-confirm claim{where}: '
                           f'{context(text, m.start(), m.end())}')
                else:
                    g.fail(loc(rel, line), f'"{m.group(0)}"{where} (allowed only inside a data-confirm claim): '
                           f'{context(text, m.start(), m.end())}')
            unbanned = _mask(text, BANNED_RE)  # report each phrase once ("hedge fund", not also "fund")
            for m in RESTRICTED_RE.finditer(_mask(unbanned, ALLOWED_RE)):
                line, node = region.locate(m.start())
                if region.kind == 'text' and in_cited_title(node, m.group(0)):
                    continue
                g.fail(loc(rel, line), f'"{m.group(0)}"{where} (allowed only in: {", ".join(ALLOWED_PHRASES)}): '
                       f'{context(text, m.start(), m.end())}')
            for m in REVIEW_RE.finditer(_mask(unbanned, REVIEW_ALLOWED_RE)):
                line, node = region.locate(m.start())
                if region.kind == 'text' and in_cited_title(node, m.group(0)):
                    continue
                g.warn(loc(rel, line), f'"{m.group(0)}"{where} reads as a selling word; check it: '
                       f'{context(text, m.start(), m.end())}')
            if rel not in BENCHES:  # a bench shows the visitor's own rates and terms
                for m in PERFORMANCE_RE.finditer(text):
                    line, _ = region.locate(m.start())
                    g.fail(loc(rel, line), f'performance, latency, uptime, age or client-count figure{where}: '
                           f'{context(text, m.start(), m.end())}')

    # Words that scripts and stylesheets put on the page: JS string literals and CSS content values.
    def scan(rel, code, regex, what, line0=1):
        for m in regex.finditer(code):
            for b in BANNED_RE.finditer(m.group(2)):
                if b.group(0) != '100%':
                    line = line0 + code.count('\n', 0, m.start(2) + b.start())
                    g.fail(loc(rel, line), f'"{b.group(0)}" in {what}: {short(m.group(2), 80)}')

    for rel in site.files:
        if rel.endswith('.js'):
            scan(rel, strip_js_comments(site.text(rel)), JS_STRING_RE, 'a script string')
        elif rel.endswith('.css'):
            scan(rel, strip_css_comments(site.text(rel)), CSS_CONTENT_RE, 'a CSS content value')
    for rel in site.pages:
        for node in site.doc(rel).elements:
            if node.tag not in ('script', 'style') or 'src' in node.attrs \
                    or (node.attrs.get('type') or '').lower() == 'application/ld+json':
                continue
            code = ''.join(c.data for c in node.children if isinstance(c, Text))
            if node.tag == 'script':
                scan(rel, strip_js_comments(code), JS_STRING_RE, 'a script string', node.line)
            else:
                scan(rel, strip_css_comments(code), CSS_CONTENT_RE, 'a CSS content value', node.line)


# ---------------------------------------------------------------------------
# e) and f) References: requests and links
# ---------------------------------------------------------------------------

class Ref:
    __slots__ = ('rel', 'line', 'url', 'kind', 'base', 'what')

    def __init__(self, rel, line, url, kind, base, what):
        self.rel, self.line, self.url, self.kind, self.base, self.what = rel, line, url, kind, base, what


CSS_URL_RE = re.compile(r'url\(\s*(?:"([^"]*)"|\'([^\']*)\'|([^)\s]*))\s*\)', re.I)
CSS_IMPORT_RE = re.compile(r'@import\s+(?:"([^"]*)"|\'([^\']*)\')', re.I)
JS_URL_RE = re.compile(r'([\'"`])((?:https?:)?//[A-Za-z0-9.-]+(?::\d+)?[^\'"`\s]*)')


def strip_css_comments(css):
    return re.sub(r'/\*.*?\*/', lambda m: re.sub(r'[^\n]', ' ', m.group(0)), css, flags=re.S)


def css_refs(rel, css, base, line0=1, what='CSS'):
    css = strip_css_comments(css)
    out = []
    for regex in (CSS_URL_RE, CSS_IMPORT_RE):
        for m in regex.finditer(css):
            url = next((x for x in m.groups() if x is not None), '').strip()
            if url:
                out.append(Ref(rel, line0 + css.count('\n', 0, m.start()), url, 'resource', base, what))
    return out


def page_refs(site, rel):
    """Every URL in a page, as (Ref) of kind 'resource' (fetched) or 'link' (followed)."""
    doc = site.doc(rel)
    base = sitelib.url_for(rel)
    refs = []
    for node in doc.elements:
        a = node.attrs
        tag = node.tag
        if tag in ('a', 'area') and 'href' in a:
            refs.append(Ref(rel, node.attr_line('href'), a['href'] or '', 'link', base, f'<{tag} href>'))
        if tag == 'link' and 'href' in a:
            rels = set((a.get('rel') or '').lower().split())
            kind = 'resource' if rels & RESOURCE_RELS else 'link'
            refs.append(Ref(rel, node.attr_line('href'), a['href'] or '', kind, base,
                            f'<link rel="{a.get("rel") or ""}">'))
        if 'src' in a and (tag in SRC_TAGS or node.foreign):
            refs.append(Ref(rel, node.attr_line('src'), a['src'] or '', 'resource', base, f'<{tag} src>'))
        if 'srcset' in a:
            for part in (a['srcset'] or '').split(','):
                url = part.strip().split(' ')[0] if part.strip() else ''
                if url:
                    refs.append(Ref(rel, node.attr_line('srcset'), url, 'resource', base, f'<{tag} srcset>'))
        if tag == 'video' and a.get('poster'):
            refs.append(Ref(rel, node.attr_line('poster'), a['poster'], 'resource', base, '<video poster>'))
        if tag == 'object' and a.get('data'):
            refs.append(Ref(rel, node.attr_line('data'), a['data'], 'resource', base, '<object data>'))
        if node.foreign and tag in SVG_REF_TAGS:
            for name in ('href', 'xlink:href'):
                url = a.get(name)
                if url and not url.startswith('#'):
                    refs.append(Ref(rel, node.attr_line(name), url, 'resource', base, f'<{tag} {name}>'))
        if tag == 'form' and a.get('action'):
            refs.append(Ref(rel, node.attr_line('action'), a['action'], 'link', base, '<form action>'))
        if tag == 'meta' and (a.get('http-equiv') or '').lower() == 'refresh':
            m = re.search(r'url\s*=\s*(\S+)', a.get('content') or '', re.I)
            if m:
                refs.append(Ref(rel, node.line, m.group(1).strip('\'"'), 'link', base, '<meta refresh>'))
        if a.get('style'):
            refs += css_refs(rel, a['style'], base, node.attr_line('style'), 'style attribute')
        if tag == 'style':
            css = ''.join(c.data for c in node.children if isinstance(c, Text))
            refs += css_refs(rel, css, base, node.line, '<style>')
    return refs


def classify(url, base):
    """('empty'|'inline'|'mailto'|'tel'|'javascript'|'fragment'|'internal'|'insecure'|'external'|'other', parts)."""
    u = url.strip()
    low = u.lower()
    if not u:
        return 'empty', None
    if low.startswith(('data:', 'blob:', 'about:')):
        return 'inline', None
    if low.startswith('mailto:'):
        return 'mailto', None
    if low.startswith('tel:'):
        return 'tel', None
    if low.startswith('javascript:'):
        return 'javascript', None
    if u.startswith('#'):
        return 'fragment', urllib.parse.urlsplit(u)
    parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN + base, u))
    host = (parts.hostname or '').lower()
    if parts.scheme == 'https' and host == HOST and parts.port in (None, 443):
        return 'internal', parts
    if parts.scheme == 'http' and host == HOST:
        return 'insecure', parts
    if parts.scheme in ('http', 'https'):
        return 'external', parts
    return 'other', parts


def all_refs(site):
    refs = []
    for rel in site.pages:
        refs += page_refs(site, rel)
    for rel in site.files:
        if rel.endswith('.css'):
            refs += css_refs(rel, site.text(rel), sitelib.url_for(rel))
    return refs


def check_requests(site, g, refs):
    external_links = 0
    for ref in refs:
        kind, parts = classify(ref.url, ref.base)
        if kind in ('external', 'insecure') and ref.kind == 'resource':
            g.fail(loc(ref.rel, ref.line), f'{ref.what} loads {short(ref.url, 80)} from another origin; '
                   'host it on midascode.ai')
        elif kind == 'external' and ref.kind == 'link':
            external_links += 1
            g.warn(loc(ref.rel, ref.line), f'link to another site: {short(ref.url, 90)}')
    scripts = [(rel, site.text(rel), 1) for rel in site.files if rel.endswith(('.js', '.mjs'))]
    for rel in site.pages:
        for node in site.doc(rel).find_all('script'):
            if 'src' in node.attrs or (node.attrs.get('type') or '').lower() == 'application/ld+json':
                continue
            scripts.append((rel, ''.join(c.data for c in node.children if isinstance(c, Text)), node.line))
    for rel, code, line0 in scripts:
        for m in JS_URL_RE.finditer(code):
            url = m.group(2)
            full = 'https:' + url if url.startswith('//') else url
            if full.startswith(XML_NAMESPACES):
                continue
            host = (urllib.parse.urlsplit(full).hostname or '').lower()
            if host != HOST or full.startswith('http:'):
                g.fail(loc(rel, line0 + code.count('\n', 0, m.start())),
                       f'script refers to {short(url, 80)}; the site makes no third-party requests')
    return external_links


def check_links(site, g, refs):
    checked = 0
    for ref in refs:
        raw = ref.url
        kind, parts = classify(raw, ref.base)
        where = loc(ref.rel, ref.line)
        if ' ' in raw.strip() and kind not in ('inline',):
            g.fail(where, f'URL contains a space: "{short(raw, 60)}"; encode it as %20')
        if '/_wip/' in raw or raw.startswith('_wip/'):
            g.fail(where, f'{ref.what} points into /_wip/, which is never published: {short(raw, 70)}')
            continue
        if '/__review__/' in raw:
            g.fail(where, f'{ref.what} points to /__review__/, the local review mode, which is never published')
            continue
        if kind == 'empty':
            g.fail(where, f'{ref.what} is empty')
            continue
        if kind == 'javascript':
            g.fail(where, f'{ref.what} uses a javascript: URL')
            continue
        if kind == 'tel':
            g.warn(where, f'phone link {short(raw, 40)}')
            continue
        if kind == 'mailto':
            checked += 1
            check_mailto(g, where, raw)
            continue
        if kind == 'insecure':
            g.fail(where, f'{ref.what} uses http://midascode.ai; use a root-relative path or https')
            continue
        if kind in ('inline', 'external', 'other'):
            if kind == 'other':
                g.warn(where, f'{ref.what} has an unusual URL: {short(raw, 60)}')
            continue
        if ref.rel == '404.html' and kind == 'internal' and not raw.startswith(('/', '#', 'https:')):
            g.fail(where, f'relative URL "{short(raw, 50)}" in 404.html breaks when it is served for a '
                   'nested missing path; make it root-absolute')
        checked += 1
        if kind == 'fragment':
            target_rel, fragment = ref.rel if ref.rel.endswith('.html') else None, parts.fragment
            if target_rel is None:
                continue
            check_fragment(site, g, where, target_rel, urllib.parse.unquote(fragment), raw)
            continue
        path = urllib.parse.unquote(parts.path or '/')
        found = sitelib.resolve(path, site.file_set)
        if found.kind == 'missing':
            g.fail(where, f'{ref.what} points to {short(path, 70)}, which {site.missing_reason(path)}')
            continue
        target = found.target
        if found.kind == 'redirect':
            g.warn(where, f'{short(raw, 60)} redirects to {found.target}; link to it directly')
            target = sitelib.resolve(found.target, site.file_set).target
        if parts.fragment and target.endswith('.html'):
            check_fragment(site, g, where, target, urllib.parse.unquote(parts.fragment), raw)
        elif raw.endswith('#'):
            g.fail(where, f'{short(raw, 60)} ends in an empty fragment')
    return checked


def check_fragment(site, g, where, target_rel, fragment, raw):
    if not fragment:
        g.fail(where, f'"{short(raw, 50)}" is an empty fragment; link to a real target')
        return
    if fragment.lower() == 'top' or fragment.startswith(':~:'):
        return
    if fragment not in site.doc(target_rel).ids():
        g.fail(where, f'"{short(raw, 60)}": no id="{fragment}" on {sitelib.url_for(target_rel)}')


def check_mailto(g, where, raw):
    rest = raw[len('mailto:'):]
    path, _, query = rest.partition('?')
    addresses = [a for a in urllib.parse.unquote(path).split(',') if a.strip()]
    for key, values in urllib.parse.parse_qs(query).items():
        if key.lower() in ('to', 'cc', 'bcc'):
            for v in values:
                addresses += [a for a in v.split(',') if a.strip()]
    if not addresses:
        g.fail(where, f'mailto: link with no address: {short(raw, 60)}')
    for address in addresses:
        if not re.fullmatch(r'[^@\s]+@midascode\.ai', address.strip(), re.I):
            g.fail(where, f'mailto: {address.strip()} is not an @midascode.ai address')


# ---------------------------------------------------------------------------
# g) Page metadata
# ---------------------------------------------------------------------------

def is_focusable(node):
    a = node.attrs
    if 'tabindex' in a:
        try:
            return int(a['tabindex'] or '0') >= 0
        except ValueError:
            pass
    if node.foreign:
        return node.tag == 'a' and ('href' in a or 'xlink:href' in a)
    tag = node.tag
    if tag in ('a', 'area'):
        return 'href' in a
    if tag in ('button', 'select', 'textarea', 'iframe'):
        return 'disabled' not in a
    if tag == 'input':
        return (a.get('type') or '').lower() != 'hidden' and 'disabled' not in a
    if tag == 'summary':
        return bool(node.parent and node.parent.tag == 'details')
    if tag in ('audio', 'video'):
        return 'controls' in a
    return 'contenteditable' in a and (a.get('contenteditable') or '').lower() != 'false'


def metas(doc, key):
    return [e for e in doc.find_all('meta') if meta_key(e) == key]


def one_meta(g, rel, doc, key, required=True):
    found = metas(doc, key)
    if not found:
        if required:
            g.fail(rel, f'no <meta {"property" if key.startswith("og:") else "name"}="{key}">')
        return None
    if len(found) > 1:
        g.fail(loc(rel, found[1].line), f'{len(found)} <meta> tags for {key}; keep one')
    value = (found[0].attrs.get('content') or '').strip()
    if required and not value:
        g.fail(loc(rel, found[0].line), f'<meta> {key} is empty')
    return value


def check_og_image(site, g, rel, doc, url):
    m = re.fullmatch(r'https://midascode\.ai/(assets/og/[^/?#]+\.png)', url or '')
    if not m:
        g.fail(rel, f'og:image is "{short(url or "", 70)}"; it must be https://midascode.ai/assets/og/<name>.png')
        return
    image = m.group(1)
    if image not in site.file_set:
        g.fail(rel, f'og:image /{image} does not exist (or is not published)')
        return
    size = sitelib.png_size(site.root / image)
    if size is None:
        g.fail(rel, f'og:image /{image} is not a PNG')
    elif size != (1200, 630):
        g.fail(rel, f'og:image /{image} is {size[0]}×{size[1]}; it must be 1200×630')
    nbytes = (site.root / image).stat().st_size
    if nbytes >= OG_LIMIT:
        g.fail(rel, f'og:image /{image} is {nbytes // 1000} KB; keep it under 300 KB')
    for key, want in (('og:image:width', '1200'), ('og:image:height', '630')):
        value = one_meta(g, rel, doc, key, required=False)
        if value is not None and value != want:
            g.fail(rel, f'{key} is "{value}"; the card is {want}')
    if one_meta(g, rel, doc, 'og:image:alt', required=False) is None:
        g.warn(rel, 'no og:image:alt')


def check_structure(site, g, rel, doc):
    """Rules for every page, the 404 page included."""
    html_node = doc.find('html')
    lang = html_node.attrs.get('lang') if html_node else None
    if lang != 'en-GB':
        g.fail(loc(rel, html_node.line if html_node else None), f'<html lang="{lang or ""}">; it must be lang="en-GB"')
    charset = doc.find('meta', lambda e: 'charset' in e.attrs)
    if not charset or (charset.attrs.get('charset') or '').lower() != 'utf-8':
        g.fail(rel, 'no <meta charset="utf-8">')
    viewport = metas(doc, 'viewport')
    if not viewport or 'width=device-width' not in (viewport[0].attrs.get('content') or ''):
        g.fail(rel, 'no <meta name="viewport" content="width=device-width, initial-scale=1">')
    titles = doc.find_all('title', lambda e: not e.foreign)
    if len(titles) != 1:
        g.fail(rel, f'{len(titles)} <title> elements; a page needs exactly one')
    elif not titles[0].text():
        g.fail(loc(rel, titles[0].line), '<title> is empty')
    h1s = doc.find_all('h1')
    if len(h1s) != 1:
        lines = ', '.join(str(h.line) for h in h1s[:5])
        g.fail(rel, f'{len(h1s)} <h1> elements{" (lines " + lines + ")" if h1s else ""}; a page needs exactly one')

    body = doc.find('body')
    first = None
    for node in (body.iter() if body else doc.root.iter()):
        if is_focusable(node):
            first = node
            break
    if not first or first.tag != 'a' or (first.attrs.get('href') or '') != '#main':
        found = f'<{first.tag}> on line {first.line}' if first else 'nothing focusable'
        g.fail(rel, f'the first focusable element must be {FIRST_FOCUSABLE_SKIP}; found {found}')
    mains = doc.find_all('main')
    if len(mains) != 1:
        g.fail(rel, f'{len(mains)} <main> elements; a page needs exactly one, <main id="main">')
    elif mains[0].attrs.get('id') != 'main':
        g.fail(loc(rel, mains[0].line), '<main> needs id="main" (the skip link target)')
    scripts = doc.find_all('script', lambda e: e.attrs.get('src') == '/script.js')
    if not scripts:
        g.fail(rel, 'no <script src="/script.js" defer>')
    elif 'defer' not in scripts[0].attrs:
        g.fail(loc(rel, scripts[0].line), '<script src="/script.js"> needs defer')

    if rel in BENCHES:
        return
    for node in doc.elements:
        if node.tag == 'style':
            g.fail(loc(rel, node.line), 'inline <style> element; styles belong in /styles.css')
        if 'style' in node.attrs:
            g.fail(loc(rel, node.attr_line('style')), f'style attribute on <{node.tag}>; use a class in /styles.css')
        if node.tag == 'script' and 'src' not in node.attrs \
                and (node.attrs.get('type') or '').lower() != 'application/ld+json':
            g.fail(loc(rel, node.line), 'inline <script>; behaviour belongs in /script.js')
        for name in node.attrs:
            if name.startswith('on') and len(name) > 2:
                g.fail(loc(rel, node.attr_line(name)), f'inline event handler {name}= on <{node.tag}>')


def check_screen_theme(g, rel, doc, scheme, theme):
    """Every page is dark on screen (the founder's decision of 2026-11-06). The benches
    (data-page="bench") start dark and have their own LT / SYS / DK switch, so they are skipped.
    Any other page that is light on screen (data-theme "paper" or its alias "light", or
    color-scheme "light") is a WARN, not a FAIL, so /_partials/head-paper.html can still be used
    on purpose; a paper page's color-scheme and theme-color must then match it."""
    html_node = doc.find('html')
    attrs = html_node.attrs if html_node else {}
    if attrs.get('data-page') == 'bench':
        return
    data_theme = attrs.get('data-theme')
    if data_theme in ('paper', 'light') or scheme == 'light':
        g.warn(loc(rel, html_node.line if html_node else None),
               f'the page is light on screen (data-theme "{data_theme or "none"}", color-scheme "{scheme or "none"}"); '
               'every page is dark on screen since 2026-11-06, and only the benches switch to light')
    paper = data_theme == 'paper'
    want_scheme, want_theme = ('light', '#F7F5F0') if paper else ('dark', '#08090B')
    if scheme and scheme != want_scheme:
        g.warn(rel, f'color-scheme is "{scheme}" on a {"paper" if paper else "dark"} page; expected "{want_scheme}"')
    if theme and theme.upper() != want_theme:
        g.warn(rel, f'theme-color is "{theme}" on a {"paper" if paper else "dark"} page; expected {want_theme}')


def check_metadata(site, g):
    for rel in site.pages:
        doc = site.doc(rel)
        check_structure(site, g, rel, doc)
        if rel == '404.html':
            robots = ' '.join((e.attrs.get('content') or '').lower() for e in metas(doc, 'robots'))
            if 'noindex' not in robots:
                g.fail(rel, 'the 404 page needs <meta name="robots" content="noindex">')
            image = one_meta(g, rel, doc, 'og:image', required=False)
            if image:
                check_og_image(site, g, rel, doc, image)
            check_screen_theme(g, rel, doc, one_meta(g, rel, doc, 'color-scheme', required=False),
                               one_meta(g, rel, doc, 'theme-color', required=False))
            continue

        one_meta(g, rel, doc, 'description')
        canonical_links = doc.find_all('link', lambda e: 'canonical' in (e.attrs.get('rel') or '').lower().split())
        expected = sitelib.canonical_for(rel)
        canonical = None
        if len(canonical_links) != 1:
            g.fail(rel, f'{len(canonical_links)} <link rel="canonical">; a page needs exactly one ({expected})')
        else:
            canonical = (canonical_links[0].attrs.get('href') or '').strip()
            if canonical != expected:
                g.fail(loc(rel, canonical_links[0].line), f'canonical is "{canonical}"; it must be {expected}')
        one_meta(g, rel, doc, 'og:title')
        one_meta(g, rel, doc, 'og:description')
        og_url = one_meta(g, rel, doc, 'og:url')
        if og_url and og_url != expected:
            g.fail(rel, f'og:url is "{og_url}"; it must equal the canonical URL {expected}')
        image = one_meta(g, rel, doc, 'og:image')
        if image:
            check_og_image(site, g, rel, doc, image)
        card = one_meta(g, rel, doc, 'twitter:card')
        if card and card != 'summary_large_image':
            g.warn(rel, f'twitter:card is "{card}"; the cards are made for summary_large_image')
        check_screen_theme(g, rel, doc, one_meta(g, rel, doc, 'color-scheme'), one_meta(g, rel, doc, 'theme-color'))


# ---------------------------------------------------------------------------
# h) Header and footer
# ---------------------------------------------------------------------------

def serialise(node):
    """A whitespace- and attribute-order-insensitive outline of an element, minus aria-current."""
    lines = []

    def walk(n, depth):
        attrs = ' '.join(k if v is None else f'{k}="{" ".join(v.split())}"'
                         for k, v in sorted(n.attrs.items()) if k != 'aria-current')
        lines.append('  ' * depth + f'<{n.tag}{" " + attrs if attrs else ""}>')
        for c in n.children:
            if isinstance(c, Text):
                text = ' '.join(c.data.split())
                if text:
                    lines.append('  ' * (depth + 1) + text)
            else:
                walk(c, depth + 1)

    walk(node, 0)
    return lines


def chrome(doc, tag, cls):
    return doc.find(tag, lambda e: cls in e.classes)


def check_chrome(site, g):
    partials = {}
    for tag, cls, name in (('header', 'site-header', 'header.html'), ('footer', 'site-footer', 'footer.html')):
        path = site.root / '_partials' / name
        if not path.exists():
            g.fail(f'_partials/{name}', 'missing, so pages cannot be compared with it')
            continue
        node = chrome(sitelib.parse_file(path), tag, cls)
        if node is None:
            g.fail(f'_partials/{name}', f'has no <{tag} class="{cls}">')
            continue
        partials[(tag, cls)] = serialise(node)

    for rel in site.pages:
        doc = site.doc(rel)
        url = sitelib.url_for(rel)
        for (tag, cls), want in partials.items():
            node = chrome(doc, tag, cls)
            if node is None:
                g.fail(rel, f'no <{tag} class="{cls}">')
                continue
            got = serialise(node)
            if got != want:
                diff = [d for d in difflib.unified_diff(want, got, lineterm='', n=0)
                        if not d.startswith(('---', '+++', '@@'))]
                shown = '; '.join(short(d.replace('  ', ''), 80) for d in diff[:4])
                more = f' (+{len(diff) - 4} more)' if len(diff) > 4 else ''
                g.fail(loc(rel, node.line), f'<{tag}> differs from _partials/{tag}.html: {shown}{more}')
            for e in [node] + list(node.iter()):
                if 'aria-current' not in e.attrs:
                    continue
                href = e.attrs.get('href') or ''
                points = urllib.parse.urlsplit(href).path if href else ''
                if e.attrs.get('aria-current') != 'page' or points != url or '#' in href:
                    g.fail(loc(rel, e.line), f'aria-current="{e.attrs.get("aria-current")}" on a link to '
                           f'"{href}", but this page is {url}')
            if tag == 'header':
                for e in node.iter():
                    if e.tag == 'a' and e.attrs.get('href') == url and e.closest(lambda x: x.tag == 'nav') \
                            and e.attrs.get('aria-current') != 'page':
                        g.warn(loc(rel, e.line), f'the nav link to this page ({url}) needs aria-current="page"')


# ---------------------------------------------------------------------------
# i) Sitemap and robots.txt
# ---------------------------------------------------------------------------

def is_noindex(doc):
    return any('noindex' in (e.attrs.get('content') or '').lower() for e in metas(doc, 'robots'))


def check_sitemap(site, g):
    expected = {sitelib.canonical_for(rel): rel for rel in site.pages
                if rel != '404.html' and not is_noindex(site.doc(rel))}
    if 'sitemap.xml' not in site.file_set:
        g.fail('sitemap.xml', 'missing')
    else:
        try:
            tree = ET.fromstring(site.text('sitemap.xml').encode('utf-8'))
        except ET.ParseError as exc:
            g.fail('sitemap.xml', f'not valid XML: {exc}')
            tree = None
        if tree is not None:
            ns = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
            if tree.tag != ns + 'urlset':
                g.fail('sitemap.xml', 'root element must be <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">')
            listed = []
            for url in tree.iter(ns + 'url'):
                loc_el = url.find(ns + 'loc')
                value = (loc_el.text or '').strip() if loc_el is not None else ''
                listed.append(value)
                lastmod = url.find(ns + 'lastmod')
                if lastmod is not None and lastmod.text:
                    day = lastmod.text.strip()[:10]
                    try:
                        if dt.date.fromisoformat(day) > dt.date.today():
                            g.warn('sitemap.xml', f'lastmod {day} for {value} is in the future')
                    except ValueError:
                        g.fail('sitemap.xml', f'lastmod "{lastmod.text.strip()}" for {value} is not a date')
            for value in dict.fromkeys(listed):  # each URL once, in order
                if listed.count(value) > 1:
                    g.fail('sitemap.xml', f'{value} is listed {listed.count(value)} times')
                if not value.startswith(ORIGIN + '/'):
                    g.fail('sitemap.xml', f'"{value}" is not a https://midascode.ai/ URL')
                    continue
                found = sitelib.resolve(urllib.parse.unquote(urllib.parse.urlsplit(value).path), site.file_set)
                if found.kind == 'redirect':
                    g.fail('sitemap.xml', f'{value} redirects to {found.target}; list {ORIGIN}{found.target}')
                elif found.kind == 'missing':
                    g.fail('sitemap.xml', f'{value} does not resolve to a published page')
                elif value not in expected:
                    g.fail('sitemap.xml', f'{value} is not an indexable page (404 or noindex)')
            for value in expected:
                if value not in listed:
                    g.fail('sitemap.xml', f'{value} is missing ({expected[value]})')

    if 'robots.txt' not in site.file_set:
        g.fail('robots.txt', 'missing')
        return
    text = site.text('robots.txt')
    sitemaps = re.findall(r'(?im)^\s*sitemap\s*:\s*(\S+)', text)
    if f'{ORIGIN}/sitemap.xml' not in sitemaps:
        g.fail('robots.txt', f'needs the line "Sitemap: {ORIGIN}/sitemap.xml"')
    agent, blocked = None, False
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        m = re.match(r'(?i)(user-agent|disallow)\s*:\s*(.*)$', line)
        if m and m.group(1).lower() == 'user-agent':
            agent = m.group(2).strip()
        elif m and agent == '*' and m.group(2).strip() == '/':
            blocked = True
    if blocked:
        g.fail('robots.txt', 'Disallow: / for every crawler keeps the whole site out of search results')


# ---------------------------------------------------------------------------
# j) security.txt
# ---------------------------------------------------------------------------

def parse_rfc3339(value):
    v = value.strip().replace('z', 'Z')
    if v.endswith('Z'):
        v = v[:-1] + '+00:00'
    return dt.datetime.fromisoformat(v)


def check_security(site, g, today=None):
    rel = '.well-known/security.txt'
    if rel not in site.file_set:
        g.fail(rel, 'missing (it must be published at /.well-known/security.txt)')
        return
    fields = {}
    for number, line in enumerate(site.text(rel).splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        m = re.match(r'^([A-Za-z-]+)\s*:\s*(.*)$', line)
        if not m:
            g.warn(loc(rel, number), f'not a "Field: value" line: {short(line, 60)}')
            continue
        fields.setdefault(m.group(1).lower(), []).append((number, m.group(2).strip()))
    for number, value in fields.get('contact', []):
        if not value.lower().startswith(('mailto:', 'https://', 'tel:')):
            g.fail(loc(rel, number), f'Contact "{value}" must be a mailto:, https: or tel: URI')
        elif value.lower().startswith('mailto:') and not value.lower().endswith('@' + HOST):
            g.fail(loc(rel, number), f'Contact {value} is not an @midascode.ai address')
    if 'contact' not in fields:
        g.fail(rel, 'no Contact field')
    expires = fields.get('expires', [])
    if not expires:
        g.fail(rel, 'no Expires field')
    elif len(expires) > 1:
        g.fail(loc(rel, expires[1][0]), 'more than one Expires field')
    if expires:
        number, value = expires[0]
        try:
            when = parse_rfc3339(value)
        except ValueError:
            g.fail(loc(rel, number), f'Expires "{value}" is not a date and time like 2027-11-05T00:00:00Z')
            return
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        now = today or dt.datetime.now(dt.timezone.utc)
        days = (when - now).total_seconds() / 86400
        if days < 0:
            g.fail(loc(rel, number), f'Expires {value} is in the past; set a new date')
        elif days <= 60:
            g.warn(loc(rel, number), f'Expires {value} is {int(days)} days away; renew it soon')
        elif days > 366:
            g.warn(loc(rel, number), f'Expires {value} is more than a year away (RFC 9116 advises under a year)')
    for number, value in fields.get('canonical', []):
        if value != f'{ORIGIN}/{rel}':
            g.warn(loc(rel, number), f'Canonical is "{value}"; expected {ORIGIN}/{rel}')


# ---------------------------------------------------------------------------
# k) Copyright
# ---------------------------------------------------------------------------

def check_copyright(site, g):
    for rel in site.pages:
        doc = site.doc(rel)
        spans = doc.find_all(pred=lambda e: e.attrs.get('id') == 'copyright-year')
        if not spans:
            g.fail(rel, 'no <span id="copyright-year"> (script.js keeps the year current)')
        elif len(spans) > 1:
            g.fail(loc(rel, spans[1].line), f'{len(spans)} elements with id="copyright-year"')
        else:
            if spans[0].tag != 'span':
                g.fail(loc(rel, spans[0].line), f'id="copyright-year" is on <{spans[0].tag}>; use a <span>')
            if not re.fullmatch(r'(?:19|20)\d\d', spans[0].text()):
                g.warn(loc(rel, spans[0].line), f'copyright year fallback is "{spans[0].text()}"; expected a year')
        stream = doc.text_stream()
        for m in COPYRIGHT_RE.finditer(stream.text):
            node, line = stream.locate(m.start(1))
            if not (node and node.parent and node.parent.attrs.get('id') == 'copyright-year'):
                g.fail(loc(rel, line), f'hard-coded year "{m.group(0)}"; put the year in <span id="copyright-year">')


# ---------------------------------------------------------------------------
# l) HTML validation
# ---------------------------------------------------------------------------

def find_validator():
    env = os.environ.get('HTML_VALIDATE')
    if env:
        return (env, None) if os.access(env, os.X_OK) else (None, f'HTML_VALIDATE is "{env}", which is not executable')
    found = shutil.which('html-validate')
    return (found, None) if found else (None, None)


def check_html(site, g):
    binary, problem = find_validator()
    if not binary:
        g.warn('', problem + '; HTML validation skipped' if problem else 'HTML validation skipped (set HTML_VALIDATE)')
        return None
    config = HTML_VALIDATE_CONFIG
    if not config.exists():
        g.fail('scripts/htmlvalidate.json', 'missing')
        return None
    # Output goes to a file, not a pipe: Node cuts piped output off at 64 KB when the program exits.
    with tempfile.TemporaryFile(mode='w+', encoding='utf-8') as out:
        try:
            run = subprocess.run([binary, '--config', str(config), '--formatter', 'json', *site.pages],
                                 cwd=site.root, stdout=out, stderr=subprocess.PIPE, text=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired) as exc:
            g.fail('', f'html-validate did not run: {exc}')
            return None
        out.seek(0)
        stdout = out.read()
    try:
        results = json.loads(stdout or '[]')
    except ValueError:
        g.fail('', f'html-validate failed: {short(run.stderr or stdout, 160)}')
        return None
    for result in results:
        rel = os.path.relpath(result.get('filePath', ''), site.root)
        for msg in result.get('messages', []):
            where = f'{rel}:{msg.get("line")}:{msg.get("column")}'
            text = f'[{msg.get("ruleId")}] {msg.get("message")}'
            (g.fail if msg.get('severity') == 2 else g.warn)(where, text)
    return len(site.pages)


# ---------------------------------------------------------------------------
# m) Fonts
# ---------------------------------------------------------------------------

def check_fonts(site, g):
    fonts = [rel for rel in site.files if rel.endswith(('.woff2', '.woff', '.ttf', '.otf'))]
    for rel in fonts:
        folder, name = os.path.split(rel)
        licences = [f for f in site.files if os.path.dirname(f) == folder
                    and re.match(r'(?i)(ofl|license|licence)[^/]*\.(txt|md)$', os.path.basename(f))]
        key = re.sub(r'[^a-z0-9]', '', name.lower())
        match = None
        for lic in licences:
            stem = re.sub(r'(?i)^(ofl|license|licence)[-_.]?', '', Path(lic).stem)
            family = re.sub(r'[^a-z0-9]', '', stem.lower())
            if not family or family in ('11', 'ofl') or key.startswith(family):
                match = lic
                break
        if not match:
            g.warn(rel, 'no OFL licence text beside it (expected OFL-<Family>.txt in the same folder)')
        elif 'open font license' not in site.text(match).lower():
            g.warn(match, 'does not look like the SIL Open Font License text')
    return len(fonts)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description='Pre-publish check for midascode.ai.')
    parser.add_argument('--allow-confirm', action='store_true',
                        help='report data-confirm claims as WARN instead of FAIL (development)')
    parser.add_argument('--quiet', action='store_true', help='print only FAIL lines and the summary')
    args = parser.parse_args(argv)

    started = time.time()
    site = Site(ROOT)
    refs = all_refs(site)
    groups = []
    contract, contract_error = None, None
    if args.allow_confirm:
        try:
            contract = claims.Site(ROOT)
        except Exception as exc:  # report it in a), keep the other checks running
            contract_error = f'scripts/claims.py could not read the claims: {type(exc).__name__}: {exc}'

    def run(key, title, passed, fn, *fn_args):
        group = Group(key, title, passed)
        try:
            result = fn(site, group, *fn_args)
        except Exception as exc:  # one broken check must not hide the others
            group.fail('', f'the check itself crashed: {type(exc).__name__}: {exc}')
            result = None
        if callable(passed):
            group.passed = passed(result)
        groups.append(group)

    run('publish', 'Publish settings', '_config.yml matches the publish rules; nothing unexpected is published',
        check_publish)
    run('a', 'a) Claims and placeholders', 'no unconfirmed claims, placeholders or leftover template text',
        check_claims, args.allow_confirm, contract)
    if contract_error:
        groups[-1].fail('', contract_error)
    run('b', 'b) Brand', 'MidasCode.AI is written in full everywhere', check_brand)
    run('c', 'c) Glyphs', 'no → or ↗ characters', check_glyphs)
    run('d', 'd) Words', 'no banned words or vendor names', check_words)
    if not PRIVATE_TERMS:
        (groups[-1].warn if args.allow_confirm else groups[-1].fail)(
            'scripts/private-terms.txt', 'missing or empty, so the names it keeps are not checked (README.md, Content rules)')
    run('e', 'e) Third-party requests', lambda n: 'every request stays on https://midascode.ai',
        check_requests, refs)
    run('f', 'f) Internal links', lambda n: f'{n} internal links, fragments and addresses resolve',
        check_links, refs)
    run('g', 'g) Page metadata', f'{len(site.pages)} pages have complete metadata', check_metadata)
    run('h', 'h) Header and footer', 'every page’s header and footer match /_partials/', check_chrome)
    run('i', 'i) Sitemap and robots.txt', 'sitemap.xml lists exactly the indexable pages; robots.txt points to it',
        check_sitemap)
    run('j', 'j) security.txt', 'Contact and Expires present and current', check_security)
    run('k', 'k) Copyright', 'every page has <span id="copyright-year"> and no hard-coded year', check_copyright)
    run('l', 'l) HTML validation', lambda n: f'{n} pages pass html-validate', check_html)
    run('m', 'm) Font licences', lambda n: f'{n} font files, each with its OFL text', check_fonts)
    if contract is not None:
        run('n', 'n) Launch-safe edition',
            lambda r: (f'the launch-safe edition ({claims.plural(r[0], "claim")} shown as fallback text, {r[1]} '
                       'removed) passes the brand, glyph, word, link, metadata, header/footer and HTML checks'
                       if r else 'the launch-safe edition was not checked'),
            check_launch_safe, contract, list(groups))

    fails = sum(1 for gr in groups for i in gr.items if i[0] == 'FAIL')
    warns = sum(1 for gr in groups for i in gr.items if i[0] == 'WARN')
    out = []
    if not args.quiet:
        out.append(f'MidasCode.AI pre-publish check · {len(site.pages)} pages, {len(site.files)} published files · {ROOT}')
    for gr in groups:
        items = [i for i in gr.items if i[0] == 'FAIL'] if args.quiet else gr.items
        if args.quiet and not items:
            continue
        out.append('')
        out.append(gr.title)
        if not gr.items:
            out.append(f'  PASS  {gr.passed}')
        for level, where, msg in sorted(items, key=lambda i: (i[0] != 'FAIL', _sort_key(i[1]))):
            out.append(f'  {level}  {where + "  " if where else ""}{msg}')
    counts = {s: sum(1 for gr in groups if gr.status == s) for s in ('PASS', 'WARN', 'FAIL')}
    out.append('')
    out.append(f'Summary: {len(groups)} checks · {counts["PASS"]} passed · {counts["WARN"]} with warnings · '
               f'{counts["FAIL"]} failed · {fails} FAIL and {warns} WARN lines · {time.time() - started:.1f} s')
    out.append('Result: FAIL. Fix every FAIL before publishing.' if fails else
               ('Result: PASS, with warnings to read.' if warns else 'Result: PASS.'))
    print('\n'.join(out))
    return 1 if fails else 0


def _sort_key(where):
    m = re.match(r'^(.*?)(?::(\d+))?(?::(\d+))?$', where or '')
    return (m.group(1), int(m.group(2) or 0), int(m.group(3) or 0)) if m else (where, 0, 0)


if __name__ == '__main__':
    sys.exit(main())
