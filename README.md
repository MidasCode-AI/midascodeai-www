# midascode.ai

Notes for whoever maintains the website. GitHub Pages does not serve this file (`_config.yml` excludes it), but the repository on GitHub is public and shows this file on its front page: write nothing here that you would not publish.

## What the site is

midascode.ai is the website of MidasCode.AI, a systematic trading technology firm. MidasCode.AI designs, builds and runs rules-based algorithms, algorithm-plus-AI hybrids, AI-driven systems and LLM-based agents. Its systems trade its own capital before anyone else's, and it licenses them, builds systems to order and engineers the infrastructure they run on.

The site defines the firm and documents how its systems are tested and run. It reads like a technical document: numbered sections, figures with captions, and versioned, dated pages.

It is hand-written static HTML: one stylesheet, one small script, self-hosted fonts and inline SVG figures. There is no framework and no build step. GitHub Pages publishes the files in this repository as they are, on the domain named in `CNAME`.

## Structure

| Page | File | Theme |
|---|---|---|
| Home | `index.html` | dark |
| Method | `method/index.html` | dark |
| Portfolio | `portfolio/index.html` | dark |
| How we use AI | `ai/index.html` | dark |
| Infrastructure | `infrastructure/index.html` | dark |
| Work with us | `work-with-us/index.html` | dark |
| Legal & disclosures | `legal/index.html` | dark |
| Compounding Bench, a tool | `compounding-bench/index.html` | its own light, system and dark switch |
| Diversification Bench, a tool | `diversification-bench/index.html` | its own light, system and dark switch |
| Not found | `404.html` | dark |

The header links to Systems (`/#systems`), Method, Portfolio, AI, Infrastructure and Work with us. The footer repeats them, adds the two benches, and links to Legal & disclosures from its bottom row.

The Diversification Bench shows its results as tables only, with no charts, bars or axes, and has no optimise button. It makes no network requests and keeps nothing in the browser but the theme choice, as the privacy notice on `/legal/` says. If that ever changes, change the privacy notice first.

Section ids are link targets, so keep them stable:

- `/method/`, `/portfolio/`, `/ai/` and `/infrastructure/` number their main sections `s1`, `s2` and so on. Other pages link to sections by number: /infrastructure/ and /work-with-us/ link to `/portfolio/#s4`, for example;
- `/work-with-us/` has `license`, `build`, `engineer`, `process` and `contact`, among others;
- `/legal/` uses `entity`, `status`, `risk`, `privacy`, `terms`, `channels` and `security`. `security.txt` points at `#security`.

Published files besides the pages:

