"""
Build the SQLite database from all scraped CSV files.

Run AFTER:
  1. run_scraper.py --all        (player stats done)
  2. patch_years.py --years 2003 2006  (MDA fix)
  3. run_draft_scraper.py --all  (draft data done)

Usage:
  python build_database.py          # build from all available CSVs
  python build_database.py --demo   # run sample queries after build
"""

import argparse
import logging
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)

import pandas as pd
import config
from database.db import init_db, load_teams, load_players, load_skater_stats, load_goalie_stats, query_df

parser = argparse.ArgumentParser()
parser.add_argument("--demo", action="store_true", help="Run sample queries after build")
args = parser.parse_args()

# ── Step 1: Initialize schema ──────────────────────────────────────────────
print("\n=== Step 1: Initialize schema ===")
init_db()

# ── Step 2: Load teams (must be first — stats tables FK reference this) ────
print("\n=== Step 2: Load teams ===")
load_teams()

# ── Step 3: Load all CSV data into memory ─────────────────────────────────
print("\n=== Step 3: Reading CSVs ===")
sk_path = config.DATA_RAW / "skaters_all.csv"
gl_path = config.DATA_RAW / "goalies_all.csv"
draft_path = config.DATA_RAW / "draft_all.csv"

skaters = pd.DataFrame()
goalies = pd.DataFrame()
draft   = pd.DataFrame()

if sk_path.exists():
    skaters = pd.read_csv(sk_path, encoding="utf-8", dtype={"player_id": str})
    print(f"  Skaters:  {len(skaters):,} rows")
else:
    print(f"  MISSING skaters_all.csv — run: python run_scraper.py --all")

if gl_path.exists():
    goalies = pd.read_csv(gl_path, encoding="utf-8", dtype={"player_id": str})
    print(f"  Goalies:  {len(goalies):,} rows")
else:
    print(f"  MISSING goalies_all.csv")

if draft_path.exists():
    draft = pd.read_csv(draft_path, encoding="utf-8", dtype={"player_id": str})
    print(f"  Draft:    {len(draft):,} picks")
else:
    print(f"  No draft_all.csv — players will be marked undrafted")

# ── Step 4: Load players (must be before stats — stats FK on player_id) ───
print("\n=== Step 4: Load players + draft info ===")
load_players(draft, skaters, goalies)

# ── Step 5: Load skater stats ──────────────────────────────────────────────
print("\n=== Step 5: Load skater stats ===")
if not skaters.empty:
    load_skater_stats(skaters)

# ── Step 6: Load goalie stats ──────────────────────────────────────────────
print("\n=== Step 6: Load goalie stats ===")
if not goalies.empty:
    load_goalie_stats(goalies)

# ── Step 5: Show database stats ────────────────────────────────────────────
print("\n=== Database summary ===")
from database.db import query
for table in ["players", "skater_stats", "goalie_stats", "contracts"]:
    try:
        count = query(f"SELECT COUNT(*) as n FROM {table}")[0]["n"]
        print(f"  {table:<20} {count:>6,} rows")
    except Exception as e:
        print(f"  {table:<20} ERROR: {e}")

# ── Step 6 (optional): Run sample queries ─────────────────────────────────
if args.demo:
    print("\n=== Sample queries ===")

    print("\n-- Top 10 scorers in a single playoff year (2024) --")
    df = query_df("""
        SELECT p.player_name, p.position, s.team, s.gp,
               s.goals, s.assists, s.points, s.plus_minus,
               CASE WHEN p.is_undrafted = 1 THEN 'Undrafted'
                    ELSE 'Rd ' || p.draft_round || ' #' || p.overall_pick
               END AS draft_status
        FROM skater_stats s
        JOIN players p USING (player_id)
        WHERE s.season = 2024
        ORDER BY s.points DESC
        LIMIT 10
    """)
    print(df.to_string(index=False))

    print("\n-- Career playoff leaders (min 5 seasons) --")
    df2 = query_df("""
        SELECT player_name, position, draft_status,
               playoff_seasons, career_gp, career_goals,
               career_assists, career_points, points_per_game
        FROM v_player_career
        WHERE playoff_seasons >= 5
        ORDER BY career_points DESC
        LIMIT 10
    """)
    print(df2.to_string(index=False))

    print("\n-- Undrafted players with most playoff points (2000-2026) --")
    df3 = query_df("""
        SELECT p.player_name, p.position,
               COUNT(s.season) as seasons,
               SUM(s.gp) as career_gp,
               SUM(s.goals) as goals,
               SUM(s.assists) as assists,
               SUM(s.points) as points
        FROM players p
        JOIN skater_stats s USING (player_id)
        WHERE p.is_undrafted = 1
        GROUP BY p.player_id
        ORDER BY points DESC
        LIMIT 10
    """)
    print(df3.to_string(index=False))

print("\nDone. Database is at:", config.DATABASE_PATH)
