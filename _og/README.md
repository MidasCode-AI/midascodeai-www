# Social cards

The images that link previews show for each page (`og:image`) are 1200×630 PNGs in `/assets/og/`, rendered from the one template in this folder. The folder itself is never published, because GitHub Pages' Jekyll build skips folders whose names start with an underscore; only the PNGs ship, committed like any other file.

- `card.html`: the template. Each `data-card` block is one card; `/_og/card.html?card=<name>` shows it. It links `/styles.css`, so the cards use the site's own tokens, fonts and figure classes. Its own `<style>` adds the card geometry and three classes for the infrastructure lane (`.tm-i`, `.ln-i`, `.nd-i`), because `/styles.css` has the `--lane-infra` token but no page figure draws that lane.
- `render.py`: renders the cards and checks them.

## The cards

Every card is dark, whatever the page's theme, so the brand reads the same in every feed. Below the title, most cards carry the same figure band: Fig. 1, the gate trace, at card scale, with its lanes unlabelled. The portfolio, home and ai cards each carry a band of their own, drawn the same way: lanes, ticks, mono labels and lane colours, at the same place and scale.

The portfolio card carries one lane, ONE BOOK, in the infrastructure colour, under the bracket SYSTEMS THAT TRADE TOGETHER, through CONSTRUCT · SIZED BY RISK, MANAGE · WITHIN LIMITS and MONITOR · AGAINST BACKTESTS: the three parts of `/portfolio/`. Under its title, the gate trace’s gold label OWN-CAPITAL LIVE TRADING would say that a set of systems trades our own capital. That is not a confirmed fact, and a PNG cannot carry a claim. So the band states only what the page sets out, and nothing about whose capital or which systems: no RULES or AI lane, no gate, no gold, no own-capital or live-trading label, no order check or rejection. It replaced the Midas Ledger lane on 14 November 2026, when the page became the short version of its earlier method version; that lane had replaced One book, the method version's risk-layer figure, the day before.

The home and ai cards cannot carry the gate trace, and the gate trace on the other cards has no RULES or AI lane labels. Under "Some are rules. Some are AI." or "How we use AI", or with its lanes labelled, the trace would say which kinds of system trade our own capital, and a PNG cannot carry a claim. So each of the two carries a band that states only facts the founder has confirmed:

- The home card (`data-fig="lines"`, `id="fig-lines"`) shows the product lines through in-house work: three lanes, RULES, AI and INFRASTRUCTURE, through DESIGN, BUILD, DEPLOY and MONITOR, under one bracket, IN-HOUSE. It states two confirmed facts: design, build, deployment and monitoring are done in-house, and the product lines include rules-based and AI-native systems and infrastructure. Every lane is solid and every node filled: a dashed run, or nodes that change from hollow to filled, would echo the gate trace's step into own-capital live trading. No gate, no gold, no own-capital or live-trading label.
- The ai card (`data-fig="agents"`, `id="fig-agents"`) shows one lane, LLM AGENTS, through ANALYSE, DECIDE and MANAGE TRADES under the bracket UNDER DEFINED RISK LIMITS, with DESIGNED, BUILT, DEPLOYED AND MONITORED IN-HOUSE beneath. It states the founder's own description of the AI-native line, LLM agents that "analyse, decide and manage trades under defined risk limits", and the in-house fact. It has one lane because those words describe the agents only, and both brackets start where the lane starts, so the whole lane sits under the limits. It leaves out everything `/ai/` marks as a claim: gates, own capital, live trading, "fixed code", "separate code", "outside the model", order checks and rejections.

| Card | File | Kicker | Title (one line per row) | Used by | `og:image:alt` |
|---|---|---|---|---|---|
| `home` | `og-home.png` | none | We build trading systems. / Some are rules. Some are AI. | `/`, `/legal/`, `/404.html` | MidasCode.AI. We build trading systems. Some are rules. Some are AI. |
| `method` | `og-method.png` | Method | How a system / earns our own capital | `/method/` | MidasCode.AI. Method: How a system earns our own capital. |
| `portfolio` | `og-portfolio.png` | Portfolio | How systems trade / as one book | `/portfolio/` | MidasCode.AI. Portfolio: How systems trade as one book. |
| `ai` | `og-ai.png` | AI | How we use AI | `/ai/` | MidasCode.AI. AI: How we use AI. |
| `infrastructure` | `og-infrastructure.png` | Infrastructure | The stack our / systems run on | `/infrastructure/` | MidasCode.AI. Infrastructure: The stack our systems run on. |
| `work-with-us` | `og-work-with-us.png` | Work with us | Three ways to / work with us | `/work-with-us/` | MidasCode.AI. Work with us: Three ways to work with us. |
| `bench` | `og-bench.png` | Tools | Compounding Bench | `/compounding-bench/` | MidasCode.AI. Tools: Compounding Bench. |
| `diversification` | `og-diversification.png` | Tools | Diversification Bench | `/diversification-bench/` | MidasCode.AI. Tools: Diversification Bench. |