- `styles.css` is the only stylesheet.
  - Part 1 is the design tokens: the self-hosted fonts, the dark theme (the default, used by every page), the paper theme (`<html data-theme="paper">`, which the benches' light mode shares and no page uses on screen), print (paper on white, for every page) and reduced motion, and the type, spacing, grid and motion scales.
  - Part 2 is the component layer. Component rules use tokens only: never write a hex value below Part 1.
- `script.js` does three things:
  - it rewrites the copyright year;
  - on document pages from 1280 px wide, it marks the contents entry for the section being read, or the first entry while the reader is above that entry's section;
  - on the home page, it lets the hero's line drawing run once, on load, and never again on resize.

  Every page is complete without it. The site has no other JavaScript apart from the two benches' own scripts.
- `assets/fonts/` holds the three fonts and their licences (see Fonts and licences).
- `assets/og/` holds the social cards (see Social cards).
- `favicon.ico`, `favicon.svg` and `apple-touch-icon.png` are the "M." monogram.
- `sitemap.xml`, `robots.txt` and `.well-known/security.txt`.
- `CNAME` holds the custom domain. Keep it.

Not published:

- `_partials/` holds the shared head, header and footer, and `doc-template.html`, the starting point for a new document page.
  - Every page carries verbatim copies of the header and footer; only `aria-current="page"` differs.
  - `scripts/check.sh` compares the copies, so change a partial and every page's copy together.
  - See `_partials/README.md`.
- `_og/` holds the social card template and its render script. See `_og/README.md`.
- `scripts/` holds:
  - `preview.py`, the local preview;
  - `check.sh` and `check.py`, the pre-publish check;
  - `claims.py`, which lists the unconfirmed claims, writes the founder's register, builds the launch-safe edition and applies the founder's answers (see Answering the claims);
  - `answers.py`, which renders the preview's answer page, keeps the founder's answers and exports them for `claims.py apply`;
  - `sitelib.py`, shared by all of them;
  - `review/`, the review overlay and the answer page's script and styles;
  - `htmlvalidate.json`, the HTML validation rules;
  - `private-terms.txt`, which git ignores (see Content rules), and the `.gitignore` that keeps it out.
- `.review/`, which git ignores, so it stays on the founder's machine:
  - `answers.json`, the founder's answers from the answer page;
  - `answers-log.jsonl`, every change to them, oldest first;
  - `apply.json`, the latest export;
  - `decision-sheet.md`, the founder's decision sheet, if there is one.
- `README.md` (this file) and `deploy.sh`.

### What gets published

`_config.yml` decides which files GitHub Pages publishes.

GitHub Pages builds the repository with its default Jekyll. No file has front matter, so Jekyll copies every file exactly as it is. It leaves out:

- every file or folder whose name starts with `_` or `.`, such as `_partials/`, `_og/` and `.git/`;
- the paths under `exclude`: `README.md`, `deploy.sh` and `scripts/`.

The `include` list brings `.well-known/` back, for `security.txt`.

`scripts/sitelib.py` applies the same rules, so the preview serves exactly what will be published and the check checks exactly that. Change the two together: `scripts/check.sh` fails if they differ. Never add front matter or plugins, and keep `theme: null`: without it GitHub Pages applies its default theme and publishes its stylesheet.

## Preview

```sh
python3 scripts/preview.py
```

This serves the site at http://127.0.0.1:8765/ (`--port` picks another port), the way GitHub Pages will:

- an unpublished or missing path gets the 404 page, with status 404;
- `/method` redirects to `/method/`;
- nothing is cached, so a reload shows the files as they are now.

Don't open the files directly in a browser. The pages use root-absolute paths, which need a server.

Review mode is on by default. It is how the founder reads a draft:

- every unconfirmed claim on the page (see Claims) is outlined and numbered. Hovering over it, or reaching it with the keyboard, shows "Claim N · core" or "Claim N · detail", its question, and what the page says if the answer is no ("If not confirmed: …", or "removed");
- a panel counts the page's core and detail claims, and links to the launch-safe view and to the list of all decisions;
- `?review=off` on a URL hides the overlay for that page, and `--no-review` starts the server with it off.

`?claims=safe` on any URL shows the launch-safe edition of the page (see Answering the claims).

Only the preview server adds the overlay, so published files never contain it.

http://127.0.0.1:8765/__review__/answer is the answer page (see Answering the claims). It saves to `.review/answers.json` and shows the notes from `.review/decision-sheet.md` when that exists (`--sheet FILE`). `--answers FILE` picks another answers file, in `.review/` or outside the repository; the preview refuses to start with one anywhere else in the repository, where git would not ignore it. The page takes answers only from this machine and only from its own page, even when `--host` opens the preview to the network: a save from another device, or from another site open in the browser, is refused.

http://127.0.0.1:8765/__review__/drafts/ lists the pages set aside in `.review/drafts/`, and `/__review__/drafts/<folder>/` shows one, under a band that says it is a hidden draft. They are served only to this machine and only as `.html` pages; git ignores the folder, so nothing in it is published.

## Check

```sh
scripts/check.sh                   # before publishing: must end with "Result: PASS"
scripts/check.sh --allow-confirm   # while writing: unconfirmed claims are warnings
scripts/check.sh --quiet           # only the FAIL lines and the summary
```

It checks the files GitHub Pages will publish:

- the publish settings, and that every published file is something the site uses;
- unconfirmed claims, placeholders and leftover template text;
- the brand name, arrow characters, banned words, vendor names and performance figures;
- requests to other sites;
- internal links and fragments;
- page metadata and social cards;
- the header and footer copies;
- the sitemap, `robots.txt` and `security.txt`;
- the copyright line;
- HTML validation and font licences.

It prints PASS, WARN and FAIL lines and exits 1 on any FAIL. Warnings are for a person to read.

What it enforces about claims:

- **With no options, it fails while any `data-confirm` claim remains.** `deploy.sh` runs it that way, so the site is not published while a claim still waits for the founder.
- **With `--allow-confirm`**, for writing and review, each claim is a warning. A claim that breaks the contract still fails: no tier or fallback, a fallback with a tag or a placeholder, a claim inside another claim, or one question with two tiers.
- **Group n) builds the launch-safe edition** (every claim replaced by its fallback) and checks it the way it checks the site: brand, words, links, metadata, header and footer, and HTML validation. It reports only problems the edition adds, at the working tree's line numbers. A lint also fails any fallback that would leave a page broken, such as an empty list, a heading with nothing under it, or a sentence that ends in a colon.

