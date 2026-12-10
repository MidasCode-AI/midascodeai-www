#!/usr/bin/env python3
"""Local preview of midascode.ai, served the way GitHub Pages will publish it.

    python3 scripts/preview.py [--port 8765] [--host 127.0.0.1] [--no-review]

It serves the repository this script lives in, from any working directory,
and behaves like GitHub Pages:

  * only files GitHub Pages publishes are served (the rules are in
    scripts/sitelib.py and /_config.yml); anything else, missing or not
    published (_partials/, _og/, scripts/, README.md ...), gets the content
    of /404.html with status 404;
  * /dir redirects to /dir/, /dir/ serves dir/index.html, and /name serves
    name.html when it exists; query strings are ignored when looking up files
    (a redirect keeps them);
  * every response carries Cache-Control: no-store, so a reload always shows
    the files as they are now.

Review mode (on unless --no-review; ?review=off or ?review=on on any URL
switches it for that request) adds the founder's review overlay to every HTML
page: each unconfirmed claim (an element with data-confirm, see the claim
contract at the top of scripts/claims.py) is outlined and numbered; hovering
or focusing it shows its question, its tier (core or detail) and its fallback,
what the page says if the founder says no. A panel lists the page's claims
with their core and detail counts, and has a "Launch-safe view" switch and
the way back. The overlay (scripts/review/) and its data are added only by
this server, to the response, so published files never contain them.

Launch-safe view: ?claims=safe on any URL serves the launch-safe edition of
that page, every claim replaced by its fallback exactly as
`scripts/claims.py safe` writes it; a claim that breaks the contract (no
fallback yet, say) stays as written. The mode lives in the URL, not in a
cookie: in the served page every internal link (<a href> and <area href> to a
path on this site) carries ?claims=safe, so browsing keeps the mode, and
removing the parameter (the overlay's "Back to the marked view") leaves it.
With review mode on, fallbacks are outlined and removed claims marked for the
overlay; with review mode off (?review=off, or --no-review) the page is the
edition itself, links aside: use that for screenshots and QA.

/__review__/claims lists every decision (claims grouped by question), core
first, with each place, its marked text and its fallback, and the core and
detail counts. /__review__/claims.json is the same as JSON (the register that
`scripts/claims.py register` writes).

/__review__/answer is where the founder answers them: every decision with Yes,
No and Not sure yet, a note, and a field for each value a yes needs, with the
notes of the founder's decision sheet when .review/decision-sheet.md exists.
Each change is saved at once (POST /__review__/answers) to .review/answers.json,
which git ignores; /__review__/answers.json returns it, and the page reads it
again when it comes back into view. Those three answer only requests from this
machine, and a save only from this server's own page. --answers may name a file
in .review/ or outside the repository, nowhere else. scripts/answers.py renders
the page, keeps the file and exports the answers.

/__review__/drafts/ lists the pages kept in .review/drafts/, which git ignores,
and /__review__/drafts/<folder>/ shows one of them, with a band that says it is
a hidden draft. Only .html pages are served, and only to this machine, so a
page set aside there can still be read without ever being published.

Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True  # keep scripts/ free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sitelib  # noqa: E402
import claims  # noqa: E402
import answers  # noqa: E402

ROOT = sitelib.REPO_ROOT
REVIEW_DIR = Path(__file__).resolve().parent / 'review'
REVIEW_PREFIX = '/__review__/'
DRAFTS_DIR = ROOT / '.review' / 'drafts'   # pages set aside: never published, shown only to this machine
DRAFT_BANNER = ('<div role="note" style="padding:10px 16px;background:#3d2e05;color:#ffe08a;'
                'font:600 14px/1.4 system-ui,sans-serif;text-align:center">'
                'Hidden draft, on this Mac only: not part of the site and not in git.</div>')
REVIEW_SNIPPET = ('<link rel="stylesheet" href="/__review__/review.css">'
                  '<script src="/__review__/review.js" defer></script>')
SAFE_PARAM = ('claims', 'safe')
ANSWER_STORE = answers.Store()          # --answers changes it
SHEET_PATH = answers.SHEET_PATH         # --sheet changes it
LOOPBACK = {'127.0.0.1', '::1', '::ffff:127.0.0.1'}
LOCAL_NAMES = {'127.0.0.1', 'localhost', '::1'}
ANSWER_PAGE_HEADERS = {
    'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'no-referrer',
}

CONTENT_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.mjs': 'text/javascript; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
    '.woff2': 'font/woff2',
    '.woff': 'font/woff',
    '.txt': 'text/plain; charset=utf-8',
    '.xml': 'application/xml',
    '.json': 'application/json; charset=utf-8',
    '.webmanifest': 'application/manifest+json',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.avif': 'image/avif',
    '.gif': 'image/gif',
    '.pdf': 'application/pdf',
}


def content_type(path):
    return CONTENT_TYPES.get(Path(path).suffix.lower(), 'application/octet-stream')


def missing_note(url_path):
    """For the log: why a path that is there on disk is still a 404."""
    rel = url_path.lstrip('/')
    parts = rel.split('/')
    if not rel or '..' in parts or '\\' in rel or '\0' in rel:
        return ''
    target = ROOT / rel
    if target.is_dir():
        target = target / 'index.html'
    try:
        if not target.is_file():
            return ''
        target.resolve().relative_to(ROOT)
    except (OSError, ValueError):
        return ''
    if not sitelib.is_publishable_path(rel):
        return '  (on disk, but GitHub Pages does not publish it)'
    return '  (no file with exactly this name: GitHub Pages is case-sensitive)'


# ---------------------------------------------------------------------------
# HTML pages: review overlay and launch-safe view
# ---------------------------------------------------------------------------

def data_script(data):
    """The overlay's data, as a JSON block that no browser runs."""
    text = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    text = text.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    return f'<script type="application/json" id="mcr-data">{text}</script>'


