# NHL Playoff Analytics

A full data pipeline that scrapes 26 years of NHL playoff data, stores it in a SQLite database, scores every player-season with a custom **Composite Value Score (CVS)**, exports polished Excel workbooks, and serves an interactive Streamlit dashboard.

**Data coverage:** 2000 – 2026 playoffs &nbsp;|&nbsp; **~8,200 player-seasons** &nbsp;|&nbsp; **~1,400 games**

---

## What it does

```
Hockey-Reference.com
        │
        ▼
  scrapers/          ← pulls player stats, draft data, bracket & game log
        │
        ▼
  build_database.py  ← loads everything into SQLite (8 tables, 5 views)
        │
        ▼
  run_scorer.py      ← computes CVS for every player-season
        │
        ├──▶  exports/build_xlsx.py   →  players.xlsx + teams.xlsx
        │
        └──▶  dashboard/app.py        →  Streamlit web dashboard
```

---

## Features

- **Scrapers** — rate-limited, resumable scrapers for player stats, draft classes, playoff brackets, and game logs
- **SQLite database** — normalized schema with foreign keys, indexes, and pre-built views
- **CVS scorer** — multiplicative value model that rewards per-game production, low-scoring eras, deep playoff runs, and overlooked draft positions
- **Excel exports** — two workbooks with conditional formatting (5 sheets for players, 3 for teams)
- **Streamlit dashboard** — four interactive pages with Plotly charts and sidebar filters
- **Daily automation** — Windows Task Scheduler job that re-scrapes and rebuilds everything each morning during playoff season

---

## Project structure

```
nhl-playoff-db/
├── config.py                  # all paths, URLs, and constants
├── build_database.py          # loads CSVs into SQLite
├── run_scraper.py             # scrape player stats (all years)
├── run_draft_scraper.py       # scrape draft classes
├── run_bracket_scraper.py     # scrape brackets and game logs
├── run_scorer.py              # compute and display CVS rankings
├── daily_update.py            # incremental daily update (called by scheduler)
├── patch_years.py             # re-scrape specific years
│
├── scrapers/
│   ├── hockey_reference.py    # player stats scraper
│   ├── draft.py               # draft class scraper
│   └── bracket.py             # bracket + game log scraper
│
├── database/
│   ├── schema.sql             # full table/view definitions
│   └── db.py                  # all DB operations
│
├── scorer/
│   └── value_scorer.py        # CVS engine (PPS, ERA, RDB, DSS)
│
├── exports/
│   └── build_xlsx.py          # builds players.xlsx and teams.xlsx
│
├── dashboard/
│   └── app.py                 # Streamlit dashboard (4 pages)
│
├── scheduler/
│   ├── setup_task.py          # registers Windows Task Scheduler job
│   └── run_daily.bat          # bat file called by the scheduler
│
└── utils/
    └── helpers.py             # HTTP session with rate limiting + retry
```

---

## Setup

```bash
# 1. Clone the repo
git clone https://github.com/lagrenier4451/nhl-playoff-db.git
cd nhl-playoff-db

# 2. Create and activate a virtual environment
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux

# 3. Install dependencies
pip install -r requirements.txt
```

---

## Usage

Run these steps in order the first time. After that, `daily_update.py` handles incremental updates automatically.

### 1 — Scrape the data
```bash
python run_scraper.py --all          # player stats (2000-2026, ~25 min)
python run_draft_scraper.py          # draft classes
python run_bracket_scraper.py        # brackets + game logs
```
Each scraper is resumable — if it stops, re-run and it skips years that already have CSV files.

### 2 — Build the database
```bash
python build_database.py
```
Creates `database/nhl_playoffs.db` with all tables and views populated.

### 3 — Compute value scores
```bash
python run_scorer.py                 # score all seasons, print top results
python run_scorer.py --year 2024     # single season rankings
python run_scorer.py --player "Connor McDavid"  # one player's history
```

### 4 — Export to Excel
```bash
python exports/build_xlsx.py
```
Produces `exports/players.xlsx` (Skaters, Goalies, Career Totals, CVS Rankings, Career Value) and `exports/teams.xlsx` (Team Records, Series, Game Log).

### 5 — Launch the dashboard
```bash
streamlit run dashboard/app.py --server.port 8550
```
Open **http://localhost:8550** in your browser.

### 6 — Set up daily automation (Windows)
```bash
python scheduler/setup_task.py
```
Registers a Task Scheduler job that runs every morning at 7:00 AM during playoff season.

---

## Composite Value Score (CVS)

CVS measures how much value a player delivered relative to what was expected of them. Four components multiply together — every dimension must contribute:

```
CVS = PPS × ERA × RDB × DSS
```

| Component | What it measures | Example |
|-----------|-----------------|---------|
| **PPS** — Playoff Performance Score | Weighted points per game (EV goals 2.0×, SH goals 2.5×, GW goals +0.5 bonus, assists 1.0×, PP goals 1.7×) | 1.5 pts/game → PPS ≈ 2.1 |
| **ERA** — Era factor | Normalises scoring to a 2015 baseline. Low-scoring years get ERA > 1.0 | 2004 ERA = 1.24, 2023 ERA = 0.83 |
| **RDB** — Round Depth Bonus | Rewards reaching later rounds (tougher opposition, better goaltending) | R1=1.00, R2=1.08, CF=1.18, SCF=1.30 |
| **DSS** — Draft Scarcity Score | Rewards outperforming draft expectations | Undrafted=2.20, Rd 7=2.00, Rd 1 #1-5=1.00 |

**Why multiply instead of add?** Addition lets a high score in one dimension hide a zero in another. Multiplication means every component must contribute — a player with 0 points gets CVS = 0 regardless of draft position or era.

### All-time top CVS seasons

| Player | Season | Team | GP | PTS | CVS | Draft |
|--------|--------|------|----|-----|-----|-------|
| Martin St. Louis | 2003 | TBL | 11 | 12 | 5.41 | Undrafted |
| Henrik Zetterberg | 2008 | DET | 22 | 27 | 5.37 | Rd 7 #210 |
| Martin St. Louis | 2004 | TBL | 23 | 24 | 5.27 | Undrafted |

### Career value leaders (Total CVS)

| Player | Draft | Seasons | Total CVS |
|--------|-------|---------|-----------|
| Joe Pavelski | Rd 7 #205 | 16 | 31.3 |
| Henrik Zetterberg | Rd 7 #210 | 12 | 28.9 |
| Martin St. Louis | Undrafted | 7 | 25.1 |

---

## Dashboard pages

| Page | What you'll find |
|------|-----------------|
| **CVS Leaderboard** | Filter by year range, position, draft status, and min GP. Bar chart shaded by DSS — instantly see whether top performers were expected stars or overlooked picks |
| **Player Spotlight** | Search any skater. Career CVS arc over time, grouped bar chart of all four components per season, full stats table |
| **Draft vs. Value** | Scatter plot of draft pick vs. CVS (dot size = GP). Average CVS by draft tier shows whether the DSS boost is enough to shift undrafted players up the rankings |
| **Era Analysis** | Goals per game across 26 seasons with the 2015 reference line, plus ERA factor bars showing which years help or penalise modern players |

---

## Data source

All player stats, draft data, and game logs are scraped from **[Hockey-Reference.com](https://www.hockey-reference.com)**. Please respect their rate limits — the scrapers include a 4-second delay between requests.