Two exemptions are written into `scripts/check.py`:

- **The benches.** `BENCHES` names the two tool pages, `compounding-bench/index.html` and `diversification-bench/index.html`. Their tables show arithmetic on the visitor's own inputs, so they skip the performance-figure check, and they may carry their own inline style and script. A page with `data-page="bench"` also skips the `color-scheme` and `theme-color` check, because it has its own theme switch. Any other page that is light on screen (`data-theme="paper"` or `"light"`, or `color-scheme` light) gets a WARN, because every page is dark on screen. Every other check applies to them, banned words included.
- **Cited titles.** A source's title is quoted as published, so a word from `CITE_OK_TERMS`, such as "Sharpe" or "returns", passes inside a `<cite>` element within the element with `id="references"`, a page's reference list. No page has one at the moment: pages cite each source inline, by author and year. Anywhere else it fails or warns as usual. Add only words of published titles to that list, never a word such as "guarantee" or "100%".

HTML validation runs only when html-validate is available. Set `HTML_VALIDATE` to its binary (`HTML_VALIDATE=/path/to/html-validate scripts/check.sh`), or put it on `PATH`. It uses `scripts/htmlvalidate.json`. Without it, the check skips validation with a warning, and `deploy.sh` refuses to publish.

The scripts in `scripts/` need Python 3 and nothing else.

## Answering the claims

Every statement of fact about MidasCode.AI that the founder has not confirmed is marked as a claim (see Content rules, Claims). Claims that state the same fact share one question, so each question is one decision: the founder answers it once, and the answer reaches every page that carries it.

1. **Read the draft.** Open http://127.0.0.1:8765/ in review mode. Each claim shows its question and what the page says without it.
2. **Read the launch-safe view.** Add `?claims=safe` to any URL, or use the panel's "Launch-safe view" link. Each page then reads as it would if nothing more were confirmed: every claim shows its fallback, or is gone. Links keep the mode, and "Back to the marked view" leaves it. Use it to see which answers matter.
3. **Read the register.** http://127.0.0.1:8765/__review__/claims lists every decision, core first, with each place it appears, what the page says now and what it says if the answer is no. `python3 scripts/claims.py register --out DIR` writes the same register to `DIR/claims.md` and `DIR/claims.json`, and `DIR/answers-template.json` with one entry per decision.
   - Core decisions are the short list the founder answers: the page's argument or its boundaries depend on them. Keep it short.
   - Detail decisions are optional. Left unanswered, they show their fallback, and the page reads correctly that way.
   - Either kind, left unanswered at launch, takes its fallback.
   - Decision numbers (D1, D2 …) change whenever the pages change. The 8-character key stays the same as long as the question does.