## Re-rendering

You need Python 3 and Google Chrome, in its standard macOS location or wherever `CHROME` points.

```sh
python3 _og/render.py                # every card
python3 _og/render.py method bench   # only these cards
python3 _og/render.py --check        # check the PNGs in /assets/og/ without rendering
```

`render.py` serves the repository on a free local port, because `scripts/preview.py` serves only what GitHub Pages publishes and so never serves this folder. It opens `/_og/card.html?card=<name>` in headless Chrome at 1200×630 and saves `/assets/og/og-<name>.png`. Each new PNG must be exactly 1200×630, under 300 KB, and at most 4.5% gold-like pixels, the site's release limit (the cards with the gate trace measure 0.25%; the portfolio, home and ai cards 0.05%, because they have no notch). A card that fails keeps its old file.

- `--out DIR` writes the PNGs somewhere else, to compare them before replacing the committed ones.
- `--base URL` uses a server you already run from the repository root instead, such as `python3 -m http.server 8000 --bind 127.0.0.1`. The same server lets you open a card in a browser: `http://127.0.0.1:8000/_og/card.html?card=method`.

Then look at every card before committing it. Check that:

- gold appears only on the ".AI", the notch (its triangle and line) and the label OWN-CAPITAL LIVE TRADING, and on the portfolio, home and ai cards only on the ".AI";
- each card shows its own band: the one-book lane on `portfolio`, the product lines on `home`, the LLM agent lane on `ai`, the gate trace on every other card;
- the title clears the figure band;
- nothing is clipped.

Re-render after changing a card's words, and after changing anything in `/styles.css` that the cards use: colour tokens, the fonts, or the figure classes (`.fig .tm`, `.ln`, `.nd` and the rest).

## Changing or adding a card

1. Edit the card's block in `card.html`, or copy a block for a new one. `data-card="<name>"` makes the file `og-<name>.png`, and every block except `home` keeps the `hidden` attribute, as does every band except home's (`fig-lines`), so the page shows the home card whole without JavaScript.
2. Keep to the layout:
   - the kicker is optional, typed in sentence case (CSS sets the capitals);
   - the title is one `<span>` per line: at most three lines without a kicker and two with one, each line at most about 40 characters.
3. Write it like the rest of the site: sentence case, British English, MidasCode.AI in full. A PNG cannot carry a `data-confirm` mark, so a card holds only words the founder has confirmed or that state no fact.
4. Leave the figure bands as they are. A block shows the gate trace (`id="fig-gates"`) unless it names another band in `data-fig`: `data-fig="book"` on portfolio shows the one-book lane (`id="fig-book"`), `data-fig="lines"` on home shows the product lines (`id="fig-lines"`), and `data-fig="agents"` on ai shows the LLM agent lane (`id="fig-agents"`); `data-fig="none"` shows no band. Add a band, or show none, only when a card's words would turn the gate trace into a claim, as on `portfolio`, `home` and `ai`. Every band shows process only, never a value, an axis, a curve or a result:
   - rules lane first, every lane drawn the same, exits mirrored, and no lane labels on the gate trace (the ai band has one lane, because the words it shows describe LLM agents only);
   - any band other than the gate trace states only confirmed facts, or none, and never puts an AI lane through anything labelled own capital or live trading;
   - gold only on the gate trace's notch, and none in any other band;
   - no performance in any form, illustrative or not: no balances, money figures or curves, on the benches' cards too.
5. Render it, look at it, then point the pages at it in their heads:
   - `og:image`: `https://midascode.ai/assets/og/og-<name>.png`;
   - `og:image:width`: `1200`, and `og:image:height`: `630`;
   - `og:image:alt`: starts "MidasCode.AI." and repeats the card's words, as in the table above.

   `scripts/check.sh` fails if a page's card is missing, the wrong size, or 300 KB or more.

Services that show link previews cache the image, sometimes for days. A card saved under a new file name is fetched afresh the next time a service reads the page; a changed card under the same name may show its old version for a while.
