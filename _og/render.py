#!/usr/bin/env python3
"""Render the social cards in /assets/og/ from /_og/card.html, and check them.

    python3 _og/render.py [name ...] [--out DIR] [--base URL] [--chrome PATH]
    python3 _og/render.py --check

Every block in card.html with a data-card="<name>" attribute is one card, saved as
/assets/og/og-<name>.png. With no names, every card is rendered.

How it works: it serves the repository on a free local port (a plain server, because
/_og/ is never published and scripts/preview.py serves only what GitHub Pages publishes),
opens /_og/card.html?card=<name> in headless Chrome at 1200x630 and takes a screenshot.
Each new PNG must be exactly 1200x630, under 300 KB, and at most 4.5% gold-like pixels
(the site's release limit for gold). A card that fails keeps its old PNG.

  --out DIR     write the PNGs to DIR instead of /assets/og/ (to compare before replacing)
  --base URL    use a server that is already running and serves the repository root,
                /_og/ included (for example python3 -m http.server), instead of starting one
  --chrome PATH the Chrome binary (default: $CHROME, else the standard macOS location)
  --check       render nothing; check the PNGs already there (in /assets/og/, or --out)

Python 3 standard library and Google Chrome only. Exits 1 if any card fails.
"""

from __future__ import annotations

import argparse
import functools
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import zlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TEMPLATE = REPO / '_og' / 'card.html'
OUT = REPO / 'assets' / 'og'
MAC_CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
SIZE = (1200, 630)
MAX_BYTES = 300_000
MAX_GOLD = 4.5  # percent


def card_names():
    found = re.findall(r'data-card="([a-z0-9-]+)"', TEMPLATE.read_text(encoding='utf-8'))
    names = list(dict.fromkeys(found))
    if len(names) != len(found):
        sys.exit(f'Two blocks in {TEMPLATE} share a data-card name: {", ".join(found)}')
    if not names:
        sys.exit(f'No data-card blocks found in {TEMPLATE}')
    return names


# ---------------------------------------------------------------------------
# PNG reading and the gold-share measure
# ---------------------------------------------------------------------------

def read_png(path):
    """(width, height, bytes per pixel, unfiltered pixel rows) of an 8-bit RGB or RGBA PNG."""
    data = Path(path).read_bytes()
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('not a PNG file')
    pos, idat = 8, []
    width = height = bpp = 0
    while pos + 8 <= len(data):
        length, kind = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b'IHDR':
            width, height, depth, colour, _, _, interlace = struct.unpack('>IIBBBBB', body)
            bpp = {2: 3, 6: 4}.get(colour, 0)
            if depth != 8 or not bpp or interlace:
                raise ValueError(f'unsupported PNG (bit depth {depth}, colour type {colour}, interlace {interlace})')
        elif kind == b'IDAT':
            idat.append(body)
        elif kind == b'IEND':
            break
        pos += 12 + length
    raw = zlib.decompress(b''.join(idat))
    stride = width * bpp
    rows, prev = [], bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if kind == 1:  # Sub
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif kind == 2:  # Up
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif kind == 3:  # Average
            for x in range(stride):
                left = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((left + prev[x]) >> 1)) & 255
        elif kind == 4:  # Paeth
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line)
        prev = line
    return width, height, bpp, rows


def gold_share(width, height, bpp, rows):
    """Percent of gold-like pixels: the same test as the spec's goldshare.py and the QA runner."""
    gold = 0
    for line in rows:
        for i in range(0, width * bpp, bpp):
            r, g, b = line[i], line[i + 1], line[i + 2]
            if r - b > 55 and r >= g >= b and r > 110 and g - b > 25:
                gold += 1
    return 100 * gold / (width * height)