4. **Answer.** Open http://127.0.0.1:8765/__review__/answer, or use "Answer the claims" in the review panel. It lists the core decisions; "Show the optional questions" at the end, or `?all=1`, lists the detail ones too. Each decision is a card: its question, the decision sheet's notes on it if there is a sheet, and each place it appears, with what the page says now, what it says after a no, and a link that shows it on the page.
   - Choose **Yes**, **No** or **Not sure yet**. Every change saves at once to `.review/answers.json`.
   - A yes on a decision with bracketed placeholders, such as `[retention period]`, needs a value for each.
   - If the honest answer is "yes, but …", choose No and write what is true in the note. An answer with a note is held back: the claim is reworded from the note, not applied as a plain yes or no.
   - The bar at the top counts the answers and shows whether they are saved. It also filters the cards (not answered, yes, no, with a note, and core or optional when both are listed), searches them, notes included, and jumps to the next unanswered one.
   - Two tabs can be open. A tab reads the file again when it comes back into view, and when another tab saves an answer, and shows any newer answer on a card it isn't changing. If an answer was changed in another tab after this one loaded, or the file was reset or restored, saving it here is refused rather than overwriting it. The card shows the saved answer and offers to use it, or to replace it with this tab's answer and note. A card whose answer the file lost says so when the tab comes back into view, and "Try saving again" saves every such answer back. The bar names the cards that aren't saved, and "Show it" goes to each in turn.
   - A save the server refuses is still written to `.review/answers-log.jsonl`, so nothing typed is lost. If even the log can't be written, the card says so: copy what you typed before you reload. Whatever is typed on a question that has since been applied or reworded is kept too, under "Answers to questions no longer asked". It never counts as an answer: if the question comes back, its card shows what was typed and asks you to confirm the answer.

   `python3 scripts/answers.py show` lists the answers in the terminal. `python3 scripts/answers.py export` writes the yes and no answers to `.review/apply.json`, in the form `claims.py apply` reads, and lists what it held back: each answer with a note and each yes without its values.

   Without the page, copy `answers-template.json`. Set `"answer"` to `"confirm"` or `"reject"` for each decision you settle, and leave `null` for the rest. A confirmed decision with placeholders takes a value for each in `"values"`.

   **Answers that depend on each other.** Some statements are true only if others are, so settle them together:
   - **What MidasCode.AI can build, and the client boundaries.** The capability decisions are the portfolio and risk layer across a client's systems, each "Can you build …" component, how several licensed systems on one account share its risk, and a set of systems built for a client to one risk budget. Confirm them only if every one of these boundary decisions is confirmed:
     - that client deployments run on servers the client controls;
     - that handover leaves the client with documentation, runbooks and every credential;
     - that MidasCode.AI never trades a client's account on their behalf, licensed systems included;
     - that during a build, a licence installation or support it never holds access that can place, change or cancel orders on a client's account;
     - that after handover it holds no such access;
     - that it gives no investment advice, holds or manages no client money, takes no deposits and makes no offer to manage funds.

     If any of them is rejected, or left unanswered at launch, reject the capability decisions as well.
   - **No allocation on anyone's behalf.** The no-advice decision also carries the sentence "We do not allocate, size or rebalance capital on anyone's behalf" on /portfolio/ and /work-with-us/. Confirm it only if no licence or engagement ships a position size or loss limit chosen for a client's account. Otherwise reject it and have those sentences reworded.
   - **Several licensed systems on one account.** Confirm the decision on how they share the account's risk only if each licensed system can enforce the account-wide limits by itself. If the limits need a risk manager shared between the systems, answer no: that would license a set of systems, against the decision that only individual systems are licensed.
   - **Telling licensees about cuts and halts.** Settled on 10 December 2026: while MidasCode.AI still trades a system it licenses, it tells licensees when it reduces, pauses or retires that system on its own capital (/work-with-us/ §1, "If we retire a system you license"). When it no longer trades a system, it can't see how the system behaves, and the page promises nothing for that case. If licensees ever stop being told, the Conflicts of interest paragraph on /work-with-us/ must say so.
5. **Apply the answers.** From the repository root, where `ANSWERS.json` is the export, `.review/apply.json`, or the filled-in template:

   ```sh
   python3 scripts/claims.py apply ANSWERS.json --dry-run   # print every change, write nothing
   python3 scripts/claims.py apply ANSWERS.json             # make the changes
   ```

   A confirmed claim keeps its words, loses its three attributes and gets its placeholder values. A rejected claim becomes its fallback, or is removed, on every page at once. `apply` checks everything before it writes, and changes nothing if an answer names an unknown decision, lacks a value, or would leave a page broken.
6. **Close the rest for launch.** Once the founder has answered what they mean to, and every held-back answer is settled, `python3 scripts/claims.py apply ANSWERS.json --reject-unanswered` also rejects every decision still open, so those claims take their fallback. It treats a held-back answer as open. `scripts/check.sh` with no options must then end with "Result: PASS".