def inject_review(text, data=None):
    """Add the review overlay (and its data) just before </body>, or at the end if there is none."""
    snippet = (data_script(data) if data is not None else '') + REVIEW_SNIPPET
    i = text.lower().rfind('</body>')
    return text + snippet if i < 0 else text[:i] + snippet + text[i:]


def with_param(href, name, value):
    """href with name=value in its query, or None when href doesn't lead to a page on this site."""
    h = href.strip()
    if not h or h.startswith(('#', '//')):
        return None
    parts = urllib.parse.urlsplit(h)
    if parts.scheme or parts.netloc or parts.path.startswith(REVIEW_PREFIX):
        return None
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k != name]
    query.append((name, value))
    return urllib.parse.urlunsplit(('', '', parts.path, urllib.parse.urlencode(query), parts.fragment))


def carry_param(text, name, value):
    """Every internal <a href> and <area href> in the page, with name=value added (edited in place)."""
    doc = sitelib.parse_html(text)
    edits = []
    for node in doc.elements:
        if node.tag not in ('a', 'area') or not node.attrs.get('href'):
            continue
        new = with_param(node.attrs['href'], name, value)
        attr = next((a for a in claims.parse_start_tag(node.raw) or () if a.name == 'href'), None)
        if new is None or attr is None or attr.vstart is None:
            continue
        quoted = claims.esc_attr(new, attr.quote or '"')
        if not attr.quote:  # an unquoted value becomes a quoted one
            quoted = f'"{quoted}"'
        edits.append(claims.Edit(node.start + attr.vstart, node.start + attr.vend, quoted))
    return claims.apply_edits(text, edits)


def overlay_data(page, mode, error=None):
    """What the overlay needs about each claim on the page (numbered as it numbers them)."""
    items = []
    for c in page.claims if page else ():
        if c.number is None:
            continue
        items.append({
            'i': c.index, 'n': c.number, 'key': c.key, 'question': c.question,
            'tier': c.valid_tier, 'tierRaw': c.tier, 'hasFallback': c.has_fallback, 'fallback': c.fallback,
            'outcome': c.outcome, 'text': claims.clip(c.text, 400), 'tag': c.tag, 'head': c.in_head,
            'problems': list(c.problems), 'lint': [f'{lvl}: {msg}' for lvl, msg in c.lint],
        })
    return {'mode': mode, 'page': page.url if page else '', 'claims': items, 'error': error}


def render_page(rel, body, review, safe):
    """An HTML page as served: launch-safe if asked, with the overlay in review mode."""
    if not (review or safe):
        return body
    text = body.decode('utf-8', errors='surrogateescape')
    page, error = None, None
    try:
        page = claims.Page(rel, text)
        if safe:
            text = carry_param(claims.safe_edit(page, annotate=review).text, *SAFE_PARAM)
    except Exception as exc:  # never lose the page over a claims problem; say so in the overlay
        error = f'{type(exc).__name__}: {exc}'
        sys.stderr.write(f'claims: {rel}: {error}\n')
    if review:
        text = inject_review(text, overlay_data(page, 'safe' if safe else 'marked', error))
    return text.encode('utf-8', errors='surrogateescape')


