# Buffett Stock Ratings

Rates S&P 500 constituents and non-US large caps against 15 value-investing
criteria and ranks them into a sortable list. Runs as a native Mac app.

![Python](https://img.shields.io/badge/Python-3.12-blue.svg)
![Streamlit](https://img.shields.io/badge/Streamlit-1.28+-red.svg)
![Ratings](https://img.shields.io/badge/ratings-A%2B%20to%20F-D4AF37)

> Stripped-down derivative of
> [ssaurabh760/buffet_chatbot](https://github.com/ssaurabh760/buffet_chatbot) —
> a Buffett analysis app with a Groq chatbot and a custom transformer trained on
> Buffett Q&A pairs, credited to Saurabh, MSIS at Northeastern. The chatbots, the
> trained model and the hardcoded sample data are gone; the ratio engine and
> per-company dashboard are kept, and the ranked list is now the main view.

## What it does

Every company is pulled from Yahoo Finance and scored on 15 criteria drawn from
Warren Buffett's writing on durable competitive advantage:

| Income statement | Balance sheet | Cash flow |
|---|---|---|
| Gross margin ≥ 40% | Debt/equity ≤ 0.8 | CapEx ≤ 50% of net income |
| SG&A ≤ 30% of gross profit | Cash/debt ≥ 1.0 | |
| R&D ≤ 30% of gross profit | Retained earnings growing | |
| Depreciation ≤ 10% of gross profit | Preferred stock ≤ 5% of equity | |
| Interest ≤ 15% of operating income | Has buybacks | |
| Effective tax rate ≥ 15% | ROE ≥ 15% | |
| Net margin ≥ 20% | | |
| EPS growing | | |

The share of criteria passed becomes the rating: **A+** (90%+) down to **F** (<50%).

## Views

- **Ratings** — the ranked list. Choose what to rate in two steps (watchlist,
  popular lists, a single GICS sector, the whole S&P 500, or your own tickers),
  then slice the results with one-click views:

  | View | Shows |
  |---|---|
  | 🏆 Everything | the full ranked list |
  | 💎 A+ only | 90%+ — the perfect and near-perfect |
  | 🥇 A and up | 80%+ |
  | 📈 Top 25 | the head of the list |
  | 🏅 Best per sector | the strongest company in each GICS sector |
  | ⭐ My watchlist | just your saved tickers |
  | 🌊 The naked swimmers | everything under 50%, worst first |

  Medals on the podium, a rating bar per row, the whole list on screen at once,
  and CSV export. Extra filters (minimum rating, sector, country, and
  "scoreable on all 15") live in an expander.

- **Watchlist** — a card per starred company at the top of the Ratings tab,
  showing its grade, rating and price at a glance, with anything unrated
  greyed out and a one-click button to fix that. Star companies from the
  sidebar, the ratings table, or a company's detail page; they persist in
  `watchlist.json` between launches. Tick "Open here by default" to have the
  app start on your own list instead of the S&P 500. "Star all shown" saves a
  whole view at once.
- **Company Detail** — every criterion a single company passes and fails, with
  gauges, the reasoning behind each threshold, and its financial statements.

Throughout, the app quotes the man himself — a rotating line under the header,
a wall of them on the landing page, and one matched to each company's grade.
All 24 are genuine and attributed; an F earns *"Only when the tide goes out do
you discover who's been swimming naked."*

## Running it

Double-click **Buffett Stock Ratings** in Applications. The bundle is
self-contained — it carries its own Python and dependencies and does not
depend on this folder.

For development, run it in a browser instead:

```bash
./run_local.sh
```

First run creates the virtualenv and installs dependencies.

To rebuild and reinstall the Mac app:

```bash
.venv/bin/python -m PyInstaller StockRatings.spec --noconfirm
codesign --force --deep --sign - "dist/Buffett Stock Ratings.app"
cp -R "dist/Buffett Stock Ratings.app" /Applications/
```

Takes about 6 minutes and produces a ~300MB bundle.

## Speed and caching

A full 503-company scan takes roughly 90 seconds. Getting there needed two
things: quotes are fetched in one batched download rather than per company
(`fast_info` costs 0.6s each, more than all three financial statements
combined), and market cap is derived from shares outstanding on the balance
sheet already in hand.

Results are written to `.ratings_cache.json` under
`~/Library/Application Support/Buffett Stock Ratings/` and reused for a week,
since annual statements only change quarterly. Failed fetches are deliberately
**not** cached, so a moment of rate-limiting never becomes permanent.
"Refresh data" discards the cache.

## Notes

- Yahoo Finance rate-limits aggressive scanning. If companies start failing,
  wait a minute and refresh; cached ratings are kept.
- **Banks and insurers are structurally penalised.** Their income statements
  have no gross profit, SG&A, R&D, depreciation or capex line, so 6 of the 15
  criteria are unmeasurable and count as fails. JPM and BAC can only ever be
  scored on 9 of 15, Progressive on 11 — meaning a bank cannot exceed a 60%
  rating however good it is. The **Scoreable** column shows how many criteria
  each company's statements actually support; read any low rating next to it.
- This is a screen, not investment advice.

## Layout

```
app.py             Streamlit app — ratings list and company detail
universes.py       Generated from the published S&P 500 constituent list
launcher.py        Entry point for the packaged .app (server + native window)
StockRatings.spec  PyInstaller recipe for the self-contained bundle
assets/            App icon and the script that draws it
desktop.py         Dev-mode window wrapper, uses the local venv
run_local.sh       Runs it in a browser instead
```

Symbols use Yahoo's dash convention (`BRK-B`, not `BRK.B`).