`python3 scripts/claims.py list` prints every claim in the terminal (`--tier core` for the core ones only), and `python3 scripts/claims.py safe --out DIR` writes the launch-safe edition to a folder, to read or compare.

## Publish

**Nothing is pushed to `main` or published until the founder has approved a local preview of the change.**

1. Work on a branch. Preview it with `scripts/preview.py`, and run `scripts/check.sh --allow-confirm` until it passes.
2. The founder reviews the preview and answers the claims (see Answering the claims), and the answers are applied on the branch until `scripts/check.sh`, with no options, passes. The founder reads, exactly as they will be published, /legal/, /work-with-us/, /portfolio/ (the Scope callout and §4), /infrastructure/ §7, both benches and the footer's risk block, and approves the result. The site publishes no company details: /legal/ names the operator as MidasCode.AI.
3. Squash the approved branch into one commit on `main`: `git merge --squash <branch>`, then `git commit`. No draft, question or placeholder from the branch then reaches public history. Never push the working branch.
4. Run `./deploy.sh` from `main`.

`deploy.sh` stops at the first problem:

1. it refuses unless the current branch is `main` and the working tree is clean, with no changes and no untracked files;
2. it stops unless html-validate is available (`HTML_VALIDATE`, or on `PATH`), then runs `scripts/check.sh` and stops if it fails;
3. it fetches `origin`, and stops unless `main` already contains everything on `origin/main`;
4. it lists the commits it would push, and stops if any of them has a `data-confirm` claim in a page or a name from `scripts/private-terms.txt` in any file, because a push publishes every commit, not only the last;
5. if the commits change /legal/, /work-with-us/, /portfolio/, /infrastructure/, a bench or `_partials/footer.html`, it stops unless you type `yes` to confirm that the founder has read them exactly as they will be published (`scripts/check.sh` cannot tell a page that was read from one whose claims were answered without reading it);
6. it pushes `main` to `origin` only after you type `yes` at the terminal.

It never adds, commits, merges or force-pushes. GitHub Pages then rebuilds the site from `main`. Check the live site once the build has finished.

**Statements about practice can go out of date.** Before each deploy, and at least every six months, the founder re-reads every published statement about MidasCode.AI's own practice: its own capital, its live systems and the controls in force. One that no longer holds is changed or removed before the next deploy, and the change is dated: a new row in the page's Document history, or on the home page the fact sheet's stamp.

## Content rules

The site earns trust through precision, depth and honesty, never through claims. In brief:

- **No performance, in any form.**
  - No returns, P&L, drawdowns, win rates, balances or equity curves, not even illustrative ones.
  - No bars, candles, sparklines, tickers, rising lines, axes with values or red/green pairs, in copy, figures or social cards.
  - Live track records are shared privately after someone gets in touch. The site says so and never shows them.
- **MidasCode.AI, in full, every time.** The one exception is the wordmark markup, `<span class="logo-text">MidasCode</span><span class="logo-ai">.AI</span>`, whose ".AI" is gold.
- **Algorithms and AI are peers.**
  - They get equal weight in words, layout and figures.
  - No caveat is aimed at AI alone.
  - Rules-based comes first in lists and figures, and is never framed as legacy.
- **Define, don't sell.**
  - Describe how things work instead of using adjectives, and name failure modes and limits openly.
  - Write plain British English for `lang="en-GB"`: behaviour, analyse, licence as a noun and license as a verb.
  - In site copy, use sentence case, typographic quotes and apostrophes (’ “ ”), and en dashes for ranges. No exclamation marks, no italics.
  - Always say whose capital it is: "our own capital".
  - The verbs for working with MidasCode.AI are license, build, engineer and talk. Call the second route "have a system built for you", never "commission a system": readers take "commission" for a share of profit. ("Commissions" as a trading cost, on Method, is fine.) MidasCode.AI is a technology firm, never a fund.
  - `scripts/check.py` keeps the banned words and fails on them. "Profit" may appear only in the phrase "share of any profit", which says how a licence can be paid on `/work-with-us/`. Names that must never appear but must not be committed either go in `scripts/private-terms.txt`, one per line. Git ignores that file, so keep it on the machine you publish from: `scripts/check.sh` and `deploy.sh` fail without it.