# ---------------------------------------------------------------------------
# /__review__/claims
# ---------------------------------------------------------------------------

CLAIMS_NOTE = ('Each decision is one question for the founder; every claim that asks it is a place. '
               'Core decisions need an answer before launch; detail ones read fine with their fallback. '
               'If a decision is never confirmed, each place shows its fallback (or is removed): that is the '
               'launch-safe edition, <code>?claims=safe</code> on any page. Answer them on '
               '<a href="/__review__/answer">the answer page</a>, which saves to <code>.review/answers.json</code>; '
               '<code>scripts/answers.py export</code> turns the answers into input for <code>scripts/claims.py apply</code>. '
               '<code>scripts/check.sh</code> fails while any claim remains.')  # HTML, written here

CLAIMS_CSS = '''
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; background: #fff; color: #1d1b20;
  font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif; }
main { max-width: 56rem; margin: 0 auto; padding: 32px 20px 72px; }
a { color: #a3135f; text-underline-offset: .18em; }
a:hover { color: #1d1b20; }
a:focus-visible { outline: 2px solid #E5399B; outline-offset: 2px; border-radius: 2px; }
code { font: 13px ui-monospace, SFMono-Regular, Menlo, monospace; white-space: nowrap; }
.kicker { margin: 0 0 10px; font: 600 12px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace;
  letter-spacing: .06em; text-transform: uppercase; color: #5e5866; }
h1 { margin: 0; font-size: 30px; line-height: 1.2; letter-spacing: -.01em; }
.sub { margin: 6px 0 0; color: #5e5866; }
.stats { display: flex; flex-wrap: wrap; gap: 10px; margin: 18px 0 0; padding: 0; list-style: none; }
.stats li { padding: 8px 12px; border: 1px solid #e4e0e8; border-radius: 6px; min-width: 9rem; }
.stats b { display: block; font-size: 22px; line-height: 1.2; font-variant-numeric: tabular-nums; }
.stats span { color: #5e5866; font-size: 14px; }
.stats .core { border-color: #E5399B; }
.stats .bad b { color: #b42318; }
.note { margin: 20px 0 0; padding: 2px 0 2px 14px; border-left: 3px solid #E5399B; max-width: 46rem; }
.links { margin: 14px 0 0; display: flex; flex-wrap: wrap; gap: 6px 20px; }
.jump { margin: 18px 0 0; padding: 0; list-style: none; display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 15px; }
section { margin-top: 32px; padding-top: 18px; border-top: 1px solid #e4e0e8; }
h2 { margin: 0; font-size: 20px; line-height: 1.3; }
h2 .count { font-weight: 400; color: #5e5866; font-size: 16px; }
.lead { margin: 4px 0 0; color: #5e5866; font-size: 15px; }
ol.decisions { list-style: none; margin: 8px 0 0; padding: 0; }
.dec { padding: 16px 0; border-bottom: 1px solid #efedf1; }
.dhead { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; margin: 0; font-size: 13px; color: #5e5866; }
.n { min-width: 2.5rem; padding: 1px 6px; border-radius: 3px; background: #E5399B; color: #000;
  font: 700 13px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif; text-align: center;
  font-variant-numeric: tabular-nums; }
.tier { padding: 0 6px; border: 1px solid currentColor; border-radius: 3px; font-weight: 600; font-size: 12px;
  text-transform: uppercase; letter-spacing: .04em; }
.tier-core { color: #a3135f; }
.tier-detail { color: #4b5563; }
.tier-none, .tier-conflict { color: #b42318; }
.q { margin: 6px 0 0; font-weight: 600; font-size: 17px; overflow-wrap: anywhere; }
.ph { margin: 4px 0 0; font-size: 14px; color: #3b3740; }
ol.places { list-style: none; margin: 10px 0 0; padding: 0 0 0 14px; border-left: 2px solid #efedf1; }
ol.places > li { padding: 6px 0 8px; }
.where { margin: 0; font-size: 15px; overflow-wrap: anywhere; }
.src { color: #5e5866; font-size: 13px; }
.t { margin: 3px 0 0; color: #3b3740; overflow-wrap: anywhere; }
.fb { margin: 3px 0 0; overflow-wrap: anywhere; }
.k { display: inline-block; margin-right: 6px; font-size: 12px; font-weight: 700; color: #0b6e63;
  text-transform: uppercase; letter-spacing: .04em; }
.gone { color: #0b6e63; font-weight: 600; }
.bad { color: #b42318; font-weight: 600; }
ul.probs { margin: 4px 0 0; padding-left: 18px; color: #b42318; font-size: 14px; }
ul.probs .warn { color: #8a5a00; }
.go { margin: 4px 0 0; font-size: 13px; display: flex; flex-wrap: wrap; gap: 4px 16px; }
.quiet { list-style: none; margin: 8px 0 0; padding: 0; display: flex; flex-wrap: wrap; gap: 4px 18px; }
.none { margin: 10px 0 0; color: #3b3740; }
'''