def check_png(path):
    """A list of problems with one card PNG (empty when it passes), and a summary line."""
    problems = []
    try:
        width, height, bpp, rows = read_png(path)
    except (OSError, ValueError, IndexError, zlib.error) as exc:
        return [f'unreadable: {exc}'], 'unreadable'
    nbytes = Path(path).stat().st_size
    gold = gold_share(width, height, bpp, rows)
    if (width, height) != SIZE:
        problems.append(f'{width}x{height}, not {SIZE[0]}x{SIZE[1]}')
    if nbytes >= MAX_BYTES:
        problems.append(f'{nbytes // 1000} KB; keep it under {MAX_BYTES // 1000} KB')
    if gold > MAX_GOLD:
        problems.append(f'gold share {gold:.2f}% is over {MAX_GOLD}%')
    return problems, f'{width}x{height}  {nbytes / 1000:5.1f} KB  gold {gold:.2f}%'


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


def start_server():
    handler = functools.partial(QuietHandler, directory=str(REPO))
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://127.0.0.1:{server.server_address[1]}'


def render(chrome, url, target):
    with tempfile.TemporaryDirectory(prefix='og-chrome-') as profile:
        cmd = [chrome, '--headless=new', '--disable-gpu', '--hide-scrollbars',
               '--force-device-scale-factor=1', '--no-first-run', '--no-default-browser-check',
               f'--user-data-dir={profile}', f'--window-size={SIZE[0]},{SIZE[1]}',
               '--virtual-time-budget=6000', f'--screenshot={target}', url]
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if not Path(target).exists():
        raise RuntimeError(f'Chrome saved no screenshot (exit {run.returncode}): {run.stderr.strip()[-300:]}')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Render and check the social cards in /assets/og/.')
    parser.add_argument('names', nargs='*', help='cards to render (default: every data-card in card.html)')
    parser.add_argument('--out', type=Path, default=OUT, help='folder for the PNGs (default: assets/og)')
    parser.add_argument('--base', help='an already-running server for the repository root, /_og/ included')
    parser.add_argument('--chrome', default=os.environ.get('CHROME') or MAC_CHROME, help='Chrome binary')
    parser.add_argument('--check', action='store_true', help='only check the PNGs already in --out')
    args = parser.parse_args(argv)

    known = card_names()
    unknown = [n for n in args.names if n not in known]
    if unknown:
        sys.exit(f'Unknown card(s): {", ".join(unknown)}. card.html has: {", ".join(known)}')
    names = args.names or known
    out = args.out.resolve()
    failed = 0

    if args.check:
        for name in names:
            path = out / f'og-{name}.png'
            problems, summary = check_png(path) if path.exists() else (['missing'], 'missing')
            failed += bool(problems)
            print(f'{"FAIL" if problems else "OK  "}  {"og-" + name + ".png":24}{summary}')
            for p in problems:
                print(f'      - {p}')
        return 1 if failed else 0

    chrome = args.chrome if os.path.isfile(args.chrome) else shutil.which(args.chrome)
    if not chrome:
        sys.exit(f'Chrome not found at "{args.chrome}". Pass --chrome or set CHROME.')
    out.mkdir(parents=True, exist_ok=True)
    server = None
    if args.base:
        base = args.base.rstrip('/')
    else:
        server, base = start_server()
    print(f'Rendering {len(names)} card(s) from {base}/_og/card.html into {out}')
    try:
        with tempfile.TemporaryDirectory(prefix='og-render-') as scratch:
            for name in names:
                fresh = Path(scratch) / f'og-{name}.png'
                try:
                    render(chrome, f'{base}/_og/card.html?card={name}', fresh)
                    problems, summary = check_png(fresh)
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    problems, summary = [str(exc)], 'not rendered'
                if not problems:
                    shutil.move(str(fresh), str(out / f'og-{name}.png'))
                failed += bool(problems)
                print(f'{"FAIL" if problems else "OK  "}  {"og-" + name + ".png":24}{summary}'
                      + ('  (old file kept)' if problems else ''))
                for p in problems:
                    print(f'      - {p}')
    finally:
        if server:
            server.shutdown()
            server.server_close()
    print('Look at every card before you commit it.' if not failed else f'{failed} card(s) failed.')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