- **No third-party requests.**
  - Fonts, scripts, styles and images are all served from midascode.ai: no CDNs, analytics, trackers or embeds.
  - If that ever changes, change the privacy notice on `/legal/` first.
  - Never name the products, vendors or brokers MidasCode.AI uses. Say "our research platform", "the trading platform" or "hosted servers".
- **No invented claims.** Never add people, clients, testimonials, logos, press, awards, certifications, licences, regulators, numbers or dates that the founder has not confirmed. Never add placeholder text.
- **Gold is rationed.** It marks only:
  - the ".AI";
  - one filled primary button per view;
  - the own-capital notch, in figures and on the method page's mini-ruler;
  - the current contents entry and the value "Our own" in method notes;
  - the focus ring and text selection;
  - the favicon's full stop.

  Nothing else is gold, and gold never covers more than 4.5% of a screen.
- **Arrows** are the inline SVG icon in the markup, never the arrow characters U+2192 or U+2197. Those fall outside the fonts' character range, so a browser would draw them in a fallback font.
- **The copyright year** appears only as the fallback inside `<span id="copyright-year">`, which `script.js` rewrites.

### Claims: data-confirm, data-tier, data-fallback

Every statement of fact about how MidasCode.AI works that the founder has not confirmed is a claim: one element carrying three attributes. The full contract (claim markup v2) is at the top of `scripts/claims.py`.

- `data-confirm="<question>"`: one short question the founder can settle with yes, no or a short fact. The same fact carries the same question, word for word, on every page: the question is the decision key.
- `data-tier="core"` or `"detail"`: core when the page's argument or credibility needs the answer before launch, detail when the page reads fine with the fallback. One question has one tier.
- `data-fallback="<plain text>"`: what the page says if the founder says no or never answers. No tags and no placeholders; `""` removes the element.

The attributes go on the smallest element that holds the claim. A `<span>` around the clause becomes its fallback text, so put joining words and punctuation inside it. A `<p>`, `<li>`, `<dd>`, `<td>`, `<th>`, `<figcaption>` or `<caption>` keeps its tag and takes the fallback as its content. Any other element, such as a table row, can only be removed (`data-fallback=""`). Claims never nest.

A fact only the founder can supply, such as a name, number, date or period, stays a bracketed placeholder inside the claim. Never guess it:

```html
<span data-confirm="Registered company name?" data-tier="core" data-fallback="MidasCode.AI">[Registered company name]</span>
```

Copy without `data-confirm` counts as confirmed. So mark every new statement of fact until the founder confirms it, and keep marked copy finished, so that it can ship as written.

- `python3 scripts/claims.py list` lists every claim; `register --out DIR` writes the decisions for the founder; `apply ANSWERS.json` applies the answers on every page at once (a confirmed claim loses its attributes, a rejected one becomes its fallback); `safe --out DIR` builds the launch-safe edition. See `python3 scripts/claims.py --help`.
- `?claims=safe` on any preview URL shows the launch-safe edition.
- `scripts/check.sh --allow-confirm` reports each claim as WARN but FAILs one that breaks the contract; `scripts/check.sh` with no options FAILs every claim.

Some text cannot carry a mark: in a page's head, the `<title>`, the meta description, the `og:` and `twitter:` tags and the JSON-LD block; and the words on a social card, which is an image. A claim on a head tag could only be removed, and search results and link previews show this text as it stands, with no fallback. So it holds only words the founder has confirmed, or words that state no fact. A description that copies a page's lede leaves out any part of the lede that is marked as a claim.

### Three kinds of statement

Pages keep three kinds of statement apart, so that no reader takes a description of method for a description of MidasCode.AI's own trading:

- **Method**: how markets and methods work. It cites its source by author and year and describes no system or book of ours.
- **What we can build**: what MidasCode.AI can build for clients, with every number set by the client, such as `/portfolio/` §4.
- **Our own practice**: what MidasCode.AI does on its own capital or with its own software. A new statement of this kind needs the founder's confirmation (see Answering the claims).