GROUPS = (('core', 'Answer before launch', 'Core: the page needs the founder’s answer before launch '
                                           '(a question marked core in one place and detail in another is here too).'),
          ('none', 'No tier yet', 'The page owner must set data-tier="core" or "detail".'),
          ('detail', 'Detail', 'The page reads fine with the fallback, so these can wait.'))


def _group_of(d):
    return 'core' if d.tier in ('core', 'conflict') else ('detail' if d.tier == 'detail' else 'none')


def render_claims_page(root=ROOT):
    esc = lambda s: html.escape(str(s), quote=True)  # noqa: E731
    site = claims.Site(root)
    s = claims.summary(site)
    every = list(site.claims())
    out = ['<!doctype html>\n<html lang="en-GB">\n<head>\n<meta charset="utf-8">\n'
           '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
           '<meta name="robots" content="noindex">\n'
           f'<title>Decisions to answer ({s["decisions"]}) · MidasCode.AI preview</title>\n'
           f'<style>{CLAIMS_CSS}</style>\n</head>\n<body>\n<main>\n']
    out.append('<p class="kicker">MidasCode.AI · local preview · review mode</p>\n')
    pages_with = [p for p in site.pages if p.claims]
    if every:
        out.append(f'<h1>{claims.plural(s["decisions"], "decision")} to answer</h1>\n')
        out.append(f'<p class="sub">{claims.plural(s["claims"], "claim")} on {len(pages_with)} of {len(site.pages)} '
                   f'pages. Read from the working tree at {time.strftime("%H:%M:%S")}; reload to refresh.</p>\n')
    else:
        out.append('<h1>No claims to confirm</h1>\n')
        out.append(f'<p class="sub">None of the {len(site.pages)} pages has a data-confirm claim. '
                   f'Read from the working tree at {time.strftime("%H:%M:%S")}.</p>\n')
    o = s['outcomes']
    stats = [('core', s['core']['decisions'], f'core, {claims.plural(s["core"]["claims"], "place")}'),
             ('', s['detail']['decisions'], f'detail, {claims.plural(s["detail"]["claims"], "place")}')]
    if s['no_tier']['decisions']:
        stats.append(('bad', s['no_tier']['decisions'], f'no tier yet, {claims.plural(s["no_tier"]["claims"], "place")}'))
    stats.append(('', s['placeholders']['names'], f'placeholders in {claims.plural(s["placeholders"]["places"], "place")}'))
    stats.append(('', o['replace_text'] + o['remove'], f'fallbacks ready ({o["remove"]} remove)'))
    if o['invalid']:
        stats.append(('bad', o['invalid'], 'claims break the contract'))
    if every:
        out.append('<ul class="stats" aria-label="Counts">' + ''.join(
            f'<li class="{cls}"><b>{n}</b><span>{esc(label)}</span></li>' for cls, n, label in stats) + '</ul>\n')
    out.append(f'<p class="note">{CLAIMS_NOTE}</p>\n')
    out.append('<p class="links"><a href="/__review__/answer">Answer them</a>'
               '<a href="/?claims=safe">Read the site launch-safe</a>'
               '<a href="/__review__/claims.json">claims.json</a></p>\n')

    grouped = {key: [d for d in site.decisions if _group_of(d) == key] for key, _, _ in GROUPS}
    present = [(key, title, lead) for key, title, lead in GROUPS if grouped[key]]
    if len(present) > 1:
        out.append('<ul class="jump" aria-label="Groups">' + ''.join(
            f'<li><a href="#g-{key}">{esc(title)}</a> ({len(grouped[key])})</li>' for key, title, _ in present) + '</ul>\n')

    for key, title, lead in present:
        ds = grouped[key]
        places = sum(len(d.claims) for d in ds)
        out.append(f'<section id="g-{key}" aria-labelledby="g-{key}-h">\n<h2 id="g-{key}-h">{esc(title)} '
                   f'<span class="count">· {claims.plural(len(ds), "decision")}, {claims.plural(places, "place")}</span></h2>\n'
                   f'<p class="lead">{esc(lead)}</p>\n<ol class="decisions">\n')
        for d in ds:
            tier = d.tier or 'none'
            tier_label = {'conflict': 'core and detail', 'none': 'no tier'}.get(tier, tier)
            out.append(f'<li class="dec" id="k-{esc(d.key)}"><p class="dhead"><span class="n">{d.id}</span>'
                       f'<span class="tier tier-{tier}">{esc(tier_label)}</span><code>{esc(d.key)}</code>'
                       f'<span>{claims.plural(len(d.claims), "place")}</span></p>'
                       f'<p class="q">{esc(d.question)}</p>')
            if d.placeholders:
                out.append(f'<p class="ph">Values needed if confirmed: {esc(", ".join(d.placeholders))}</p>')
            out.append('<ol class="places">')
            for c in d.claims:
                section, anchor, within = c.where()
                label = c.page.name + (f' › {section}' if section else '') + (f' › {within}' if within else '')
                link = c.page.url + (f'#{anchor}' if anchor else '')
                safe = c.page.url + '?claims=safe' + (f'#{anchor}' if anchor else '')
                where = 'in the page head, ' if c.in_head else ''
                out.append(f'<li><p class="where"><a href="{esc(link)}">{esc(label)}</a> '
                           f'<span class="src">· <code>{esc(c.page.rel)}:{c.line}</code> · {where}&lt;{esc(c.tag)}&gt;'
                           + (f' · {esc(c.tier)}' if d.tier == 'conflict' else '') + '</span></p>')
                out.append(f'<p class="t">“{esc(c.text)}”</p>' if c.text else '<p class="t">(no text)</p>')
                if not c.has_fallback:
                    fb = '<span class="bad">no fallback yet</span>'
                elif c.fallback == '':
                    fb = '<span class="gone">removed</span>'
                else:
                    fb = f'“{esc(c.fallback)}”'
                out.append(f'<p class="fb"><span class="k">If not confirmed</span>{fb}</p>')
                notes = [('', m) for m in c.problems] + [('' if lvl == 'FAIL' else 'warn', f'If not confirmed, {m}')
                                                         for lvl, m in c.lint]
                if notes:
                    out.append('<ul class="probs">' + ''.join(
                        f'<li class="{cls}">{esc(m)}</li>' for cls, m in notes) + '</ul>')
                go = []
                if c.number and not c.in_head:
                    go.append(f'<a href="{esc(c.page.url)}?confirm={c.number}">Show claim {c.number}</a>')
                go.append(f'<a href="{esc(safe)}">Launch-safe</a>')
                out.append(f'<p class="go">{"".join(go)}</p></li>')
            out.append('</ol></li>\n')
        out.append('</ol>\n</section>\n')

    stray = [(p, line, msg) for p in site.pages for line, msg in p.stray]
    no_question = [c for c in every if not c.question]
    if stray or no_question:
        out.append('<section aria-labelledby="probs-h">\n<h2 id="probs-h">Problems outside the decisions</h2>\n'
                   '<ul class="probs">')
        for p, line, msg in stray:
            out.append(f'<li><code>{esc(p.rel)}:{line}</code> {esc(msg)}</li>')
        for c in no_question:
            out.append(f'<li><code>{esc(c.page.rel)}:{c.line}</code> data-confirm has no question</li>')
        out.append('</ul>\n</section>\n')

    without = [p for p in site.pages if not p.claims]
    if without:
        out.append('<section aria-labelledby="none-h">\n<h2 id="none-h">Pages with no claims</h2>\n<ul class="quiet">')
        for p in without:
            out.append(f'<li><a href="{esc(p.url)}">{esc(p.url)}</a></li>')
        out.append('</ul>\n</section>\n')

    out.append('</main>\n</body>\n</html>\n')
    return ''.join(out).encode('utf-8')