`/portfolio/` is the short version of the earlier method page: how systems that trade together are constructed (§1), managed within limits (§2) and monitored (§3), mostly as method, then what we can build (§4) and where it can fail (§5). Its §3 describes Midas Ledger, the analytics software MidasCode.AI built for its own trading: what it measures and shows, never a result, figure or screen from it. Each statement there follows the app's own documentation; check a change against it.

The earlier method version of `/portfolio/` (risk budgets, shared drivers, stress tests, limits and decision rights, about 3,700 words) was set aside on 13 November 2026 and is never published. It is kept in `.review/drafts/portfolio-method-2026-11-13/`, with the longer first draft in `.review/drafts/portfolio-full-2026-11-13/`. A page about Midas Ledger alone replaced it for a day and is kept in `.review/drafts/portfolio-ledger-2026-11-14/`. Git ignores all three.

## Dates and versions

The home page's fact sheet has a stamp: `<p class="label" id="facts-stamp">As of December 2026</p>`. Update the month when any fact in the table changes.

On each document page, the kicker above the title (`p.doc__kicker`) carries the page name, a version on versioned documents, and the date, for example `Method · v1.0 · As of December 2026`. The legal page carries an effective date instead. Each document page ends with a Document history table, newest first.

At first publication, set every kicker's "As of", the home fact-sheet stamp and the date in each Document history's "First publication" row to the month the site goes live, and set each page's `<lastmod>` in `sitemap.xml` to the publication date.

When a document's substance changes (a gate, a test, a control, a limit or a commitment):

1. raise its version if it has one (v1.0 to v1.1, say), and set the kicker's "As of" to the current month;
2. add a row at the top of its Document history table: version, date, and one sentence on what changed;
3. set that page's `<lastmod>` in `sitemap.xml` to the date of the change (YYYY-MM-DD).

A correction that leaves the meaning unchanged, such as a typo or a broken link, needs no new version.

A new page goes into `sitemap.xml`. `scripts/check.sh` fails while an indexable page is missing from it.

Once a year, move `Expires` in `.well-known/security.txt` forward before it passes. Keep it less than a year ahead, as RFC 9116 asks. `scripts/check.sh` warns 60 days before the date and fails once it has passed. The copyright year updates itself.

## Social cards

The link-preview images (`og:image`) are 1200×630 PNGs in `assets/og/`, rendered from one template, `_og/card.html`:

```sh
python3 _og/render.py           # render and check every card (needs Google Chrome)
python3 _og/render.py --check   # check the PNGs without rendering
```

Re-render after changing a card's words, or the tokens, figure classes or fonts in `styles.css`. Then look at every card before committing it.

`_og/README.md` lists the cards, the pages that use them and their alt text, and explains how to add a card. Every page has its own card except `/legal/` and the 404 page, which use the home card: `/portfolio/` uses `og-portfolio.png`, and the Diversification Bench `og-diversification.png`. `python3 _og/render.py portfolio diversification` renders only the cards it names.

## Fonts and licences

| Font | File in `assets/fonts/` | Used for |
|---|---|---|
| Source Serif 4 Display (static: optical size 60, weight 500) | `source-serif-4-display-500.woff2` | the home and 404 headings, document titles, section headings |
| Inter (variable, weights 400–600) | `inter-var-latin.woff2` | running text, smaller headings, navigation, buttons, tables |
| JetBrains Mono (variable, weights 400–500) | `jetbrains-mono-var-latin.woff2` | labels, § numbers, gate IDs, code |

All three are latin subsets from Google Fonts, served from `assets/fonts/`, so the site makes no requests to Google. They are licensed under the SIL Open Font License 1.1, which allows bundling them with the site.

The licence texts sit beside the fonts and are published with them: `OFL-SourceSerif4.txt`, `OFL-Inter.txt` and `OFL-JetBrainsMono.txt`. Keep each one beside its font. If you replace a font file, replace its licence text with the one from the same source. `scripts/check.sh` warns when a font has no licence beside it.

## Keep out of this repository

Keep track records, statements, strategy and settings files, client material, credentials and anything else private out of this repository. Treat everything committed here as public.