def render_claims_json(root=ROOT):
    site = claims.Site(root)
    return (json.dumps(claims.register_data(site), ensure_ascii=False, indent=2) + '\n').encode('utf-8')


# ---------------------------------------------------------------------------
# The server
# ---------------------------------------------------------------------------

class PreviewHandler(BaseHTTPRequestHandler):
    server_version = 'midascode-preview/1.1'
    protocol_version = 'HTTP/1.1'
    review_default = True

    def do_GET(self):
        self.respond(head=False)

    def do_HEAD(self):
        self.respond(head=True)

    def do_POST(self):
        self.note = ''
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path or '/', errors='replace')
        if path != REVIEW_PREFIX + 'answers':
            self.close_connection = True  # the body was not read
            return self.send(HTTPStatus.METHOD_NOT_ALLOWED, b'Only the answer page saves here.\n',
                             'text/plain; charset=utf-8', extra={'Allow': 'GET, HEAD'})
        return self.save_answer()

    # -- plumbing --
    def send(self, status, body=b'', ctype='text/html; charset=utf-8', head=False, extra=None):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def log_request(self, code='-', size='-'):
        code = getattr(code, 'value', code)
        sys.stderr.write(f'{code} {self.command} {self.path}{getattr(self, "note", "")}\n')

    def log_message(self, fmt, *args):
        sys.stderr.write((fmt % args) + '\n')

    # -- routing --
    def respond(self, head):
        self.note = ''  # one handler serves every request on a kept-alive connection
        split = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(split.query)
        review = self.review_default
        flag = (query.get('review') or [''])[-1].lower()
        if flag in ('off', '0', 'false', 'no'):
            review = False
        elif flag in ('on', '1', 'true', 'yes'):
            review = True
        safe = (query.get(SAFE_PARAM[0]) or [''])[-1].lower() == SAFE_PARAM[1]
        path = urllib.parse.unquote(split.path or '/', errors='replace')

        if path == REVIEW_PREFIX.rstrip('/') or path.startswith(REVIEW_PREFIX):
            return self.serve_review(path, head, query)

        files = set(sitelib.publishable_files(ROOT))
        found = sitelib.resolve(path, files)
        if found.kind == 'redirect':
            location = urllib.parse.quote(found.target) + (f'?{split.query}' if split.query else '')
            body = f'<!doctype html><title>Moved</title><a href="{html.escape(location)}">{html.escape(location)}</a>\n'
            return self.send(HTTPStatus.MOVED_PERMANENTLY, body.encode(), head=head, extra={'Location': location})
        if found.kind == 'file':
            if answers._place((ROOT / found.target).resolve()) == 'review':
                # A link into .review/: git ignores its target, so GitHub Pages can't have it, and it may hold the
                # founder's answers.
                self.note = ' (a link into .review/, not served)'
                return self.not_found(files, head, review, safe)
            try:
                body = (ROOT / found.target).read_bytes()
            except OSError:
                return self.not_found(files, head, review, safe)
            ctype = content_type(found.target)
            if ctype.startswith('text/html'):
                body = render_page(found.target, body, review, safe)
            return self.send(HTTPStatus.OK, body, ctype, head)
        self.note = missing_note(path)
        return self.not_found(files, head, review, safe)

    def not_found(self, files, head, review, safe=False):
        if '404.html' in files:
            try:
                body = render_page('404.html', (ROOT / '404.html').read_bytes(), review, safe)
                return self.send(HTTPStatus.NOT_FOUND, body, head=head)
            except OSError:
                pass
        return self.send(HTTPStatus.NOT_FOUND, b'404 Not Found\n', 'text/plain; charset=utf-8', head)

    # -- answers: only from this machine, saved only from this server's own page --
    def local_problem(self, post=False):
        """Why this request may not reach the answers, or None."""
        host = (self.headers.get('Host') or '').strip().lower()
        name = host[1:host.find(']')] if host.startswith('[') else host.rsplit(':', 1)[0]
        if self.client_address[0] not in LOOPBACK or name not in LOCAL_NAMES:
            return 'The answer page works only on this Mac, at http://127.0.0.1.'
        if post:
            if (self.headers.get('Origin') or '').lower() != f'http://{host}':
                return 'Answers are saved only from the answer page of this preview server.'
            fetch_site = self.headers.get('Sec-Fetch-Site')
            if fetch_site and fetch_site != 'same-origin':
                return 'Answers are saved only from the answer page of this preview server.'
        return None

    def reply_json(self, status, payload):
        body = (json.dumps(payload, ensure_ascii=False) + '\n').encode('utf-8')
        return self.send(status, body, 'application/json; charset=utf-8')

    def save_answer(self):
        problem = self.local_problem(post=True)
        if problem:
            self.close_connection = True
            return self.reply_json(HTTPStatus.FORBIDDEN, {'ok': False, 'error': problem})
        if (self.headers.get('Content-Type') or '').split(';')[0].strip().lower() != 'application/json':
            self.close_connection = True
            return self.reply_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {'ok': False, 'error': 'Answers are sent as JSON.'})
        try:
            length = int(self.headers.get('Content-Length') or '')
        except ValueError:
            self.close_connection = True
            return self.reply_json(HTTPStatus.LENGTH_REQUIRED, {'ok': False, 'error': 'The answer came without a length.'})
        if not 0 < length <= answers.MAX_BODY:
            self.close_connection = True
            return self.reply_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {'ok': False, 'error': 'That answer is too long to save.'})
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self.reply_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': 'The page sent something that is not JSON.'})
        try:
            # Only a policy question needs the decision sheet; a sheet that can't be read never blocks the others.
            key = data.get('key') if isinstance(data, dict) else None
            sheet = answers.Sheet.load(SHEET_PATH) if isinstance(key, str) and key.startswith('policy-') else None
            result = answers.save_answer(ANSWER_STORE, data, claims.Site(ROOT), sheet)
        except answers.AnswerError as exc:
            self.note = f'  (refused: {exc})'
            return self.reply_json(exc.status, {'ok': False, 'error': str(exc), **exc.extra})
        except OSError as exc:
            return self.reply_json(HTTPStatus.INTERNAL_SERVER_ERROR,
                                   {'ok': False, 'error': f'Nothing was saved: {exc.strerror or exc}.'})
        except Exception as exc:  # a save always gets an answer, never a dropped connection
            return self.reply_json(HTTPStatus.INTERNAL_SERVER_ERROR,
                                   {'ok': False, 'error': f'Nothing was saved: {type(exc).__name__}: {exc}'})
        self.note = f'  (saved {result["key"]})'
        return self.reply_json(HTTPStatus.OK, result)

    def serve_answers(self, name, head, query=None):
        problem = self.local_problem()
        if problem:
            return self.send(HTTPStatus.FORBIDDEN, (problem + '\n').encode('utf-8'), 'text/plain; charset=utf-8', head)
        try:
            if name == 'answers.json':
                body = (json.dumps(ANSWER_STORE.load(), ensure_ascii=False, indent=1) + '\n').encode('utf-8')
                return self.send(HTTPStatus.OK, body, content_type(name), head)
            # ?all=1 lists the optional (detail) questions too.
            show_all = ((query or {}).get('all') or [''])[-1].lower() in ('1', 'on', 'true', 'yes')
            body = answers.render_page(ANSWER_STORE, SHEET_PATH, show_all=show_all)
        except Exception as exc:  # show the problem instead of a dropped connection
            body = f'<!doctype html><title>Answers</title><pre>{html.escape(repr(exc))}</pre>'.encode()
            return self.send(HTTPStatus.INTERNAL_SERVER_ERROR, body, head=head)
        return self.send(HTTPStatus.OK, body, head=head, extra=ANSWER_PAGE_HEADERS)

    def serve_review(self, path, head, query=None):
        name = path[len(REVIEW_PREFIX):] if path.startswith(REVIEW_PREFIX) else ''
        if name in ('answer', 'answers.json'):
            return self.serve_answers(name, head, query)
        if name in ('', 'claims', 'claims/', 'claims.json'):
            if name not in ('claims', 'claims.json'):
                return self.send(HTTPStatus.FOUND, b'', head=head, extra={'Location': REVIEW_PREFIX + 'claims'})
            try:
                if name == 'claims.json':
                    return self.send(HTTPStatus.OK, render_claims_json(), content_type(name), head)
                body = render_claims_page()
            except Exception as exc:  # show the problem instead of a dropped connection
                body = f'<!doctype html><title>Claims</title><pre>{html.escape(repr(exc))}</pre>'.encode()
                return self.send(HTTPStatus.INTERNAL_SERVER_ERROR, body, head=head)
            return self.send(HTTPStatus.OK, body, head=head)
        if name in ('review.js', 'review.css', 'answer.js', 'answer.css'):
            try:
                return self.send(HTTPStatus.OK, (REVIEW_DIR / name).read_bytes(), content_type(name), head)
            except OSError:
                pass
        if name == 'drafts' or name.startswith('drafts/'):
            return self.serve_draft(name[len('drafts'):].strip('/'), head)
        return self.send(HTTPStatus.NOT_FOUND, b'Not a review-mode file\n', 'text/plain; charset=utf-8', head)

    # -- drafts: pages kept in .review/drafts/, from this machine only, never published --
    def serve_draft(self, rel, head):
        problem = self.local_problem()
        if problem:
            return self.send(HTTPStatus.FORBIDDEN, (problem + '\n').encode('utf-8'), 'text/plain; charset=utf-8', head)
        text = 'text/plain; charset=utf-8'
        base = DRAFTS_DIR.resolve()
        target = (base / rel).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return self.send(HTTPStatus.NOT_FOUND, b'No such draft\n', text, head)
        if target.is_dir():
            if not urllib.parse.urlsplit(self.path).path.endswith('/'):  # relative links resolve against the folder
                location = urllib.parse.quote(REVIEW_PREFIX + 'drafts/' + (rel + '/' if rel else ''))
                return self.send(HTTPStatus.MOVED_PERMANENTLY, b'', head=head, extra={'Location': location})
            if target == base:
                return self.send(HTTPStatus.OK, self.draft_list(base), head=head, extra={'X-Robots-Tag': 'noindex'})
            target = target / 'index.html'
        if target.suffix.lower() != '.html':
            return self.send(HTTPStatus.NOT_FOUND, b'Only draft pages are served here\n', text, head)
        try:
            body = target.read_bytes()
        except OSError:
            return self.send(HTTPStatus.NOT_FOUND, b'No such draft\n', text, head)
        body = re.sub(rb'<body\b[^>]*>', lambda m: m.group(0) + DRAFT_BANNER.encode('utf-8'), body, count=1)
        return self.send(HTTPStatus.OK, body, head=head, extra={'X-Robots-Tag': 'noindex'})

    @staticmethod
    def draft_list(base):
        items = ''.join(
            f'<li><a href="{html.escape(urllib.parse.quote(p.parent.name))}/">{html.escape(p.parent.name)}</a></li>'
            for p in sorted(base.glob('*/index.html')))
        return (f'<!doctype html><meta charset="utf-8"><title>Hidden drafts</title>{DRAFT_BANNER}'
                f'<h1>Hidden drafts</h1><ul>{items or "<li>None</li>"}</ul>\n').encode('utf-8')


class PreviewServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        # A browser that cancels a request (navigating away mid-load) is not an error.
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Preview midascode.ai locally, as GitHub Pages will publish it.')
    parser.add_argument('--port', type=int, default=8765, help='port to listen on (default 8765)')
    parser.add_argument('--host', default='127.0.0.1', help='address to listen on (default 127.0.0.1)')
    parser.add_argument('--no-review', action='store_true',
                        help='start with review mode off (?review=on on a URL turns it on for that page)')
    parser.add_argument('--answers', default=None,
                        help='where the answer page saves: in .review/, which git ignores, or outside the repository '
                             '(default .review/answers.json)')
    parser.add_argument('--sheet', default=None,
                        help='the decision sheet whose notes the answer page shows (default .review/decision-sheet.md)')
    args = parser.parse_args(argv)

    global ANSWER_STORE, SHEET_PATH
    ANSWER_STORE = answers.Store(args.answers)
    problem = answers.location_problem(args.answers or ANSWER_STORE.path)   # as given: a link's own place counts too
    if problem:
        sys.stderr.write(f'--answers: {problem}\n')
        return 2
    SHEET_PATH = Path(args.sheet) if args.sheet else answers.SHEET_PATH
    PreviewHandler.review_default = not args.no_review
    try:
        server = PreviewServer((args.host, args.port), PreviewHandler)
    except OSError as exc:
        sys.stderr.write(f'Cannot listen on {args.host}:{args.port}: {exc.strerror or exc}. '
                         'Is another preview running? Choose another port with --port.\n')
        return 1

    base = f'http://{args.host}:{args.port}'
    print(f'Preview: {base}/  ·  launch-safe: {base}/?claims=safe  ·  decisions to answer: {base}{REVIEW_PREFIX}claims'
          f'  ·  answer them: {base}{REVIEW_PREFIX}answer', flush=True)
    state = 'off (add ?review=on to a URL to see it)' if args.no_review else 'on (add ?review=off to a URL to hide it)'
    print(f'Serving {ROOT} as GitHub Pages will publish it. Review mode {state}. Ctrl-C stops.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.')
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
